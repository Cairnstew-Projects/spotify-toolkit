"""Cached Spotify Web API library access.

Playback state and controls come from Soloist's local API (see
:mod:`spotify_playlist_manager.soloist` and ``mpris.SoloistBackend``) and do
not touch the Spotify Web API.  Library data (the user's playlists, playlist
tracks, search, top tracks) and playlist mutations do need the Web API; this
module is the single service seam for those reads.

Every read follows the same policy:

* serve a fresh cached payload (``cache_ttl`` for playlists/playlist tracks;
  a longer ``top_tracks_ttl`` for recommendations),
* otherwise fetch from the Web API and store the result,
* on fetch failure (including a 429 ``RateLimitCooldownError``) fall back to
  the stale cached payload when one exists,
* ``refresh=True`` bypasses the freshness check but still falls back on
  failure.

Cache keys and payload shapes are stable across CLI invocations because the
Caelestia dashboard calls ``ui playlists`` / ``ui playlist`` as separate short
lived processes.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Callable, Generic, Iterable, Literal, TypeVar

from .errors import TrackReferenceError
from .logging_config import log_event
from .models import Playlist, Track
from .ui_cache import UICache
from .utils import playlist_id_from_ref

_LIBRARY_LOG = logging.getLogger("spotify_playlist_manager.library")

DEFAULT_LIBRARY_TTL = 1800.0
DEFAULT_TOP_TRACKS_TTL = 6 * 60 * 60.0
DEFAULT_SEARCH_TTL = 300.0
TOP_TRACKS_PAGE_SIZE = 50

CacheSource = Literal["cache", "api", "stale"]
T = TypeVar("T")


@dataclass(slots=True)
class CacheResult(Generic[T]):
    """A library value plus where it came from (for logging/metrics)."""

    value: T
    source: CacheSource
    age_seconds: float = 0.0
    error_type: str = ""
    error: str = ""

    @property
    def from_cache(self) -> bool:
        return self.source == "cache"

    @property
    def is_stale(self) -> bool:
        return self.source == "stale"


class LibraryService:
    """Cached Web API library reads with stale fallback on failure."""

    def __init__(
        self,
        manager: Any,
        cache: UICache | None = None,
        *,
        cache_path: str | os.PathLike[str] | None = None,
        cache_ttl: float = DEFAULT_LIBRARY_TTL,
        top_tracks_ttl: float = DEFAULT_TOP_TRACKS_TTL,
        search_ttl: float = DEFAULT_SEARCH_TTL,
        stale_on_error: bool = True,
    ) -> None:
        self._manager = manager
        self._cache = (
            cache if cache is not None else UICache(path=cache_path)
        )
        self._cache_ttl = max(0.0, float(cache_ttl))
        self._top_tracks_ttl = max(0.0, float(top_tracks_ttl))
        self._search_ttl = max(0.0, float(search_ttl))
        self._stale_on_error = bool(stale_on_error)

    @property
    def cache(self) -> UICache:
        return self._cache

    # -- cache plumbing ---------------------------------------------------
    def _cached(
        self,
        key: str,
        *,
        ttl: float,
        refresh: bool,
        event: str,
        encode: Callable[[T], dict[str, Any]],
        decode: Callable[[dict[str, Any]], T | None],
        fetch: Callable[[], T],
    ) -> CacheResult[T]:
        if ttl > 0 and not refresh:
            cached, age = self._cache.lookup(key, max_age=ttl)
            if cached is not None:
                value = self._safe_decode(decode, cached)
                if value is not None:
                    log_event(
                        _LIBRARY_LOG,
                        f"{event}_cache_hit",
                        level="DEBUG",
                        key=key,
                        age_seconds=round(age, 1),
                    )
                    return CacheResult(value, "cache", age)
        try:
            value = fetch()
        except Exception as exc:
            if self._stale_on_error:
                cached, age = self._cache.lookup(key)
                if cached is not None:
                    stale = self._safe_decode(decode, cached)
                    if stale is not None:
                        log_event(
                            _LIBRARY_LOG,
                            f"{event}_cache_fallback",
                            level="WARNING",
                            key=key,
                            age_seconds=round(age, 1),
                            error_type=type(exc).__name__,
                            error=str(exc)[:300],
                        )
                        return CacheResult(
                            stale,
                            "stale",
                            age,
                            error_type=type(exc).__name__,
                            error=str(exc)[:300],
                        )
            raise
        if ttl >= 0:
            self._cache.store(key, encode(value))
        log_event(
            _LIBRARY_LOG,
            f"{event}_fetched",
            level="DEBUG",
            key=key,
        )
        return CacheResult(value, "api", 0.0)

    @staticmethod
    def _safe_decode(
        decode: Callable[[dict[str, Any]], T | None],
        payload: dict[str, Any],
    ) -> T | None:
        try:
            return decode(payload)
        except Exception as exc:
            log_event(
                _LIBRARY_LOG,
                "library.cache_decode_failed",
                level="WARNING",
                error_type=type(exc).__name__,
                error=str(exc)[:300],
            )
            return None

    @staticmethod
    def _playlist_key(ref: str) -> str:
        try:
            cache_id = playlist_id_from_ref(ref)
        except TrackReferenceError:
            cache_id = (ref or "").strip()
        return f"playlist:{cache_id}" if cache_id else ""

    # -- reads ------------------------------------------------------------
    def playlists(self, *, refresh: bool = False) -> CacheResult[list[Playlist]]:
        """Return the user's playlists (summary objects, tracks unloaded)."""
        return self._cached(
            "playlists",
            ttl=self._cache_ttl,
            refresh=refresh,
            event="library.playlists",
            encode=lambda items: {
                "playlists": [playlist.to_dict() for playlist in items]
            },
            decode=self._decode_playlists,
            fetch=lambda: list(self._manager.playlists()),
        )

    @staticmethod
    def _decode_playlists(payload: dict[str, Any]) -> list[Playlist] | None:
        raw = payload.get("playlists")
        if not isinstance(raw, list):
            return None
        return [
            Playlist.from_dict(item)
            for item in raw
            if isinstance(item, dict)
        ]

    def playlist(
        self, ref: str, *, refresh: bool = False
    ) -> CacheResult[Playlist]:
        """Return one playlist with its tracks populated."""
        key = self._playlist_key(ref)
        if not key:
            return CacheResult(
                self._manager.playlist(ref, fetch_tracks=True), "api", 0.0
            )
        return self._cached(
            key,
            ttl=self._cache_ttl,
            refresh=refresh,
            event="library.playlist",
            encode=self._encode_playlist,
            decode=self._decode_playlist,
            fetch=lambda: self._manager.playlist(ref, fetch_tracks=True),
        )

    @staticmethod
    def _encode_playlist(playlist: Playlist) -> dict[str, Any]:
        summary = playlist.to_dict()
        tracks = [track.to_dict() for track in playlist.tracks]
        summary["tracks"] = []
        if tracks:
            summary["track_count"] = len(tracks)
        elif not summary.get("track_count"):
            summary["track_count"] = playlist.track_count
        return {"playlist": summary, "tracks": tracks}

    @staticmethod
    def _decode_playlist(payload: dict[str, Any]) -> Playlist | None:
        summary = payload.get("playlist")
        if not isinstance(summary, dict):
            return None
        raw_tracks = payload.get("tracks") or []
        tracks = [
            Track.from_dict(item)
            for item in raw_tracks
            if isinstance(item, dict)
        ]
        playlist = Playlist.from_dict(summary, tracks=tracks)
        if tracks:
            playlist.track_count = len(tracks)
        return playlist

    def search(
        self, query: str, limit: int = 20, *, refresh: bool = False
    ) -> CacheResult[list[Track]]:
        """Search Spotify tracks; cached briefly when ``search_ttl > 0``."""
        text = query.strip()
        if not text:
            return CacheResult([], "api", 0.0)
        take = max(1, int(limit))
        key = f"search:{take}:{text.lower()}"
        if self._search_ttl <= 0:
            tracks = list(self._manager.search(text, limit=take))
            log_event(
                _LIBRARY_LOG,
                "library.search_fetched",
                level="DEBUG",
                key=key,
            )
            return CacheResult(tracks, "api", 0.0)
        return self._cached(
            key,
            ttl=self._search_ttl,
            refresh=refresh,
            event="library.search",
            encode=lambda items: {"tracks": [track.to_dict() for track in items]},
            decode=self._decode_tracks,
            fetch=lambda: list(self._manager.search(text, limit=take)),
        )

    @staticmethod
    def _decode_tracks(payload: dict[str, Any]) -> list[Track] | None:
        raw = payload.get("tracks")
        if not isinstance(raw, list):
            return None
        return [
            Track.from_dict(item)
            for item in raw
            if isinstance(item, dict)
        ]

    def top_tracks(
        self,
        *,
        limit: int = TOP_TRACKS_PAGE_SIZE,
        time_range: str = "medium_term",
        refresh: bool = False,
    ) -> CacheResult[list[Track]]:
        """Return the user's top tracks (cached for hours for recommendations)."""
        take = max(0, min(TOP_TRACKS_PAGE_SIZE, int(limit)))
        if take == 0:
            return CacheResult([], "api", 0.0)
        key = f"top_tracks:{time_range}"

        def fetch() -> list[Track]:
            payload = self._manager.client.current_user_top_tracks(
                limit=TOP_TRACKS_PAGE_SIZE, time_range=time_range
            )
            items = payload.get("items", []) if isinstance(payload, dict) else []
            tracks: list[Track] = []
            seen: set[str] = set()
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                track = Track.from_spotify(raw)
                if not track.id or track.id in seen:
                    continue
                if not track.uri:
                    track.uri = f"spotify:track:{track.id}"
                seen.add(track.id)
                tracks.append(track)
            return tracks

        result = self._cached(
            key,
            ttl=self._top_tracks_ttl,
            refresh=refresh,
            event="library.top_tracks",
            encode=lambda items: {"tracks": [track.to_dict() for track in items]},
            decode=self._decode_tracks,
            fetch=fetch,
        )
        if result.value:
            sliced = list(result.value[:take])
            return CacheResult(
                sliced,
                result.source,
                result.age_seconds,
                result.error_type,
                result.error,
            )
        return result

    # -- cache maintenance ------------------------------------------------
    def invalidate_playlists(self) -> bool:
        """Drop the cached playlist list (after create/delete/count changes)."""
        removed = self._cache.delete("playlists")
        if removed:
            log_event(
                _LIBRARY_LOG,
                "library.playlists_cache_invalidated",
                level="DEBUG",
                key="playlists",
            )
        return removed

    def invalidate_playlist(self, ref: str) -> bool:
        """Drop a cached playlist entry (after an external mutation)."""
        key = self._playlist_key(ref)
        if not key:
            return False
        removed = self._cache.delete(key)
        if removed:
            log_event(
                _LIBRARY_LOG,
                "library.playlist_cache_invalidated",
                level="DEBUG",
                key=key,
            )
        return removed

    def update_playlist_tracks(
        self, ref: str, tracks: Iterable[Track]
    ) -> bool:
        """Update a cached playlist's track order after a local mutation.

        Returns False when the playlist was not cached (nothing to update).
        Keeps the summary metadata and replaces the track list so the next
        UI open renders the new order without another Web API call.
        """
        key = self._playlist_key(ref)
        if not key:
            return False
        cached, _ = self._cache.lookup(key)
        if cached is None:
            return False
        summary = cached.get("playlist")
        if not isinstance(summary, dict):
            return False
        items = [track.to_dict() for track in tracks]
        updated = dict(summary)
        updated["tracks"] = []
        updated["track_count"] = len(items)
        self._cache.store(key, {"playlist": updated, "tracks": items})
        log_event(
            _LIBRARY_LOG,
            "library.playlist_cache_updated",
            level="DEBUG",
            key=key,
            track_count=len(items),
        )
        return True


__all__ = [
    "CacheResult",
    "CacheSource",
    "DEFAULT_LIBRARY_TTL",
    "DEFAULT_SEARCH_TTL",
    "DEFAULT_TOP_TRACKS_TTL",
    "LibraryService",
    "TOP_TRACKS_PAGE_SIZE",
]
