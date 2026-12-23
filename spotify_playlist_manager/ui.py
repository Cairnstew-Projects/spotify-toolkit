"""JSON command surface for desktop clients (Caelestia dashboard tab).

The desktop UI is deliberately thin: it renders what these commands return and
forwards clicks back as commands.  All Spotify API access, rating storage and
Soloist/Web-API playback selection stays in the tested library modules.

Every command writes one JSON document to stdout::

    spotify-playlist-manager ui playlists
    spotify-playlist-manager ui playlist <ref>
    spotify-playlist-manager ui search "instant crush" --limit 20
    spotify-playlist-manager ui play <track-uri> [--playlist <ref> --position N]
    spotify-playlist-manager ui play-playlist <ref>
    spotify-playlist-manager ui volume <0-100>
    spotify-playlist-manager ui rate 8 --track-json '{"id": ...}'
    spotify-playlist-manager ui rate-current 9
    spotify-playlist-manager ui ratings --limit 100
    spotify-playlist-manager ui remove-rating <track-id>
    spotify-playlist-manager ui sync <playlist-ref> [--dry-run]
    spotify-playlist-manager ui now

Ratings are averaged per song by :class:`~spotify_playlist_manager.ratings.RatingStore`;
each track payload carries ``rating`` (number or null), ``rating_count`` and
``rating_text`` so clients can render chips without duplicating formatting.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Mapping

from .client import PlaylistManager
from .errors import SpotifyPlaylistError
from .logging_config import log_event
from .models import NowPlaying, Playlist, Track
from .ratings import Rating, RatingStore, apply_ratings, format_rating
from .soloist import SoloistDevice
from .mpris import SoloistBackend, choose_backend
from .ui_state import UIStateStore
from .utils import playlist_id_from_ref, track_uri_from_ref

_UI_LOG = logging.getLogger("spotify_playlist_manager.ui")


def _track_from_payload(data: Mapping[str, Any]) -> Track:
    """Build a :class:`Track` from a UI track payload (``to_dict`` shape)."""
    raw_artists = data.get("artists") or []
    if isinstance(raw_artists, str):
        artists = [raw_artists] if raw_artists else []
    elif isinstance(raw_artists, list):
        artists = [str(artist) for artist in raw_artists if artist]
    else:
        artists = []
    try:
        duration_ms = max(0, int(data.get("duration_ms") or 0))
    except (TypeError, ValueError):
        duration_ms = 0
    raw_image = data.get("image_url")
    return Track(
        id=str(data.get("id") or data.get("track_id") or ""),
        name=str(data.get("name") or ""),
        artists=artists,
        album=str(data.get("album") or ""),
        uri=str(data.get("uri") or ""),
        duration_ms=duration_ms,
        image_url=raw_image if isinstance(raw_image, str) else "",
    )


class UIService:
    """Lazy facade behind the ``ui`` CLI commands.

    Dependencies are injectable so tests (and other frontends) can run every
    command without network, Soloist or a real ratings database.
    """

    def __init__(
        self,
        *,
        flow: str = "user",
        db: str | None = None,
        backend: str = "auto",
        data_dir: str | None = None,
        manager: PlaylistManager | None = None,
        store: RatingStore | None = None,
        soloist_device: SoloistDevice | None = None,
        state_path: str | os.PathLike[str] | None = None,
    ) -> None:
        self._flow = flow
        self._db = db
        self._backend = backend
        self._data_dir = data_dir
        self._manager = manager
        self._store = store
        self._soloist_device = soloist_device
        self._state_path = state_path
        self._state: UIStateStore | None = None

    # -- lazy dependencies ------------------------------------------------
    @property
    def manager(self) -> PlaylistManager:
        if self._manager is None:
            self._manager = PlaylistManager.from_env(flow=self._flow)
        return self._manager

    @property
    def store(self) -> RatingStore:
        if self._store is None:
            self._store = RatingStore(path=self._db)
        return self._store

    @property
    def soloist_device(self) -> SoloistDevice:
        if self._soloist_device is None:
            self._soloist_device = SoloistDevice(data_dir=self._data_dir)
        return self._soloist_device

    @property
    def state(self) -> UIStateStore:
        if self._state is None:
            self._state = UIStateStore(path=self._state_path)
        return self._state

    def _remember_playlist(self, playlist_id: str | None) -> None:
        if playlist_id:
            self.state.set_last_playlist_id(playlist_id)

    def playback_backend(self) -> Any:
        """Resolve the playback backend using the ``auto/soloist/web`` rule."""
        backend = choose_backend(
            self._backend,
            soloist_device=self.soloist_device,
            manager_factory=lambda: self.manager,
        )
        log_event(
            _UI_LOG,
            "ui.backend_resolved",
            level="DEBUG",
            requested=self._backend,
            backend=type(backend).__name__,
            data_dir=self._data_dir,
        )
        return backend

    # -- payload helpers --------------------------------------------------
    def _track_payload(self, track: Track) -> dict[str, Any]:
        payload = track.to_dict()
        entry = self.store.get(track.id) if track.id else None
        payload["rating"] = entry.rating if entry is not None else None
        payload["rating_count"] = entry.count if entry is not None else 0
        payload["rating_text"] = (
            format_rating(entry.rating) if entry is not None else ""
        )
        return payload

    def _playlist_payload(self, playlist: Playlist) -> dict[str, Any]:
        payload = playlist.to_dict()
        payload["tracks"] = []
        if not payload.get("track_count"):
            payload["track_count"] = playlist.track_count or len(playlist.tracks)
        return payload

    @staticmethod
    def _rating_payload(entry: Rating) -> dict[str, Any]:
        payload = entry.to_dict()
        payload["track_id"] = entry.track_id
        payload["count"] = entry.count
        payload["rating_text"] = format_rating(entry.rating)
        return payload

    # -- reading ----------------------------------------------------------
    def playlists(self) -> dict[str, Any]:
        playlists = self.manager.playlists()
        last_id = self.state.last_playlist_id
        log_event(
            _UI_LOG,
            "ui.playlists_loaded",
            level="DEBUG",
            playlist_count=len(playlists),
            last_playlist_id=last_id,
        )
        return {
            "playlists": [self._playlist_payload(item) for item in playlists],
            "last_playlist_id": last_id,
        }

    def playlist(self, ref: str) -> dict[str, Any]:
        playlist = self.manager.playlist(ref, fetch_tracks=True)
        summary = self._playlist_payload(playlist)
        summary["track_count"] = len(playlist.tracks) or summary["track_count"]
        tracks = [self._track_payload(track) for track in playlist.tracks]
        self._remember_playlist(playlist.id)
        log_event(
            _UI_LOG,
            "ui.playlist_loaded",
            playlist_id=playlist.id,
            playlist_name=playlist.name,
            track_count=len(tracks),
        )
        return {"playlist": summary, "tracks": tracks}

    def search(self, query: str, limit: int = 20) -> dict[str, Any]:
        text = query.strip()
        tracks: list[Track] = []
        if text:
            tracks = self.manager.search(text, limit=max(1, int(limit)))
        log_event(
            _UI_LOG,
            "ui.search",
            query=text,
            limit=limit,
            result_count=len(tracks),
        )
        return {
            "query": text,
            "tracks": [self._track_payload(track) for track in tracks],
        }

    def now(self) -> dict[str, Any]:
        backend = self.playback_backend()
        now = backend.now_playing()
        if now is None:
            log_event(
                _UI_LOG,
                "ui.now",
                level="DEBUG",
                playing=False,
                backend=type(backend).__name__,
            )
            return {"playing": False, "now": None}
        payload = now.to_dict()
        payload["track"] = self._track_payload(now.track)
        log_event(
            _UI_LOG,
            "ui.now",
            level="DEBUG",
            playing=True,
            track_id=now.track.id,
            is_playing=now.is_playing,
            device_name=now.device_name,
            backend=type(backend).__name__,
        )
        return {"playing": True, "now": payload}

    def current_playback(self) -> NowPlaying | None:
        return self.playback_backend().now_playing()

    def ratings(self, limit: int = 100) -> dict[str, Any]:
        entries = self.store.all_ratings(limit=max(0, int(limit)))
        log_event(
            _UI_LOG,
            "ui.ratings_listed",
            level="DEBUG",
            rating_count=len(entries),
            total=len(self.store),
            limit=limit,
        )
        return {
            "ratings": [self._rating_payload(entry) for entry in entries],
            "total": len(self.store),
        }

    # -- playback ---------------------------------------------------------
    def _no_device_message(self) -> str:
        message = "No active Spotify device found."
        try:
            logged_in = self.soloist_device.is_logged_in()
        except Exception:  # noqa: BLE001 - optional daemon/binary
            logged_in = False
        if not logged_in:
            message += (
                f" Soloist device '{self.soloist_device.name}' is waiting for "
                "login — connect to it once from a Spotify app, or open "
                "another Spotify client."
            )
        return message

    def _web_device_id(self) -> str:
        """Pick an active/preferred Spotify Connect device for Web API play.

        Spotify's start-playback endpoint rejects calls with no active device.
        Prefer the active device, then the configured Soloist device name, then
        any unrestricted device so an idle-but-available client can be
        transferred to instead of failing with 'no active device'.
        """
        devices = self.manager.devices()

        def usable(device: Any) -> bool:
            return (
                isinstance(device, dict)
                and bool(device.get("id"))
                and not bool(device.get("is_restricted"))
            )

        for device in devices:
            if usable(device) and device.get("is_active"):
                log_event(
                    _UI_LOG,
                    "ui.web_device_selected",
                    level="DEBUG",
                    device_id=str(device["id"]),
                    device_name=device.get("name"),
                    devices=len(devices),
                    reason="active",
                )
                return str(device["id"])
        preferred = self.soloist_device.name
        for device in devices:
            if usable(device) and device.get("name") == preferred:
                log_event(
                    _UI_LOG,
                    "ui.web_device_selected",
                    level="DEBUG",
                    device_id=str(device["id"]),
                    device_name=device.get("name"),
                    devices=len(devices),
                    reason="preferred",
                )
                return str(device["id"])
        for device in devices:
            if usable(device):
                log_event(
                    _UI_LOG,
                    "ui.web_device_selected",
                    level="DEBUG",
                    device_id=str(device["id"]),
                    device_name=device.get("name"),
                    devices=len(devices),
                    reason="available",
                )
                return str(device["id"])
        log_event(
            _UI_LOG,
            "ui.no_web_device",
            level="WARNING",
            devices=len(devices),
            preferred_device=preferred,
        )
        raise SpotifyPlaylistError(self._no_device_message())

    def play_track(
        self,
        track_ref: str,
        *,
        playlist_ref: str | None = None,
        position: int | None = None,
    ) -> dict[str, Any]:
        uri = track_uri_from_ref(track_ref)
        playlist_id = playlist_id_from_ref(playlist_ref) if playlist_ref else None
        backend = self.playback_backend()
        device_id: str | None = None
        if isinstance(backend, SoloistBackend):
            # Soloist's ctl `play` accepts a single URI; playlist context is
            # only available through the Web API device controls.
            backend.play(uri)
            used = "soloist"
        else:
            device_id = self._web_device_id()
            if playlist_ref:
                self.manager.play_playlist_track(
                    playlist_ref,
                    uri,
                    position=position,
                    device_id=device_id,
                )
            else:
                self.manager.play_track(uri, device_id=device_id)
            used = "web"
        self._remember_playlist(playlist_id)
        log_event(
            _UI_LOG,
            "ui.play_track",
            track_uri=uri,
            playlist_id=playlist_id,
            position=position,
            backend=used,
            device_id=device_id,
        )
        return {"uri": uri, "backend": used, "device_id": device_id}

    def play_playlist(self, ref: str) -> dict[str, Any]:
        playlist_id = playlist_id_from_ref(ref)
        uri = f"spotify:playlist:{playlist_id}"
        backend = self.playback_backend()
        if isinstance(backend, SoloistBackend):
            backend.play(uri)
            self._remember_playlist(playlist_id)
            result = {
                "playlist_id": playlist_id,
                "uri": uri,
                "backend": "soloist",
                "device_id": None,
            }
            log_event(_UI_LOG, "ui.play_playlist", **result)
            return result
        device_id = self._web_device_id()
        self.manager.play_context(device_id, uri)
        self._remember_playlist(playlist_id)
        result = {
            "playlist_id": playlist_id,
            "uri": uri,
            "backend": "web",
            "device_id": device_id,
        }
        log_event(_UI_LOG, "ui.play_playlist", **result)
        return result

    def set_volume(self, percent: int) -> dict[str, Any]:
        """Set Spotify playback volume (0-100) on the active backend."""
        level = max(0, min(100, int(percent)))
        backend = self.playback_backend()
        device_id: str | None = None
        if isinstance(backend, SoloistBackend):
            backend.set_volume(level)
            used = "soloist"
        else:
            device_id = self._web_device_id()
            self.manager.set_volume(device_id, level)
            used = "web"
        result = {"volume": level, "backend": used, "device_id": device_id}
        log_event(_UI_LOG, "ui.volume_set", **result)
        return result

    # -- rating -----------------------------------------------------------
    def rate(
        self,
        score: int,
        *,
        track: Track | Mapping[str, Any] | None = None,
        current: bool = False,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if current:
            if track is not None:
                raise ValueError("rate-current cannot be combined with a track")
            now = self.current_playback()
            if now is None or not now.track.id:
                raise ValueError("nothing is currently playing")
            target = now.track
            merged_metadata: dict[str, Any] = dict(metadata or {})
            merged_metadata.setdefault("current_playing_track_id", now.track.id)
            merged_metadata.setdefault("playback", now.to_dict())
            if now.context.uri:
                merged_metadata.setdefault(
                    "playlist" if now.context.is_playlist else "context",
                    {"id": now.context.id, "uri": now.context.uri},
                )
        else:
            if track is None:
                raise ValueError("a track is required")
            target = (
                _track_from_payload(track)
                if isinstance(track, Mapping)
                else track
            )
            merged_metadata = dict(metadata or {})

        entry = self.store.set_rating(
            target,
            score,
            metadata=merged_metadata,
            source="ui",
        )
        log_event(
            _UI_LOG,
            "ui.rating_saved",
            track_id=entry.track_id,
            score=int(score),
            average=entry.rating,
            count=entry.count,
            current=current,
        )
        return {
            "track_id": entry.track_id,
            "score": int(score),
            "rating": entry.rating,
            "rating_text": format_rating(entry.rating),
            "count": entry.count,
            "track": self._track_payload(target),
        }

    def remove_rating(self, track_id: str) -> dict[str, Any]:
        clean = track_id.strip()
        if not clean:
            raise ValueError("track id is empty")
        removed = self.store.remove(clean)
        log_event(
            _UI_LOG,
            "ui.rating_removed",
            track_id=clean,
            removed=removed,
        )
        return {"track_id": clean, "removed": removed}

    def sync(self, ref: str, *, dry_run: bool = False) -> dict[str, Any]:
        result = apply_ratings(self.manager, self.store, ref, dry_run=dry_run)
        payload = {
            "playlist_id": result.playlist_id,
            "changed": result.changed,
            "rated_count": result.rated_count,
            "unrated_count": result.unrated_count,
            "dry_run": dry_run,
        }
        log_event(_UI_LOG, "ui.sync", **payload)
        return payload


# ── CLI wiring ──────────────────────────────────────────────────────────


def add_parser(subparsers: Any) -> Any:
    """Register the ``ui`` subcommand tree on the main CLI parser."""
    parser = subparsers.add_parser(
        "ui",
        help="JSON command surface for desktop UIs (playlists/search/play/rating)",
    )
    parser.add_argument(
        "--db", default=None, help="path to the JSON ratings database"
    )
    parser.add_argument(
        "--data-dir", default=None, help="Soloist data directory"
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "soloist", "web"),
        default="auto",
        help="playback backend (default: soloist when reachable, else web)",
    )
    parser.set_defaults(func=cmd_ui, needs_manager=False)

    ui = parser.add_subparsers(dest="ui_action", required=True)

    p = ui.add_parser("playlists", help="list your playlists")
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("playlist", help="show one playlist and its tracks")
    p.add_argument("playlist", help="playlist URL, URI, or id")
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("search", help="search Spotify for tracks")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("play", help="play a track (optionally in playlist context)")
    p.add_argument("track", help="track URL, URI, or id")
    p.add_argument("--playlist", default=None, help="playlist context reference")
    p.add_argument("--position", type=int, default=None)
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("play-playlist", help="play a playlist")
    p.add_argument("playlist", help="playlist URL, URI, or id")
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("volume", help="set Spotify playback volume 0-100")
    p.add_argument("volume", type=int, help="volume percent (clamped to 0-100)")
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("rate", help="rate a track 1-10")
    p.add_argument("score", type=int)
    p.add_argument(
        "--track-json",
        default=None,
        help="track JSON object (as emitted by playlists/search)",
    )
    p.add_argument("--track-id", default=None)
    p.add_argument("--name", default="")
    p.add_argument("--artist", action="append", default=None)
    p.add_argument("--album", default="")
    p.add_argument("--uri", default="")
    p.add_argument("--duration-ms", type=int, default=0)
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("rate-current", help="rate the currently playing track 1-10")
    p.add_argument("score", type=int)
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("ratings", help="list stored song ratings")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("remove-rating", help="delete a song's stored rating")
    p.add_argument("track_id")
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("sync", help="sort a playlist best-rated to worst")
    p.add_argument("playlist", help="playlist URL, URI, or id")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_ui, needs_manager=False)

    p = ui.add_parser("now", help="show current playback snapshot")
    p.set_defaults(func=cmd_ui, needs_manager=False)

    return parser


def _track_from_args(args: Any) -> Track:
    raw_json = getattr(args, "track_json", None)
    if raw_json:
        try:
            payload = json.loads(raw_json)
        except ValueError as exc:
            raise ValueError("--track-json is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("--track-json must be a JSON object")
        return _track_from_payload(payload)
    track_id = getattr(args, "track_id", None)
    if not track_id:
        raise ValueError("rate requires --track-json or --track-id")
    return _track_from_payload(
        {
            "id": track_id,
            "name": getattr(args, "name", ""),
            "artists": getattr(args, "artist", None) or [],
            "album": getattr(args, "album", ""),
            "uri": getattr(args, "uri", ""),
            "duration_ms": getattr(args, "duration_ms", 0),
        }
    )


def _ui_args_summary(args: Any) -> dict[str, Any]:
    """Small, secret-free summary of a ``ui`` command's arguments."""
    keys = (
        "playlist", "track", "query", "score", "volume", "limit",
        "position", "dry_run", "db", "data_dir", "backend", "flow",
        "track_id",
    )
    summary: dict[str, Any] = {}
    for key in keys:
        if hasattr(args, key):
            value = getattr(args, key)
            if value is not None:
                summary[key] = value
    if getattr(args, "track_json", None):
        summary["track_json"] = True
    return summary


