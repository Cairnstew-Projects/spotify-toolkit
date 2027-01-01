"""NiceGUI web app for rating the currently playing song (1-10).

Run it with::

    python -m spotify_playlist_manager.webapp
    # or
    spotify-playlist-manager web
    # or from Python
    from spotify_playlist_manager.webapp import run_webapp
    from spotify_playlist_manager import PlaylistManager, RatingStore
    run_webapp(PlaylistManager.from_env(), RatingStore())

The page polls :meth:`PlaylistManager.now_playing` and the playing playlist
through the library's shared rate-limit guard, and persists 1-10 ratings in
the JSON database from :mod:`spotify_playlist_manager.ratings`.
"""

from __future__ import annotations

import argparse
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import spotipy

from .client import PlaylistManager
from .library import LibraryService
from .logging_config import default_log_path, log_event, setup_logging
from .models import NowPlaying, Playlist, Track
from .rate_limit import RateLimitGuard, retry_after_seconds
from .ratings import RatingStore, apply_ratings, format_rating
from .theme import DEFAULT_DARK, resolve_palette, theme_css

_WEBAPP_LOG = logging.getLogger("spotify_playlist_manager.webapp")

# Backwards-compatible default stylesheet (dark palette).  The page now builds
# its CSS per request from the resolved theme palette (see theme.py) so it can
# follow Caelestia's dynamic Material You scheme.
DARK_THEME_CSS = theme_css(DEFAULT_DARK)

CARD_CLASSES = (
    "w-full bg-slate-900/80 border border-slate-700/70 "
    "rounded-2xl shadow-xl"
)


@dataclass(slots=True)
class PlaybackSnapshot:
    """One refresh's worth of playback + current-playlist data."""

    now: NowPlaying | None = None
    playlist: Playlist | None = None
    error: str = ""


def format_duration(seconds: float) -> str:
    """Format a cooldown duration compactly (e.g. 9h 40m, 4m 05s, 30s)."""
    total = max(0, int(round(seconds)))
    if total >= 3600:
        hours, remainder = divmod(total, 3600)
        return f"{hours}h {remainder // 60:02d}m"
    if total >= 60:
        minutes, secs = divmod(total, 60)
        return f"{minutes}m {secs:02d}s"
    return f"{total}s"


def should_pause_polling(
    last_activity: float,
    idle_timeout: float,
    *,
    now: float | None = None,
) -> bool:
    """Whether Spotify polling should pause due to page inactivity."""
    if idle_timeout <= 0:
        return False
    current = time.monotonic() if now is None else now
    return current - last_activity > idle_timeout


def cooldown_message(reason: str, remaining: float) -> str:
    """User-facing message while the shared guard is cooling down."""
    wait = format_duration(remaining)
    if reason == "QUOTA_EXCEEDED":
        return (
            "Spotify personal quota exceeded — temporarily unavailable. "
            f"Retry in about {wait}."
        )
    if reason:
        return f"Spotify limit ({reason}) — backing off for about {wait}."
    return f"Spotify rate limit hit — backing off for about {wait}."


def describe_error(exc: BaseException) -> str:
    """Turn a Spotify/library exception into a short user-facing message."""
    cause: BaseException = exc
    while cause.__cause__ is not None:
        cause = cause.__cause__
    if isinstance(cause, spotipy.SpotifyException):
        if cause.http_status == 429:
            retry = retry_after_seconds(getattr(cause, "headers", None))
            reason = getattr(cause, "reason", None)
            if reason == "QUOTA_EXCEEDED":
                suffix = f" Retry in about {format_duration(retry)}." if retry else ""
                return (
                    "Spotify personal quota exceeded — temporarily unavailable."
                    + suffix
                )
            if retry:
                return (
                    "Spotify rate limit hit — backing off for about "
                    f"{format_duration(retry)}."
                )
            return "Spotify rate limit hit — slowing down before the next request."
        if cause.http_status in (401, 403):
            return "Spotify authorization error — refresh your token and try again."
    return f"Spotify error: {cause}"


