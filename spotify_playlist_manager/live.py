"""Live music information: what is playing, where, and from which playlist.

The Spotify Web API has no push/webhook for playback state, so "the currently
played song" is always a poll of ``/me/player``. That endpoint is account-wide:
it reports playback on **any** active device (phone, desktop app, Connect
speaker), not just this machine.

Two concerns live here:

* **Watching** — :func:`watch_now_playing` polls and yields a
  :class:`~spotify_playlist_manager.models.NowPlaying` snapshot only when
  something changes (track, play/pause, device, shuffle/repeat, or the
  playing-from context).
* **Identifying the playing playlist** — the response carries a ``context``
  (playlist/album/artist URI). :func:`current_playlist_id` and
  :func:`current_playlist` turn that into a playlist id or a full
  :class:`~spotify_playlist_manager.models.Playlist` (with every track) in
  one request, instead of scanning every playlist for the current track.

    from spotify_playlist_manager import PlaylistManager
    from spotify_playlist_manager.live import current_playlist, watch_now_playing

    mgr = PlaylistManager.from_env()

    now = mgr.now_playing()                   # any device
    print(now.device_name, now.track)
    print(now.context_playlist_id)            # -> playlist id being played from

    playlist = current_playlist(mgr)          # Playlist with .tracks populated

    for now in watch_now_playing(mgr, interval=3):
        print(now.track, "from", now.context.type or "unknown")
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Iterator

import spotipy

from .client import PlaylistManager
from .errors import RateLimitCooldownError, TrackReferenceError
from .logging_config import log_event
from .models import NowPlaying, Playlist
from .rate_limit import retry_after_seconds
from .utils import playlist_id_from_ref

_PLAYBACK_LOG = logging.getLogger("spotify_playlist_manager.playback")


# ── Polling / watching ───────────────────────────────────────────────────


def _poll_now_playing(manager: PlaylistManager) -> tuple[NowPlaying | None, bool]:
    """Poll current playback, distinguishing a 429 from "nothing playing".

    Returns ``(snapshot, rate_limited)``.  When the API answers 429 (rate
    limit — spotipy retries internally first, then raises
    ``SpotifyException`` with ``http_status == 429``), ``rate_limited`` is
    True and ``snapshot`` is None; the caller should retry next interval
    rather than treat it as "playback stopped".
    """
    try:
        return manager.now_playing(), False
    except spotipy.SpotifyException as exc:
        if exc.http_status != 429:
            log_event(
                _PLAYBACK_LOG,
                "playback.poll_failed",
                level="ERROR",
                http_status=exc.http_status,
                reason=getattr(exc, "reason", None),
                error=str(exc),
            )
            raise
        retry_after = retry_after_seconds(getattr(exc, "headers", None))
        reason = getattr(exc, "reason", None)
        log_event(
            _PLAYBACK_LOG,
            "playback.quota_exceeded"
            if reason == "QUOTA_EXCEEDED"
            else "playback.rate_limited",
            http_status=429,
            retry_after=retry_after,
            reason=reason,
        )
        return None, True
    except RateLimitCooldownError as exc:
        log_event(
            _PLAYBACK_LOG,
            "playback.quota_exceeded"
            if exc.reason == "QUOTA_EXCEEDED"
            else "playback.rate_limited",
            http_status=429,
            retry_after=round(exc.wait_seconds, 3),
            reason=exc.reason or None,
            cooldown=True,
        )
        return None, True
    except Exception as exc:
        log_event(
            _PLAYBACK_LOG,
            "playback.poll_failed",
            level="ERROR",
            error_type=type(exc).__name__,
            error=str(exc),
        )
        raise


def _playback_key(now: NowPlaying | None) -> dict:
    """Extract a state dict for change detection."""
    if now is None:
        return {
            "track_uri": None,
            "is_playing": False,
            "device_name": None,
            "shuffle": False,
            "repeat": "off",
            "context_uri": None,
        }
    return {
        "track_uri": now.track.uri or now.track.id or None,
        "is_playing": now.is_playing,
        "device_name": now.device_name,
        "shuffle": now.shuffle,
        "repeat": now.repeat,
        "context_uri": now.context.uri or None,
    }


def _log_playback_change(prev: dict, curr: dict) -> None:
    """Log what changed between two playback state dicts."""
    if prev["track_uri"] is None and curr["track_uri"] is not None:
        log_event(
            _PLAYBACK_LOG,
            "playback.started",
            track_uri=curr["track_uri"],
            device_name=curr["device_name"],
            context_uri=curr.get("context_uri"),
        )
    elif prev["track_uri"] is not None and curr["track_uri"] is None:
        log_event(
            _PLAYBACK_LOG,
            "playback.stopped",
            last_track_uri=prev["track_uri"],
        )
    elif prev["track_uri"] != curr["track_uri"]:
        log_event(
            _PLAYBACK_LOG,
            "playback.track_changed",
            track_uri=curr["track_uri"],
            previous_track_uri=prev["track_uri"],
            device_name=curr["device_name"],
            context_uri=curr.get("context_uri"),
        )

    if prev.get("context_uri") != curr.get("context_uri") and curr["track_uri"]:
        log_event(
            _PLAYBACK_LOG,
            "playback.context_changed",
            context_uri=curr.get("context_uri"),
            previous_context_uri=prev.get("context_uri"),
            track_uri=curr["track_uri"],
        )

    if prev["is_playing"] != curr["is_playing"]:
        event = "playback.resumed" if curr["is_playing"] else "playback.paused"
        log_event(
            _PLAYBACK_LOG,
            event,
            track_uri=curr["track_uri"],
            device_name=curr["device_name"],
        )

    if prev.get("device_name") != curr.get("device_name") and curr["track_uri"]:
        log_event(
            _PLAYBACK_LOG,
            "playback.device_changed",
            device_name=curr["device_name"],
            previous_device=prev.get("device_name"),
            track_uri=curr["track_uri"],
        )

    if prev.get("shuffle") != curr.get("shuffle"):
        log_event(
            _PLAYBACK_LOG,
            "playback.shuffle_changed",
            shuffle=curr["shuffle"],
            track_uri=curr["track_uri"],
        )

    if prev.get("repeat") != curr.get("repeat"):
        log_event(
            _PLAYBACK_LOG,
            "playback.repeat_changed",
            repeat=curr["repeat"],
            previous_repeat=prev.get("repeat"),
            track_uri=curr["track_uri"],
        )


def watch_now_playing(
    manager: PlaylistManager,
    interval: float = 5.0,
    emit_unchanged: bool = False,
) -> Iterator[NowPlaying | None]:
    """Poll playback state and yield every *change*.

    Watches playback across all devices: the snapshot includes the active
    device name/type and the playback context (which playlist/album is
    playing). ``None`` is yielded when playback stops.

    A ``429 Too Many Requests`` response is *not* treated as "nothing
    playing": it is logged, the loop sleeps one ``interval``, and polling
    resumes — the last known state is kept and no snapshot is yielded, so a
    polling UI keeps its current output instead of clearing it.

    Parameters
    ----------
    interval:
        Seconds between API polls.
    emit_unchanged:
        If True, yield a snapshot on every poll rather than only on change.
        Useful to drive a progress indicator, at the cost of an API call and an
        output line per interval.
    """
    last_key: dict | None = None
    log_event(
        _PLAYBACK_LOG,
        "playback.watch_start",
        interval_seconds=interval,
        emit_unchanged=emit_unchanged,
    )
    while True:
        now, rate_limited = _poll_now_playing(manager)
        if rate_limited:
            # A 429 is not "nothing playing": keep the last known state and
            # retry next interval instead of clearing the widget.
            time.sleep(interval)
            continue
        key = _playback_key(now)

        if last_key is not None:
            _log_playback_change(last_key, key)

        if emit_unchanged or key != last_key:
            yield now
        last_key = key
        time.sleep(interval)


def blocks_until_change(
    manager: PlaylistManager,
    interval: float = 5.0,
    timeout: float | None = None,
) -> NowPlaying | None:
    """Block until the now-playing track changes, or ``timeout`` seconds pass.

    Returns the new snapshot (or ``None`` if playback stopped). Mainly useful
    for scripted tools that want to act on the *next* track.
    """
    start = time.monotonic()
    first, rate_limited = _poll_now_playing(manager)
    if rate_limited:
        # No usable first snapshot; fall through to the loop below so the
        # next successful poll becomes the baseline.
        first = None
    prev_key = _playback_key(first)

    while True:
        if timeout is not None and time.monotonic() - start >= timeout:
            return first
        time.sleep(interval)
        now, rate_limited = _poll_now_playing(manager)
        if rate_limited:
            # Keep waiting through the rate limit; do not report "stopped".
            continue
        curr_key = _playback_key(now)
        if curr_key != prev_key:
            _log_playback_change(prev_key, curr_key)
            return now


# ── Identifying the playing playlist ─────────────────────────────────────


def find_playlist_for_track(mgr: PlaylistManager, track_id: str) -> str:
    """Scan every user playlist for one containing *track_id*.

    Returns the playlist id, or ``""`` if not in any playlist. This is a
    slow fallback (one ``tracks()`` call per playlist); prefer the playback
    context via :func:`current_playlist_id`, which costs no extra calls.
    """
    for pl in mgr.playlists():
        try:
            if any(t.id == track_id for t in mgr.tracks(pl.id)):
                return pl.id
        except Exception as exc:  # noqa: BLE001 - fallback scan is best effort
            log_event(
                _PLAYBACK_LOG,
                "playback.find_playlist_failed",
                level="DEBUG",
                playlist_id=pl.id,
                track_id=track_id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            continue
    return ""


def _normalize_playlist_ref(ref: str) -> str:
    """Accept an id, URI, or URL and return a bare playlist id."""
    ref = ref.strip()
    if not ref:
        return ""
    try:
        return playlist_id_from_ref(ref)
    except TrackReferenceError:
        return ref


def current_playlist_id(
    mgr: PlaylistManager,
    now: NowPlaying | None = None,
    *,
    playlist: str = "",
    fallback_scan: bool = False,
) -> str:
    """Return the id of the playlist currently playing, or ``""``.

    Resolution order:

    1. An explicit *playlist* reference, if given.
    2. The playback context from *now* (or a fresh poll when ``now`` is
       None) — authoritative and free.
    3. With ``fallback_scan=True`` only, scan all playlists for the current
       track. Off by default because it is expensive and unnecessary when
       the context is a playlist.

    Playback from an album, artist radio, or Liked Songs has no playlist id,
    so this returns ``""``.
    """
    explicit = _normalize_playlist_ref(playlist)
    if explicit:
        return explicit

    if now is None:
        now = mgr.now_playing()
    if now is None:
        return ""

    context_id = now.context_playlist_id
    if context_id:
        return context_id

    if fallback_scan and now.track.id:
        return find_playlist_for_track(mgr, now.track.id)
    return ""


def current_playlist(
    mgr: PlaylistManager,
    now: NowPlaying | None = None,
    *,
    playlist: str = "",
    fetch_tracks: bool = True,
    fallback_scan: bool = False,
) -> Playlist | None:
    """Fetch the full playlist currently playing (tracks included by default).

    Uses the playback context, so playing on another device is enough.
    Returns ``None`` when the current context is not a playlist (and no
    explicit *playlist* reference was given).
    """
    playlist_id = current_playlist_id(
        mgr, now, playlist=playlist, fallback_scan=fallback_scan
    )
    if not playlist_id:
        return None
    return mgr.playlist(playlist_id, fetch_tracks=fetch_tracks)


@dataclass(slots=True)
class PlayingPlaylist:
    """A playing playlist plus the current track's position in it."""

    playlist: Playlist
    track_id: str
    position: int | None = None

    @property
    def current_track(self):
        """The current track object from the playlist, if present."""
        if self.position is None:
            return None
        return self.playlist.tracks[self.position]


def playing_playlist(
    mgr: PlaylistManager,
    now: NowPlaying | None = None,
    *,
    fallback_scan: bool = False,
) -> PlayingPlaylist | None:
    """The playing playlist with the current track's index, or ``None``.

    Convenience for UIs and scripts: one call gives the full playlist, the
    current track, and its 0-based position (``position is None`` when the
    track is not in the playlist's current contents).
    """
    if now is None:
        now = mgr.now_playing()
    if now is None:
        return None
    playlist = current_playlist(mgr, now, fetch_tracks=True, fallback_scan=fallback_scan)
    if playlist is None:
        return None
    position = next(
        (i for i, track in enumerate(playlist.tracks) if track.id == now.track.id),
        None,
    )
    return PlayingPlaylist(playlist=playlist, track_id=now.track.id, position=position)