def _ui_result_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compact summary of a UI command's returned payload for logging."""
    summary: dict[str, Any] = {}
    for key in (
        "playlist_id", "backend", "device_id", "volume", "rating",
        "count", "score", "total", "changed", "rated_count",
        "unrated_count", "dry_run", "playing", "query", "removed",
        "last_playlist_id", "track_id",
    ):
        if key in payload:
            summary[key] = payload[key]
    if isinstance(payload.get("playlists"), list):
        summary["playlist_count"] = len(payload["playlists"])
    if isinstance(payload.get("tracks"), list):
        summary["track_count"] = len(payload["tracks"])
    if isinstance(payload.get("ratings"), list):
        summary["rating_count"] = len(payload["ratings"])
    playlist = payload.get("playlist")
    if isinstance(playlist, Mapping):
        summary["playlist_id"] = playlist.get("id")
        summary["playlist_name"] = playlist.get("name")
        if isinstance(playlist.get("track_count"), int):
            summary["playlist_track_count"] = playlist["track_count"]
    track = payload.get("track")
    if isinstance(track, Mapping):
        summary["track_id"] = track.get("id")
    now_payload = payload.get("now")
    if isinstance(now_payload, Mapping):
        track_data = now_payload.get("track")
        if isinstance(track_data, Mapping):
            summary["track_id"] = track_data.get("id")
        summary["is_playing"] = now_payload.get("is_playing")
    return summary