def load_snapshot(
    manager: PlaylistManager,
    *,
    include_playlist: bool = True,
    cached_playlist: Playlist | None = None,
    library: LibraryService | None = None,
    refresh: bool = False,
) -> PlaybackSnapshot:
    """Fetch current playback and (when context is a playlist) its tracks.

    Errors are returned in ``PlaybackSnapshot.error`` instead of raised so the
    web UI can keep showing the last/partial state and a readable message.
    If the shared guard is already in a cooldown (especially a long personal
    quota block), return that message without making another request.
    """
    guard = getattr(manager, "rate_limit_guard", None)
    if isinstance(guard, RateLimitGuard):
        remaining = guard.cooldown_remaining
        if remaining > 0:
            log_event(
                _WEBAPP_LOG,
                "webapp.poll_cooldown",
                level="DEBUG",
                remaining_seconds=round(remaining, 2),
                reason=guard.limit_reason,
            )
            return PlaybackSnapshot(
                error=cooldown_message(guard.limit_reason, remaining)
            )

    try:
        now = manager.now_playing()
    except Exception as exc:  # noqa: BLE001 - surfaced in the UI
        message = describe_error(exc)
        log_event(
            _WEBAPP_LOG,
            "webapp.playback_error",
            level="WARNING",
            error_type=type(exc).__name__,
            error=message,
        )
        return PlaybackSnapshot(error=message)

    playlist: Playlist | None = None
    error = ""
    if include_playlist and now is not None:
        context_id = now.context_playlist_id
        if (
            not refresh
            and cached_playlist is not None
            and context_id
            and cached_playlist.id == context_id
        ):
            playlist = cached_playlist
            log_event(
                _WEBAPP_LOG,
                "webapp.playlist_cache_hit",
                level="DEBUG",
                playlist_id=context_id,
            )
        elif context_id:
            try:
                service = library if library is not None else LibraryService(manager)
                playlist = service.playlist(context_id, refresh=refresh).value
                log_event(
                    _WEBAPP_LOG,
                    "webapp.playlist_loaded",
                    level="DEBUG",
                    playlist_id=playlist.id,
                    track_count=len(playlist.tracks),
                )
            except Exception as exc:  # noqa: BLE001 - surfaced in the UI
                error = describe_error(exc)
                log_event(
                    _WEBAPP_LOG,
                    "webapp.playlist_error",
                    level="WARNING",
                    error_type=type(exc).__name__,
                    error=error,
                )
    log_event(
        _WEBAPP_LOG,
        "webapp.snapshot",
        level="DEBUG",
        playing=now is not None,
        is_playing=now.is_playing if now is not None else False,
        track_id=now.track.id if now is not None else None,
        device_name=now.device_name if now is not None else None,
        playlist_id=playlist.id if playlist is not None else None,
        error=error or None,
    )
    return PlaybackSnapshot(now=now, playlist=playlist, error=error)


def build_rating_metadata(
    snapshot: PlaybackSnapshot,
    *,
    track_history: list[Track] | None = None,
    selected_track: Track | None = None,
    manual_selection: bool = False,
) -> dict[str, Any]:
    """Capture play/playlist context to store alongside one rating event."""
    history = list(track_history or [])
    now = snapshot.now
    current_id = now.track.id if now is not None else ""
    prior = history
    if current_id and prior and prior[-1].id == current_id:
        prior = prior[:-1]
    recent = list(reversed(prior[-10:]))
    previous_ids = [track.id for track in recent if track.id]
    target = (
        selected_track
        if manual_selection and selected_track is not None
        else (now.track if now is not None else None)
    )

    playlist = snapshot.playlist
    playlist_info: dict[str, Any] | None = None
    playlist_position: int | None = None
    if playlist is not None:
        playlist_info = {
            "id": playlist.id,
            "name": playlist.name,
            "owner": playlist.owner,
        }
        if target is not None:
            playlist_position = next(
                (
                    index
                    for index, track in enumerate(playlist.tracks)
                    if track.id == target.id
                ),
                None,
            )

    return {
        "source": "webapp",
        "previous_track_id": previous_ids[0] if previous_ids else "",
        "previous_track_ids": previous_ids,
        "previous_tracks": [track.to_dict() for track in recent],
        "observed_recent_track_ids": [
            track.id for track in reversed(history[-20:]) if track.id
        ],
        "current_playing_track_id": current_id,
        "current_playing_track": now.track.to_dict() if now is not None else None,
        "playback": now.to_dict() if now is not None else None,
        "playlist": playlist_info,
        "playlist_position": playlist_position,
        "selected_from_playlist": bool(manual_selection),
    }


