"""Local JSON rating database for songs, plus rating-based playlist sync.

Every rating event is kept in history; the stored global ``rating`` is the
average of that history.  The document is a small, readable JSON file so it is
easy to inspect, diff, and back up::

    {
      "version": 2,
      "ratings": {
        "4uLU6hMCjMI75M1A2tKUQC": {
          "name": "Instant Crush",
          "artists": ["Daft Punk"],
          "album": "Random Access Memories",
          "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
          "rating": 7.5,
          "history": [
            {"rating": 9, "rated_at": "2026-12-20T12:00:00+00:00"},
            {"rating": 6, "rated_at": "2026-12-20T12:05:00+00:00"}
          ],
          "rated_at": "2026-12-20T12:00:00+00:00",
          "updated_at": "2026-12-20T12:05:00+00:00"
        }
      }
    }

Default location: ``~/.local/share/spotify-playlist-manager/ratings.json``,
overridable with the ``SPM_RATINGS_DB`` environment variable or the
``path`` argument.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import stat
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping

from .client import PlaylistManager
from .logging_config import log_event
from .models import Track
from .paths import configured_path
from .store_io import atomic_write_text, file_lock

if TYPE_CHECKING:
    from .library import LibraryService

_RATINGS_LOG = logging.getLogger("spotify_playlist_manager.ratings")

ENV_RATINGS_PATH = "SPM_RATINGS_DB"
DEFAULT_DB_RELATIVE = Path("spotify-playlist-manager") / "ratings.json"
MIN_RATING = 1
MAX_RATING = 10


def default_db_path() -> Path:
    """Return the ratings database path, honoring env and XDG_DATA_HOME."""
    return configured_path(
        ENV_RATINGS_PATH,
        "XDG_DATA_HOME",
        DEFAULT_DB_RELATIVE,
        (".local", "share"),
    )


DEFAULT_DB_PATH = default_db_path()


def _validate_rating(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("rating must be an integer between 1 and 10")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError("rating must be an integer between 1 and 10")
    try:
        rating = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("rating must be an integer between 1 and 10") from exc
    if not MIN_RATING <= rating <= MAX_RATING:
        raise ValueError(
            f"rating must be between {MIN_RATING} and {MAX_RATING}"
        )
    return rating


def format_rating(value: float) -> str:
    """Format an average score compactly: 8.0 -> '8', 8.25 -> '8.25'."""
    rounded = round(float(value), 2)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:g}"


@dataclass(slots=True)
class RatingEvent:
    """One individual 1-10 rating submission with optional context metadata."""

    rating: int
    rated_at: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rating": self.rating,
            "rated_at": self.rated_at,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RatingEvent":
        score = _validate_rating(data.get("rating", data.get("value")))
        raw_metadata = data.get("metadata")
        metadata = (
            copy.deepcopy(dict(raw_metadata))
            if isinstance(raw_metadata, Mapping)
            else {}
        )
        return cls(
            rating=score,
            rated_at=str(data.get("rated_at") or ""),
            metadata=metadata,
        )


@dataclass(slots=True)
class Rating:
    """One song's full rating history and derived global (average) rating."""

    track_id: str
    name: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    uri: str = ""
    duration_ms: int = 0
    history: list[RatingEvent] = field(default_factory=list)
    rated_at: str = ""
    updated_at: str = ""

    @property
    def artist_text(self) -> str:
        return ", ".join(self.artists)

    @property
    def label(self) -> str:
        return f"{self.name} — {self.artist_text}" if self.artist_text else self.name

    @property
    def count(self) -> int:
        return len(self.history)

    @property
    def average(self) -> float:
        """Average of every recorded rating (0.0 when history is empty)."""
        if not self.history:
            return 0.0
        return sum(event.rating for event in self.history) / len(self.history)

    @property
    def rating(self) -> float:
        """Global rating: the rounded average, or 0.0 when unrated."""
        return round(self.average, 2)

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly payload (the track id is the enclosing map key)."""
        return {
            "name": self.name,
            "artists": list(self.artists),
            "album": self.album,
            "uri": self.uri,
            "duration_ms": self.duration_ms,
            "rating": self.rating,
            "history": [event.to_dict() for event in self.history],
            "rated_at": self.rated_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, track_id: str, data: Mapping[str, Any]) -> "Rating":
        raw_history = data.get("history")
        history: list[RatingEvent] = []
        if isinstance(raw_history, list):
            for item in raw_history:
                if not isinstance(item, dict):
                    continue
                try:
                    history.append(RatingEvent.from_dict(item))
                except ValueError:
                    continue
        if not history and "rating" in data:
            # Migrate v1 entries (single score, no history) losslessly.
            score = _validate_rating(data.get("rating"))
            timestamp = str(data.get("updated_at") or data.get("rated_at") or "")
            history.append(RatingEvent(rating=score, rated_at=timestamp))
        if not history:
            raise ValueError("rating entry has no valid history")

        raw_artists = data.get("artists", [])
        artists = (
            [str(item) for item in raw_artists]
            if isinstance(raw_artists, list)
            else [str(raw_artists)] if raw_artists else []
        )
        rated_at = str(data.get("rated_at") or history[0].rated_at or "")
        updated_at = str(
            data.get("updated_at") or history[-1].rated_at or rated_at
        )
        try:
            duration_ms = max(0, int(data.get("duration_ms") or 0))
        except (TypeError, ValueError):
            duration_ms = 0
        return cls(
            track_id=track_id,
            name=str(data.get("name") or ""),
            artists=artists,
            album=str(data.get("album") or ""),
            uri=str(data.get("uri") or ""),
            duration_ms=duration_ms,
            history=history,
            rated_at=rated_at,
            updated_at=updated_at,
        )


class RatingStore:
    """Thread-safe, atomic JSON-backed store of song ratings."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        if path is not None and str(path).strip():
            self._path = Path(path).expanduser()
        else:
            self._path = default_db_path()
        self._lock = threading.RLock()
        self._ratings: dict[str, Rating] = {}
        self._disk_signature: tuple[int, int, int] | None = None
        self._load()

    @property
    def path(self) -> Path:
        return self._path

    def get(self, track_id: str) -> Rating | None:
        """Return the stored :class:`Rating` for *track_id*, or None."""
        with self._lock:
            self._refresh_locked()
            return self._ratings.get(track_id)

    def get_rating(self, track_id: str) -> float | None:
        """Return the global (averaged) rating for *track_id*, or None."""
        rating = self.get(track_id)
        return rating.rating if rating is not None else None

    def set_rating(
        self,
        track: Track | Mapping[str, Any],
        rating: Any,
        *,
        metadata: Mapping[str, Any] | None = None,
        source: str = "manual",
    ) -> Rating:
        """Append a new 1-10 rating; the track's global rating is the average.

        *metadata* is stored on this rating event (playback snapshot, previous
        track ids, device/playlist info, etc.) to keep a rich history.
        """
        score = _validate_rating(rating)
        if isinstance(track, Track):
            track_id = track.id
            name = track.name
            artists = list(track.artists)
            album = track.album
            uri = track.uri
            duration_ms = track.duration_ms
        elif isinstance(track, Mapping):
            parsed = Track.from_spotify(dict(track))
            track_id, name = parsed.id, parsed.name
            artists, album, uri = list(parsed.artists), parsed.album, parsed.uri
            duration_ms = parsed.duration_ms
        else:
            raise TypeError("track must be a Track or Spotify track dict")
        if not track_id:
            raise ValueError("cannot rate a track without an id")

        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        event_metadata: dict[str, Any] = (
            copy.deepcopy(dict(metadata)) if metadata else {}
        )
        event_metadata.setdefault("source", source)
        event_metadata.setdefault("rated_at_epoch", now_dt.timestamp())
        with self._lock, self._file_lock():
            self._refresh_locked()
            existing = self._ratings.get(track_id)
            history = list(existing.history) if existing else []
            history.append(
                RatingEvent(rating=score, rated_at=now, metadata=event_metadata)
            )
            entry = Rating(
                track_id=track_id,
                name=name or (existing.name if existing else ""),
                artists=artists or (existing.artists if existing else []),
                album=album or (existing.album if existing else ""),
                uri=uri or (existing.uri if existing else ""),
                duration_ms=duration_ms
                or (existing.duration_ms if existing else 0),
                history=history,
                rated_at=existing.rated_at if existing else now,
                updated_at=now,
            )
            self._ratings[track_id] = entry
            self._save()
        log_event(
            _RATINGS_LOG,
            "rating.set",
            track_id=track_id,
            rating=score,
            average=entry.rating,
            count=entry.count,
        )
        return entry

    def remove(self, track_id: str) -> bool:
        """Delete a rating. Returns True when one existed."""
        with self._lock, self._file_lock():
            self._refresh_locked()
            if track_id not in self._ratings:
                log_event(
                    _RATINGS_LOG,
                    "rating.remove_missing",
                    level="DEBUG",
                    track_id=track_id,
                )
                return False
            del self._ratings[track_id]
            self._save()
        log_event(_RATINGS_LOG, "rating.removed", track_id=track_id)
        return True

    def all_ratings(self, limit: int | None = None) -> list[Rating]:
        """All ratings, most recently updated first."""
        with self._lock:
            self._refresh_locked()
            ratings = list(self._ratings.values())
        return self._ordered(ratings, limit)

    def ratings_for_tracks(
        self,
        track_ids: Iterable[str],
        limit: int | None = None,
    ) -> list[Rating]:
        """Ratings for the given track ids only, most recently updated first."""
        wanted = {track_id for track_id in track_ids if track_id}
        with self._lock:
            self._refresh_locked()
            selected = [
                rating
                for track_id, rating in self._ratings.items()
                if track_id in wanted
            ]
        return self._ordered(selected, limit)

    def _ordered(
        self,
        ratings: Iterable[Rating],
        limit: int | None,
    ) -> list[Rating]:
        with self._lock:
            ordered = sorted(
                ratings,
                key=lambda item: item.updated_at,
                reverse=True,
            )
        return ordered[:limit] if limit is not None else ordered

    def __len__(self) -> int:
        with self._lock:
            self._refresh_locked()
            return len(self._ratings)

    # -- Persistence ------------------------------------------------------

    def _ensure_private_parent(self) -> None:
        parent = self._path.parent
        if parent.exists():
            return
        parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(parent, stat.S_IRWXU)
        except OSError:
            pass

    def _file_lock(self):
        try:
            self._ensure_private_parent()
        except OSError as exc:
            log_event(
                _RATINGS_LOG,
                "ratings.save_failed",
                level="ERROR",
                path=str(self._path),
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise
        lock_path = self._path.with_name(self._path.name + ".lock")
        return file_lock(lock_path)

    def _stat_signature(self) -> tuple[int, int, int] | None:
        try:
            info = self._path.stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size, info.st_ctime_ns)

    def _refresh_locked(self) -> None:
        if self._stat_signature() != self._disk_signature:
            self._load()

    def _load(self) -> None:
        signature = self._stat_signature()
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            log_event(
                _RATINGS_LOG,
                "ratings.load_empty",
                level="DEBUG",
                path=str(self._path),
            )
            self._ratings = {}
            self._disk_signature = None
            return
        except OSError as exc:
            log_event(
                _RATINGS_LOG,
                "ratings.load_error",
                path=str(self._path),
                error=str(exc),
            )
            self._disk_signature = signature
            return

        try:
            document = json.loads(raw)
        except (TypeError, ValueError):
            log_event(
                _RATINGS_LOG,
                "ratings.corrupt",
                path=str(self._path),
            )
            self._disk_signature = signature
            return

        entries = document.get("ratings") if isinstance(document, dict) else None
        if not isinstance(entries, dict):
            log_event(
                _RATINGS_LOG,
                "ratings.invalid_document",
                level="WARNING",
                path=str(self._path),
                document_type=type(document).__name__,
            )
            self._disk_signature = signature
            return
        loaded: dict[str, Rating] = {}
        skipped = 0
        for track_id, payload in entries.items():
            if not isinstance(track_id, str) or not isinstance(payload, dict):
                skipped += 1
                continue
            try:
                loaded[track_id] = Rating.from_dict(track_id, payload)
            except ValueError:
                skipped += 1
                continue
        self._ratings = loaded
        self._disk_signature = signature
        log_event(
            _RATINGS_LOG,
            "ratings.loaded",
            level="DEBUG",
            path=str(self._path),
            rating_count=len(loaded),
            skipped=skipped,
        )

    def _save(self) -> None:
        try:
            self._ensure_private_parent()
            document = {
                "version": 2,
                "ratings": {
                    track_id: self._ratings[track_id].to_dict()
                    for track_id in sorted(self._ratings)
                },
            }
            payload = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
            atomic_write_text(self._path, payload)
            self._disk_signature = self._stat_signature()
        except OSError as exc:
            log_event(
                _RATINGS_LOG,
                "ratings.save_failed",
                level="ERROR",
                path=str(self._path),
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise
        log_event(
            _RATINGS_LOG,
            "ratings.saved",
            level="DEBUG",
            path=str(self._path),
            rating_count=len(self._ratings),
        )


@dataclass(slots=True)
class RatingSyncResult:
    """Outcome of :func:`apply_ratings`."""

    playlist_id: str
    ordered: list[Track]
    rated_count: int
    unrated_count: int
    changed: bool


def sort_tracks_by_rating(
    tracks: list[Track],
    store: RatingStore,
) -> tuple[list[Track], int, int]:
    """Return tracks sorted best-rated first, ties/unrated keeping old order.

    Rated songs come first in descending average-rating order; unrated songs
    are placed below all rated songs in their original relative order. Ties
    also preserve the original relative order (Python's stable sort).
    """
    indexed = list(enumerate(tracks))

    def sort_key(item: tuple[int, Track]) -> tuple[int, float, int]:
        index, track = item
        rating = store.get(track.id) if track.id else None
        if rating is None:
            return (1, 0.0, index)
        return (0, -rating.rating, index)

    ordered = [track for _, track in sorted(indexed, key=sort_key)]
    rated_count = sum(1 for track in tracks if track.id and store.get(track.id))
    return ordered, rated_count, len(tracks) - rated_count


def apply_ratings(
    manager: PlaylistManager,
    store: RatingStore,
    playlist_id: str,
    *,
    dry_run: bool = False,
    library: "LibraryService | None" = None,
) -> RatingSyncResult:
    """Reorder a Spotify playlist best-rated to worst, unrated below.

    Uses each track's global (averaged) rating. Tracks with equal ratings and
    unrated tracks preserve their existing relative order. The playlist is
    rewritten only when the computed order actually differs, and no API write
    happens when *dry_run* is True or nothing is rated.
    """
    tracks = manager.tracks(playlist_id)
    ordered, rated_count, unrated_count = sort_tracks_by_rating(tracks, store)
    original_keys = [(track.id, track.uri) for track in tracks]
    new_keys = [(track.id, track.uri) for track in ordered]
    changed = bool(rated_count) and new_keys != original_keys

    playlist_key = playlist_id
    written = False
    if changed and not dry_run:
        uris = [track.uri for track in ordered]
        if any(not uri for uri in uris):
            raise ValueError("Cannot reorder playlist: some tracks have no URI")
        manager.replace_tracks(playlist_id, uris)
        written = True
        if library is not None:
            library.update_playlist_tracks(playlist_key, ordered)
    log_event(
        _RATINGS_LOG,
        "rating.playlist_sync",
        playlist_id=playlist_key,
        rated_count=rated_count,
        unrated_count=unrated_count,
        changed=changed,
        written=written,
        dry_run=dry_run,
    )
    return RatingSyncResult(
        playlist_id=playlist_key,
        ordered=ordered,
        rated_count=rated_count,
        unrated_count=unrated_count,
        changed=changed,
    )