def cmd_ui(mgr: PlaylistManager | None, args: Any) -> None:
    """CLI handler for every ``ui`` subcommand (prints one JSON document)."""
    service = UIService(
        flow=getattr(args, "flow", "user"),
        db=getattr(args, "db", None),
        backend=getattr(args, "backend", "auto"),
        data_dir=getattr(args, "data_dir", None),
    )
    action = args.ui_action
    args_summary = _ui_args_summary(args)
    started = time.monotonic()
    log_event(
        _UI_LOG,
        "ui.command_start",
        level="DEBUG",
        action=action,
        ui_args=args_summary,
    )
    if action == "playlists":
        payload = service.playlists()
    elif action == "playlist":
        payload = service.playlist(args.playlist)
    elif action == "search":
        payload = service.search(args.query, limit=args.limit)
    elif action == "play":
        payload = service.play_track(
            args.track,
            playlist_ref=args.playlist,
            position=args.position,
        )
    elif action == "play-playlist":
        payload = service.play_playlist(args.playlist)
    elif action == "volume":
        payload = service.set_volume(args.volume)
    elif action == "rate":
        payload = service.rate(args.score, track=_track_from_args(args))
    elif action == "rate-current":
        payload = service.rate(args.score, current=True)
    elif action == "ratings":
        payload = service.ratings(limit=args.limit)
    elif action == "remove-rating":
        payload = service.remove_rating(args.track_id)
    elif action == "sync":
        payload = service.sync(args.playlist, dry_run=args.dry_run)
    elif action == "now":
        payload = service.now()
    else:  # pragma: no cover - argparse restricts actions
        raise ValueError(f"unknown ui action: {action}")
    log_event(
        _UI_LOG,
        "ui.command_finish",
        action=action,
        duration_ms=round((time.monotonic() - started) * 1000),
        result=_ui_result_summary(payload),
    )
    print(json.dumps(payload, ensure_ascii=False))


__all__ = ["UIService", "add_parser", "cmd_ui"]