def sync_playlist_ratings(
    manager: PlaylistManager,
    store: RatingStore,
    playlist_id: str,
):
    """Reorder a playlist by rating and refresh the shared desktop cache."""
    result = apply_ratings(manager, store, playlist_id)
    if result.changed:
        LibraryService(manager).update_playlist_tracks(
            result.playlist_id, result.ordered
        )
    return result


def build_page(
    manager: PlaylistManager,
    store: RatingStore,
    *,
    poll_interval: float = 10.0,
    idle_timeout: float = 60.0,
    theme_file: str | None = None,
):
    """Register the NiceGUI page (imports NiceGUI lazily)."""
    from nicegui import context, run, ui

    library = LibraryService(manager)

    def capture_client():
        """Grab the current NiceGUI client before an awaited operation."""
        try:
            return context.client
        except RuntimeError:
            return None

    def notify(client, message: str, **kwargs) -> None:
        """Notify *client* even if the originating element was refreshed away."""
        if client is None or client.is_deleted:
            return
        with client:
            ui.notify(message, **kwargs)

    @ui.page("/")
    def index() -> None:
        # Resolve per request so a scheme change (Caelestia wallpaper/theme
        # switch) is picked up on the next page load.
        palette = resolve_palette(theme_file)
        log_event(
            _WEBAPP_LOG,
            "webapp.page_load",
            theme_mode=palette.mode,
            theme_primary=palette.primary,
        )
        state: dict[str, Any] = {
            "snapshot": PlaybackSnapshot(),
            "selected_track": None,
            "manual_selection": False,
            "loading": False,
            "last_updated": "",
            "track_history": [],
            "last_activity": time.monotonic(),
            "idle": False,
        }

        def target_track() -> Track | None:
            if state["manual_selection"] and state["selected_track"] is not None:
                return state["selected_track"]
            snapshot: PlaybackSnapshot = state["snapshot"]
            if snapshot.now is not None:
                return snapshot.now.track
            return None

        @ui.refreshable
        def error_banner() -> None:
            snapshot: PlaybackSnapshot = state["snapshot"]
            if snapshot.error:
                ui.label(snapshot.error).classes(
                    "w-full rounded-xl bg-red-950/60 border border-red-800/80 "
                    "px-3 py-2 text-red-200"
                )

        @ui.refreshable
        def activity_banner() -> None:
            if state["idle"]:
                ui.label(
                    f"Paused — no activity for {format_duration(idle_timeout)}. "
                    "Move the mouse, click, or press Refresh to resume."
                ).classes(
                    "w-full rounded-xl bg-amber-950/60 border border-amber-800/80 "
                    "px-3 py-2 text-amber-200"
                )

        @ui.refreshable
        def playback_panel() -> None:
            snapshot: PlaybackSnapshot = state["snapshot"]
            now = snapshot.now
            with ui.card().classes(CARD_CLASSES):
                ui.label("Now playing").classes("text-xl font-bold text-slate-100")
                if now is None:
                    ui.label("Nothing is playing right now.").classes("text-slate-400")
                    return
                track = now.track
                icon = "▶" if now.is_playing else "⏸"
                ui.label(f"{icon} {track.name}").classes(
                    "text-2xl font-semibold text-white"
                )
                if track.artists:
                    ui.label(", ".join(track.artists)).classes("text-slate-300")
                details = [
                    f"Device: {now.device_name or 'unknown'}",
                    "Playing" if now.is_playing else "Paused",
                ]
                if track.album:
                    details.append(f"Album: {track.album}")
                if now.context.type:
                    details.append(f"From: {now.context.type}")
                ui.label(" • ".join(details)).classes("text-sm text-slate-400")

        async def select_track(
            track: Track,
            playlist: Playlist | None = None,
            position: int | None = None,
        ) -> None:
            client = capture_client()
            state["last_activity"] = time.monotonic()
            state["selected_track"] = track
            state["manual_selection"] = True
            if not track.uri:
                notify(client, "Track has no Spotify URI to play", type="warning")
                rating_panel.refresh()
                playlist_panel.refresh()
                return
            snapshot: PlaybackSnapshot = state["snapshot"]
            device_id = snapshot.now.device_id if snapshot.now else None
            log_event(
                _WEBAPP_LOG,
                "webapp.play_requested",
                track_id=track.id,
                track_name=track.name,
                playlist_id=playlist.id if playlist is not None else None,
                position=position,
                device_id=device_id,
            )
            try:
                if playlist is not None and playlist.id:
                    await run.io_bound(
                        manager.play_playlist_track,
                        playlist.id,
                        track.uri,
                        position=position,
                        device_id=device_id or None,
                    )
                else:
                    await run.io_bound(
                        manager.play_track, track.uri, device_id or None
                    )
            except Exception as exc:  # noqa: BLE001 - shown in a toast
                log_event(
                    _WEBAPP_LOG,
                    "webapp.play_failed",
                    level="WARNING",
                    track_id=track.id,
                    error_type=type(exc).__name__,
                    error=describe_error(exc),
                )
                notify(
                    client,
                    f"Could not play {track.name}: {describe_error(exc)}",
                    type="negative",
                )
                rating_panel.refresh()
                playlist_panel.refresh()
                return
            log_event(
                _WEBAPP_LOG,
                "webapp.play_started",
                track_id=track.id,
                playlist_id=playlist.id if playlist is not None else None,
                device_id=device_id,
            )
            notify(
                client,
                f"Playing {track.name} in "
                f"{playlist.name if playlist else 'active context'}",
                type="positive",
            )
            await refresh()

        def follow_current() -> None:
            state["selected_track"] = None
            state["manual_selection"] = False
            rating_panel.refresh()
            playlist_panel.refresh()

        @ui.refreshable
        def rating_panel() -> None:
            track = target_track()
            with ui.card().classes(
                CARD_CLASSES + " border-amber-500/40 ring-1 ring-amber-500/20"
            ):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Rate this song (1–10)").classes(
                        "text-xl font-bold text-slate-100"
                    )
                    if state["manual_selection"]:
                        ui.button(
                            "Follow current song",
                            icon="sync",
                            on_click=follow_current,
                        ).props("flat dense color=amber-4")
                if track is None:
                    ui.label(
                        "Play a song (or pick one from the playlist) to rate it."
                    ).classes("text-slate-400")
                    return
                ui.label(track.name).classes("text-2xl font-semibold text-white")
                subtitle = ", ".join(track.artists)
                if track.album:
                    subtitle = f"{subtitle} • {track.album}" if subtitle else track.album
                if subtitle:
                    ui.label(subtitle).classes("text-slate-300")
                existing = store.get(track.id)
                last_submitted = (
                    existing.history[-1].rating
                    if existing is not None and existing.history
                    else None
                )
                if existing is not None:
                    ui.label(
                        f"Global rating: {format_rating(existing.rating)}/10 "
                        f"(average of {existing.count} "
                        f"rating{'s' if existing.count != 1 else ''})"
                    ).classes("text-sm text-slate-400")
                else:
                    ui.label("Not rated yet").classes("text-sm text-slate-400")

                def save_rating(score: int, song: Track = track) -> None:
                    client = capture_client()
                    metadata = build_rating_metadata(
                        state["snapshot"],
                        track_history=state["track_history"],
                        selected_track=state["selected_track"],
                        manual_selection=state["manual_selection"],
                    )
                    try:
                        saved = store.set_rating(
                            song,
                            score,
                            metadata=metadata,
                            source="webapp",
                        )
                    except Exception as exc:  # noqa: BLE001 - shown in a toast
                        log_event(
                            _WEBAPP_LOG,
                            "webapp.rate_failed",
                            level="WARNING",
                            track_id=song.id,
                            score=score,
                            error_type=type(exc).__name__,
                            error=str(exc),
                        )
                        notify(client, f"Could not save rating: {exc}", type="negative")
                        return
                    log_event(
                        _WEBAPP_LOG,
                        "webapp.rating_saved",
                        track_id=saved.track_id,
                        score=score,
                        average=saved.rating,
                        count=saved.count,
                    )
                    notify(
                        client,
                        f"Rated {saved.name} {score}/10 → global "
                        f"{format_rating(saved.rating)}/10 "
                        f"({saved.count} rating{'s' if saved.count != 1 else ''})",
                        type="positive",
                    )
                    rating_panel.refresh()
                    playlist_panel.refresh()
                    ratings_panel.refresh()

                with ui.row().classes("gap-2 flex-wrap"):
                    for score in range(1, 11):
                        button = ui.button(
                            str(score),
                            on_click=lambda s=score: save_rating(s),
                        ).props("unelevated rounded")
                        if score == last_submitted:
                            button.classes("bg-amber-400 text-slate-950 font-bold")
                        else:
                            button.classes(
                                "bg-slate-700 text-slate-100 hover:bg-slate-600"
                            )

        async def sync_playlist() -> None:
            client = capture_client()
            playlist = state["snapshot"].playlist
            if playlist is None:
                notify(client, "No playlist to sync.", type="warning")
                return
            log_event(
                _WEBAPP_LOG,
                "webapp.sync_requested",
                playlist_id=playlist.id,
                playlist_name=playlist.name,
            )
            try:
                result = await run.io_bound(
                    sync_playlist_ratings, manager, store, playlist.id
                )
            except Exception as exc:  # noqa: BLE001 - shown in a toast
                log_event(
                    _WEBAPP_LOG,
                    "webapp.sync_failed",
                    level="WARNING",
                    playlist_id=playlist.id,
                    error_type=type(exc).__name__,
                    error=describe_error(exc),
                )
                notify(
                    client,
                    f"Sync failed: {describe_error(exc)}",
                    type="negative",
                )
                return
            if result is None:
                return
            log_event(
                _WEBAPP_LOG,
                "webapp.sync_done",
                playlist_id=result.playlist_id,
                changed=result.changed,
                rated_count=result.rated_count,
                unrated_count=result.unrated_count,
            )
            if result.changed:
                notify(
                    client,
                    f"Synced {playlist.name}: {result.rated_count} rated "
                    f"first, {result.unrated_count} unrated below.",
                    type="positive",
                )
            elif result.rated_count == 0:
                notify(
                    client,
                    "No rated tracks in this playlist yet.",
                    type="info",
                )
            else:
                notify(
                    client,
                    "Playlist is already ordered by rating.",
                    type="info",
                )
            await refresh(force_playlist=True)

        @ui.refreshable
        def playlist_panel() -> None:
            snapshot: PlaybackSnapshot = state["snapshot"]
            playlist = snapshot.playlist
            with ui.card().classes(CARD_CLASSES + " p-4"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Current playlist").classes(
                        "text-xl font-bold text-slate-100"
                    )
                    if playlist is not None:
                        ui.button(
                            "Sync ratings",
                            icon="sort",
                            on_click=sync_playlist,
                        ).props("unelevated dense color=amber-4")
                if playlist is None:
                    ui.label(
                        "No playlist context for the current playback "
                        "(album, radio, or nothing playing)."
                    ).classes("text-slate-400")
                    return
                ui.label(playlist.name).classes(
                    "text-2xl font-semibold text-white"
                )
                meta = [part for part in (playlist.owner, f"{len(playlist.tracks)} tracks") if part]
                if meta:
                    ui.label(" • ".join(meta)).classes("text-sm text-slate-400")
                if playlist.description:
                    ui.label(playlist.description).classes(
                        "text-sm text-slate-300"
                    )

                current_id = snapshot.now.track.id if snapshot.now is not None else ""
                selected = target_track()
                with ui.column().classes(
                    "spm-playlist-scroll w-full gap-1 overflow-y-auto pr-1"
                ).style("max-height: calc(100vh - 13rem)"):
                    for index, track in enumerate(playlist.tracks, start=1):
                        rating = store.get_rating(track.id)
                        is_current = bool(track.id and track.id == current_id)
                        is_selected = bool(selected and track.id == selected.id)
                        classes = (
                            "w-full items-center gap-2 rounded-lg px-2 py-1.5 "
                            "cursor-pointer transition-colors hover:bg-slate-800/70"
                        )
                        if is_current:
                            classes += (
                                " bg-emerald-950/60 border border-emerald-700/50"
                            )
                        if is_selected:
                            classes += " ring-1 ring-amber-400/80 bg-amber-950/30"
                        async def on_track_click(
                            _event: Any,
                            t: Track = track,
                            pos: int = index - 1,
                        ) -> None:
                            await select_track(t, playlist, pos)

                        with ui.row().classes(classes).on(
                            "click", on_track_click
                        ):
                            marker = "▶" if is_current else str(index)
                            ui.label(marker).classes(
                                "w-8 text-right font-mono text-sm "
                                + (
                                    "text-emerald-400"
                                    if is_current
                                    else "text-slate-500"
                                )
                            )
                            ui.label(str(track)).classes(
                                "flex-1 truncate text-slate-200"
                            )
                            ui.label(
                                f"★ {format_rating(rating)}/10"
                                if rating is not None
                                else "—"
                            ).classes(
                                "text-sm font-mono "
                                + (
                                    "text-amber-300"
                                    if rating is not None
                                    else "text-slate-500"
                                )
                            )

        def remove_rating(track_id: str) -> None:
            client = capture_client()
            removed = store.remove(track_id)
            log_event(
                _WEBAPP_LOG,
                "webapp.rating_removed",
                track_id=track_id,
                removed=removed,
            )
            notify(client, "Rating removed", type="info")
            rating_panel.refresh()
            playlist_panel.refresh()
            ratings_panel.refresh()

        @ui.refreshable
        def ratings_panel() -> None:
            playlist = state["snapshot"].playlist
            with ui.card().classes(CARD_CLASSES + " p-4"):
                ui.label("Recent playlist ratings").classes(
                    "text-xl font-bold text-slate-100"
                )
                if playlist is None:
                    ui.label(
                        "No playlist context yet. Playlist-specific ratings "
                        "will appear here when a playlist is playing."
                    ).classes("text-slate-400")
                    return
                entries = store.ratings_for_tracks(
                    (track.id for track in playlist.tracks), limit=25
                )
                if not entries:
                    ui.label(f"No ratings for {playlist.name} yet.").classes(
                        "text-slate-400"
                    )
                    return
                ui.label(f"Stored in {store.path}").classes("text-xs text-slate-500")
                for entry in entries:
                    with ui.row().classes(
                        "w-full items-center gap-2 rounded-lg px-2 py-1 "
                        "hover:bg-slate-800/60"
                    ):
                        ui.label(entry.label or entry.track_id).classes(
                            "flex-1 truncate text-slate-200"
                        )
                        if entry.count > 1:
                            ui.label(f"({entry.count})").classes(
                                "text-xs text-slate-400"
                            )
                        ui.label(f"{format_rating(entry.rating)}/10").classes(
                            "font-mono font-semibold text-amber-300"
                        )
                        ui.button(
                            icon="delete",
                            on_click=lambda tid=entry.track_id: remove_rating(tid),
                        ).props("flat round dense color=red-4")

        async def refresh(*, force_playlist: bool = False) -> None:
            if should_pause_polling(state["last_activity"], idle_timeout):
                if not state["idle"]:
                    state["idle"] = True
                    log_event(
                        _WEBAPP_LOG,
                        "webapp.idle",
                        idle_timeout_seconds=idle_timeout,
                    )
                    activity_banner.refresh()
                return
            if state["idle"]:
                state["idle"] = False
                log_event(_WEBAPP_LOG, "webapp.resumed")
                activity_banner.refresh()
            if state["loading"]:
                log_event(
                    _WEBAPP_LOG,
                    "webapp.refresh_skipped",
                    level="DEBUG",
                    reason="already loading",
                )
                return
            state["loading"] = True
            cached = None if force_playlist else state["snapshot"].playlist
            log_event(
                _WEBAPP_LOG,
                "webapp.refresh",
                level="DEBUG",
                force_playlist=force_playlist,
                cached_playlist=bool(cached),
            )
            try:
                snapshot = await run.io_bound(
                    load_snapshot,
                    manager,
                    cached_playlist=cached,
                    library=library,
                    refresh=force_playlist,
                )
            except Exception as exc:  # noqa: BLE001 - shown in the UI
                snapshot = PlaybackSnapshot(error=describe_error(exc))
                log_event(
                    _WEBAPP_LOG,
                    "webapp.refresh_failed",
                    level="ERROR",
                    error_type=type(exc).__name__,
                    error=describe_error(exc),
                )
            finally:
                state["loading"] = False
            if snapshot is None:
                return
            previous = state["snapshot"]
            state["snapshot"] = snapshot
            state["last_updated"] = datetime.now().strftime("%H:%M:%S")
            now = snapshot.now
            if now is not None and now.track.id:
                history = state["track_history"]
                if not history or history[-1].id != now.track.id:
                    history.append(now.track)
                    if len(history) > 20:
                        del history[:-20]
            if not state["manual_selection"]:
                state["selected_track"] = None
            prev_now = previous.now
            prev_sig = (
                (prev_now.track.id, prev_now.is_playing, prev_now.device_name)
                if prev_now is not None
                else None
            )
            new_sig = (
                (now.track.id, now.is_playing, now.device_name)
                if now is not None
                else None
            )
            if prev_sig != new_sig:
                log_event(
                    _WEBAPP_LOG,
                    "webapp.playback_changed",
                    track_id=now.track.id if now is not None else None,
                    is_playing=now.is_playing if now is not None else False,
                    device_name=now.device_name if now is not None else None,
                    playlist_id=(
                        snapshot.playlist.id
                        if snapshot.playlist is not None
                        else None
                    ),
                    error=snapshot.error or None,
                )
            error_banner.refresh()
            playback_panel.refresh()
            rating_panel.refresh()
            ratings_panel.refresh()
            playlist_panel.refresh()

        async def manual_refresh() -> None:
            state["last_activity"] = time.monotonic()
            state["idle"] = False
            activity_banner.refresh()
            log_event(
                _WEBAPP_LOG,
                "webapp.manual_refresh",
                level="DEBUG",
            )
            await refresh(force_playlist=True)

        async def on_activity(_event: Any) -> None:
            was_idle = state["idle"]
            state["last_activity"] = time.monotonic()
            if state["idle"]:
                state["idle"] = False
                activity_banner.refresh()
                await refresh()
            if was_idle:
                log_event(_WEBAPP_LOG, "webapp.activity_resumed")

        ui.add_body_html(
            """
            <script>
            (() => {
              if (window.__spmActivityHooked) return;
              window.__spmActivityHooked = true;
              let last = 0;
              const notify = () => {
                const now = Date.now();
                if (now - last < 1000) return;
                last = now;
                if (typeof emitEvent === "function") emitEvent("spm_activity");
              };
              ["mousemove", "mousedown", "keydown", "wheel", "touchstart", "click", "scroll"]
                .forEach((name) => window.addEventListener(name, notify, { passive: true }));
              document.addEventListener("visibilitychange", () => {
                if (!document.hidden) notify();
              });
              window.__spmPlaylistScroll = window.__spmPlaylistScroll || 0;
              document.addEventListener("scroll", (event) => {
                const target = event.target;
                if (target && target.classList && target.classList.contains("spm-playlist-scroll")) {
                  window.__spmPlaylistScroll = target.scrollTop;
                }
              }, true);
              setInterval(() => {
                const el = document.querySelector(".spm-playlist-scroll");
                if (!el) return;
                const saved = window.__spmPlaylistScroll || 0;
                if (saved > 0 && Math.abs(el.scrollTop - saved) > 1) {
                  el.scrollTop = saved;
                }
              }, 250);
            })();
            </script>
            """
        )
        ui.on("spm_activity", on_activity, throttle=1.0)

        ui.dark_mode(palette.mode != "light")
        ui.add_head_html(theme_css(palette))
        ui.page_title("Spotify Song Rater")
        with ui.column().classes("w-full max-w-7xl mx-auto p-4 gap-4"):
            with ui.row().classes("w-full items-center justify-between"):
                ui.label("Spotify Song Rater").classes(
                    "text-3xl font-bold text-slate-100"
                )
                ui.button(
                    "Refresh", icon="refresh", on_click=manual_refresh
                ).props("unelevated color=amber-4")
            ui.label(
                "Rate the currently playing song (or pick a track from its "
                "playlist) from 1 to 10."
            ).classes("text-slate-400")
            with ui.row().classes("w-full items-start gap-4"):
                with ui.column().classes("w-full flex-1 min-w-0 gap-4"):
                    error_banner()
                    activity_banner()
                    playback_panel()
                    rating_panel()
                    ratings_panel()
                with ui.column().classes(
                    "w-full lg:w-[26rem] shrink-0"
                ):
                    playlist_panel()

        ui.timer(0.1, refresh, once=True)
        if poll_interval > 0:
            ui.timer(poll_interval, refresh)


def run_webapp(
    manager: PlaylistManager,
    store: RatingStore | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    poll_interval: float = 10.0,
    idle_timeout: float = 60.0,
    show: bool = True,
    theme_file: str | None = None,
) -> None:
    """Build the page and start NiceGUI's server (blocking)."""
    from nicegui import ui

    log_event(
        _WEBAPP_LOG,
        "webapp.start",
        host=host,
        port=port,
        poll_interval=poll_interval,
        idle_timeout=idle_timeout,
        show=show,
        theme_file=theme_file,
    )
    build_page(
        manager,
        store or RatingStore(),
        poll_interval=poll_interval,
        idle_timeout=idle_timeout,
        theme_file=theme_file,
    )
    try:
        ui.run(
            host=host,
            port=port,
            title="Spotify Song Rater",
            dark=True,
            show=show,
            reload=False,
        )
    finally:
        log_event(
            _WEBAPP_LOG,
            "webapp.stop",
            host=host,
            port=port,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="spotify-playlist-manager-web",
        description=__doc__,
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", default=None, help="path to the JSON ratings database")
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=10.0,
        help="seconds between Spotify playback refreshes (0 disables periodic polling)",
    )
    parser.add_argument(
        "--idle-timeout",
        type=float,
        default=60.0,
        help="seconds without page interaction before pausing Spotify polling (0 disables)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="do not open the system browser automatically",
    )
    parser.add_argument(
        "--theme-file",
        default=None,
        help=(
            "JSON theme palette (Caelestia scheme.json or flat theme); "
            "defaults to $SPM_THEME_FILE / $CAELESTIA_THEME_FILE / Caelestia pointer"
        ),
    )
    args = parser.parse_args(argv)

    setup_logging(
        level="WARNING",
        log_file=str(default_log_path()),
        file_level="INFO",
        console=True,
    )
    manager = PlaylistManager.from_env()
    store = RatingStore(path=args.db)
    run_webapp(
        manager,
        store,
        host=args.host,
        port=args.port,
        poll_interval=args.poll_interval,
        idle_timeout=args.idle_timeout,
        show=not args.no_browser,
        theme_file=args.theme_file,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
