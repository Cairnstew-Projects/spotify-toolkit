"""Shuffle modes beyond Spotify Soloist's binary shuffle flag.

Soloist exposes ``shuffle on|off`` only.  Spotify's native Smart Shuffle is a
Connect ``set_options`` command (``context_enhancement = RECOMMENDATION``) sent
by official clients, and Soloist's local WebSocket API does not implement it.
This module layers richer modes on top of Soloist's manual queue:

* ``off`` — shuffle disabled
* ``shuffle`` — Soloist's own shuffle
* ``smart`` — rating-weighted shuffle of the playing playlist
* ``smart_recs`` — smart shuffle plus recommended tracks

A smart mode builds a plain JSON plan under the XDG state directory.  The UI
command creates the plan and the MPRIS poll loop calls
:meth:`ShuffleCoordinator.tick` as tracks change, keeping one track queued ahead
through ``soloist ctl add-to-queue``.  The playing playlist context is preserved
(no restart, no playlist mutation).
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import random
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .logging_config import log_event
from .models import NowPlaying, Track

_SHUFFLE_LOG = logging.getLogger("spotify_playlist_manager.shuffle")

MODE_OFF = "off"
MODE_SHUFFLE = "shuffle"
MODE_SMART = "smart"
MODE_SMART_RECS = "smart_recs"
SHUFFLE_MODES = (MODE_OFF, MODE_SHUFFLE, MODE_SMART, MODE_SMART_RECS)
SMART_MODES = (MODE_SMART, MODE_SMART_RECS)

MODE_ALIASES = {
    "off": MODE_OFF,
    "none": MODE_OFF,
    "false": MODE_OFF,
    "on": MODE_SHUFFLE,
    "true": MODE_SHUFFLE,
    "normal": MODE_SHUFFLE,
    "shuffle": MODE_SHUFFLE,
    "smart": MODE_SMART,
    "smart_shuffle": MODE_SMART,
    "smart-shuffle": MODE_SMART,
    "smart+": MODE_SMART_RECS,
    "smart_recs": MODE_SMART_RECS,
    "smart-recs": MODE_SMART_RECS,
    "smart_recommendations": MODE_SMART_RECS,
    "smart-recommendations": MODE_SMART_RECS,
    "smart_shuffle_recs": MODE_SMART_RECS,
    "smart_shuffle_recommendations": MODE_SMART_RECS,
}

ENV_SHUFFLE_STATE_PATH = "SPM_SHUFFLE_STATE_PATH"
DEFAULT_STATE_RELATIVE = Path("spotify-playlist-manager") / "shuffle-plan.json"

REC_EVERY = 8
MIN_RECOMMENDATION_RATING = 8.0
MAX_RECOMMENDATIONS = 30
# Soloist's shuffle flag propagates asynchronously after `ctl shuffle on/off`;
# ignore a stale "off" reading for this long after creating a smart plan.
SHUFFLE_GRACE_SECONDS = 5.0


def normalize_mode(value: str | None) -> str:
    """Normalize a shuffle mode name, raising ValueError when unknown."""
    key = (value or "").strip().lower().replace(" ", "_")
    if key in MODE_ALIASES:
        return MODE_ALIASES[key]
    raise ValueError(
        f"unknown shuffle mode {value!r}; expected one of {', '.join(SHUFFLE_MODES)}"
    )


def rating_weight(rating: float | None) -> float:
    """Sampling weight for a song: rated songs surface earlier, not only first."""
    if rating is None:
        return 1.0
    try:
        value = max(0.0, min(10.0, float(rating)))
    except (TypeError, ValueError):
        return 1.0
    return 0.5 + (value / 10.0) ** 2 * 7.0


def _entry(track: Track, *, recommended: bool = False) -> dict[str, Any]:
    uri = track.uri or (f"spotify:track:{track.id}" if track.id else "")
    return {
        "id": track.id,
        "uri": uri,
        "name": track.name,
        "recommended": bool(recommended),
    }


def weighted_shuffle(
    tracks: Iterable[Track],
    ratings: Mapping[str, float | None],
    *,
    rng: random.Random | None = None,
) -> list[Track]:
    """Return a weighted random permutation (Efraimidis-Spirakis keys)."""
    chooser = rng or random.Random()
    keyed: list[tuple[float, int, Track]] = []
    for index, track in enumerate(tracks):
        weight = rating_weight(ratings.get(track.id))
        # U^(1/w): larger weight gives a larger key and earlier position.
        key = chooser.random() ** (1.0 / max(weight, 1e-6))
        keyed.append((key, index, track))
    keyed.sort(key=lambda item: (-item[0], item[1]))
    return [track for _, _, track in keyed]


def build_smart_order(
    tracks: Iterable[Track],
    ratings: Mapping[str, float | None],
    *,
    current_track_id: str = "",
    recommendations: Iterable[Track] = (),
    rec_every: int = REC_EVERY,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Build the smart-shuffle order with optional recommendations mixed in."""
    candidates = [
        track
        for track in tracks
        if (track.uri or track.id) and track.id != current_track_id
    ]
    ordered = weighted_shuffle(candidates, ratings, rng=rng)
    playlist_ids = {track.id for track in tracks if track.id}
    playlist_uris = {
        (track.uri or f"spotify:track:{track.id}") for track in tracks if track.id
    }
    rec_entries: list[dict[str, Any]] = []
    seen = set(playlist_ids) | ({current_track_id} if current_track_id else set())
    seen_uris = set(playlist_uris)
    for rec in recommendations:
        uri = rec.uri or (f"spotify:track:{rec.id}" if rec.id else "")
        if not uri or (rec.id and rec.id in seen) or uri in seen_uris:
            continue
        rec_entries.append(_entry(rec, recommended=True))
        if rec.id:
            seen.add(rec.id)
        seen_uris.add(uri)

    entries: list[dict[str, Any]] = []
    rec_index = 0
    inserted = 0
    stride = max(1, int(rec_every))
    for position, track in enumerate(ordered, start=1):
        entries.append(_entry(track))
        if rec_index < len(rec_entries) and position % stride == 0:
            entries.append(rec_entries[rec_index])
            rec_index += 1
            inserted += 1
    if inserted == 0 and rec_index < len(rec_entries):
        entries.append(rec_entries[rec_index])
        rec_index += 1
    entries.extend(rec_entries[rec_index:])
    return entries


def collect_recommendations(
    manager: Any,
    store: Any,
    *,
    exclude_ids: Iterable[str],
    limit: int = MAX_RECOMMENDATIONS,
    top_tracks: Iterable[Track] | Callable[[], Iterable[Track]] | None = None,
) -> list[Track]:
    """Gather recommendations from the user's top tracks and high ratings.

    Spotify removed the public ``/recommendations`` endpoint (404 for this
    app), so "recommendations" here are tracks outside the playing playlist
    drawn from the user's own Spotify top tracks and songs they rated highly.

    ``top_tracks`` lets callers pass a cached provider (for example
    :meth:`~spotify_playlist_manager.library.LibraryService.top_tracks`) so
    the Web API top-tracks endpoint is not hit on every smart-rec shuffle.
    When omitted, the legacy direct ``manager.client`` call is used.
    """
    if limit <= 0:
        return []
    seen = {str(track_id) for track_id in exclude_ids if track_id}
    candidates: list[Track] = []
    try:
        if top_tracks is None:
            payload = manager.client.current_user_top_tracks(
                limit=50, time_range="medium_term"
            )
            items = payload.get("items", []) if isinstance(payload, dict) else []
            candidates = [
                Track.from_spotify(raw)
                for raw in items
                if isinstance(raw, dict)
            ]
        else:
            source = top_tracks() if callable(top_tracks) else top_tracks
            candidates = [track for track in source if isinstance(track, Track)]
    except Exception as exc:  # noqa: BLE001 - recommendations are best effort
        log_event(
            _SHUFFLE_LOG,
            "shuffle.top_tracks_failed",
            level="WARNING",
            error_type=type(exc).__name__,
            error=str(exc)[:300],
        )
    top_tracks_list: list[Track] = []
    for track in candidates:
        if not track.id or track.id in seen:
            continue
        if not track.uri:
            track = Track(
                id=track.id,
                name=track.name,
                artists=track.artists,
                album=track.album,
                uri=f"spotify:track:{track.id}",
                duration_ms=track.duration_ms,
                image_url=track.image_url,
            )
        top_tracks_list.append(track)
        seen.add(track.id)

    rated_tracks: list[tuple[float, Track]] = []
    for entry in store.all_ratings():
        if entry.rating < MIN_RECOMMENDATION_RATING or entry.track_id in seen:
            continue
        uri = entry.uri or f"spotify:track:{entry.track_id}"
        track = Track(
            id=entry.track_id,
            name=entry.name,
            artists=list(entry.artists),
            album=entry.album,
            uri=uri,
            duration_ms=entry.duration_ms,
        )
        rated_tracks.append((entry.rating, track))
        seen.add(entry.track_id)
    rated_tracks.sort(key=lambda item: (-item[0], item[1].name.lower()))

    result: list[Track] = []
    top_index = 0
    rated_index = 0
    while len(result) < limit and (
        top_index < len(top_tracks_list) or rated_index < len(rated_tracks)
    ):
        if top_index < len(top_tracks_list):
            result.append(top_tracks_list[top_index])
            top_index += 1
        if len(result) < limit and rated_index < len(rated_tracks):
            result.append(rated_tracks[rated_index][1])
            rated_index += 1
    return result


@dataclass(slots=True)
class ShufflePlan:
    """Persisted state of the active smart-shuffle session."""

    mode: str = MODE_OFF
    playlist_id: str = ""
    order: list[dict[str, Any]] = field(default_factory=list)
    cursor: int = 0
    queued: list[str] = field(default_factory=list)
    current_id: str = ""
    created_at: float = 0.0
    updated_at: str = ""

    @property
    def remaining(self) -> int:
        """Tracks still ahead of the current one (queued + not yet queued)."""
        return max(0, len(self.order) - self.cursor) + len(self.queued)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "mode": self.mode,
            "playlist_id": self.playlist_id,
            "order": list(self.order),
            "cursor": int(self.cursor),
            "queued": list(self.queued),
            "current_id": self.current_id,
            "created_at": float(self.created_at),
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ShufflePlan":
        mode = str(data.get("mode") or MODE_OFF)
        if mode not in SHUFFLE_MODES:
            mode = MODE_OFF
        order = data.get("order")
        if not isinstance(order, list):
            order = []
        entries: list[dict[str, Any]] = []
        for item in order:
            if not isinstance(item, dict):
                continue
            uri = str(item.get("uri") or "")
            if not uri:
                continue
            entries.append(
                {
                    "id": str(item.get("id") or ""),
                    "uri": uri,
                    "name": str(item.get("name") or ""),
                    "recommended": bool(item.get("recommended")),
                }
            )
        try:
            cursor = max(0, int(data.get("cursor") or 0))
        except (TypeError, ValueError):
            cursor = 0
        queued_raw = data.get("queued")
        queued = (
            [str(value) for value in queued_raw if value]
            if isinstance(queued_raw, list)
            else []
        )
        try:
            created_at = float(data.get("created_at") or 0.0)
        except (TypeError, ValueError):
            created_at = 0.0
        return cls(
            mode=mode,
            playlist_id=str(data.get("playlist_id") or ""),
            order=entries,
            cursor=min(cursor, len(entries)),
            queued=queued,
            current_id=str(data.get("current_id") or ""),
            created_at=created_at,
            updated_at=str(data.get("updated_at") or ""),
        )


def default_shuffle_plan_path() -> Path:
    """Return the shuffle-plan path, honoring env overrides and XDG_STATE_HOME."""
    override = os.environ.get(ENV_SHUFFLE_STATE_PATH)
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_STATE_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "state"
    return root / DEFAULT_STATE_RELATIVE


class ShufflePlanStore:
    """Small locked JSON store shared by the UI command and MPRIS daemon."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self._path = (
            Path(path).expanduser() if path is not None else default_shuffle_plan_path()
        )

    @property
    def path(self) -> Path:
        return self._path

    @contextmanager
    def locked(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self._path.with_name(self._path.name + ".lock")
        with open(lock_path, "a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def read(self) -> ShufflePlan:
        with self.locked():
            return self._read_unlocked()

    def write(self, plan: ShufflePlan) -> None:
        with self.locked():
            self._write_unlocked(plan)

    def _read_unlocked(self) -> ShufflePlan:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ShufflePlan()
        except OSError as exc:
            log_event(
                _SHUFFLE_LOG,
                "shuffle.plan_read_failed",
                level="WARNING",
                path=str(self._path),
                error=str(exc),
            )
            return ShufflePlan()
        try:
            document = json.loads(raw)
        except ValueError:
            log_event(
                _SHUFFLE_LOG,
                "shuffle.plan_corrupt",
                level="WARNING",
                path=str(self._path),
            )
            return ShufflePlan()
        if not isinstance(document, dict):
            return ShufflePlan()
        return ShufflePlan.from_dict(document)

    def _write_unlocked(self, plan: ShufflePlan) -> None:
        plan.updated_at = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(plan.to_dict(), indent=2, sort_keys=True) + "\n"
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{self._path.name}.", dir=self._path.parent
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                os.replace(tmp_name, self._path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            log_event(
                _SHUFFLE_LOG,
                "shuffle.plan_write_failed",
                level="WARNING",
                path=str(self._path),
                error=str(exc),
            )


class ShuffleCoordinator:
    """Keeps Soloist's manual queue one track ahead for the active smart plan."""

    def __init__(
        self,
        soloist_device: Any,
        store: ShufflePlanStore | None = None,
        *,
        lookahead: int = 1,
    ) -> None:
        self.device = soloist_device
        self.store = store or ShufflePlanStore()
        self.lookahead = max(1, int(lookahead))

    def tick(self, now: NowPlaying | None) -> ShufflePlan:
        """Advance the plan for *now* and top up the queue lookahead."""
        if now is None:
            return self.store.read()
        with self.store.locked():
            plan = self.store._read_unlocked()  # noqa: SLF001 - same module
            if plan.mode not in SMART_MODES or not plan.order:
                return plan
            changed = False
            current_id = now.track.id if now else ""
            playlist_id = now.context_playlist_id if now else ""

            if plan.playlist_id and playlist_id != plan.playlist_id:
                if not (playlist_id == "" and current_id in plan.queued):
                    log_event(
                        _SHUFFLE_LOG,
                        "shuffle.deactivated",
                        reason="playlist_context_changed",
                        playlist_id=plan.playlist_id,
                        current_playlist_id=playlist_id,
                        current_track_id=current_id,
                    )
                    self.store._write_unlocked(  # noqa: SLF001 - same module
                        ShufflePlan(current_id=current_id)
                    )
                    return plan
            if plan.mode in SMART_MODES and not now.shuffle:
                in_grace = (
                    plan.created_at > 0
                    and time.time() - plan.created_at < SHUFFLE_GRACE_SECONDS
                )
                if not in_grace:
                    log_event(
                        _SHUFFLE_LOG,
                        "shuffle.deactivated",
                        reason="shuffle_disabled",
                        playlist_id=plan.playlist_id,
                        current_track_id=current_id,
                    )
                    self.store._write_unlocked(  # noqa: SLF001 - same module
                        ShufflePlan(current_id=current_id)
                    )
                    return plan

            if current_id and current_id != plan.current_id:
                if current_id in plan.queued:
                    index = plan.queued.index(current_id)
                    del plan.queued[: index + 1]
                    changed = True
                else:
                    for index, entry in enumerate(plan.order):
                        if entry.get("id") == current_id and index >= plan.cursor:
                            plan.cursor = index + 1
                            changed = True
                            break
                plan.current_id = current_id
                changed = True

            while len(plan.queued) < self.lookahead and plan.cursor < len(plan.order):
                entry = plan.order[plan.cursor] or {}
                uri = str(entry.get("uri") or "")
                if not uri:
                    plan.cursor += 1
                    changed = True
                    continue
                try:
                    self.device.add_to_queue(uri)
                except Exception as exc:  # noqa: BLE001 - retry on next tick
                    log_event(
                        _SHUFFLE_LOG,
                        "shuffle.enqueue_failed",
                        level="WARNING",
                        playlist_id=plan.playlist_id,
                        uri=uri,
                        error_type=type(exc).__name__,
                        error=str(exc)[:300],
                    )
                    break
                plan.queued.append(str(entry.get("id") or uri))
                plan.cursor += 1
                changed = True
                log_event(
                    _SHUFFLE_LOG,
                    "shuffle.enqueued",
                    playlist_id=plan.playlist_id,
                    mode=plan.mode,
                    track_id=entry.get("id") or "",
                    recommended=bool(entry.get("recommended")),
                    cursor=plan.cursor,
                    remaining=plan.remaining,
                )
            if changed:
                self.store._write_unlocked(plan)  # noqa: SLF001 - same module
            return plan


__all__ = [
    "MAX_RECOMMENDATIONS",
    "MODE_OFF",
    "MODE_SHUFFLE",
    "MODE_SMART",
    "MODE_SMART_RECS",
    "REC_EVERY",
    "SHUFFLE_GRACE_SECONDS",
    "SHUFFLE_MODES",
    "SMART_MODES",
    "ShuffleCoordinator",
    "ShufflePlan",
    "ShufflePlanStore",
    "build_smart_order",
    "collect_recommendations",
    "default_shuffle_plan_path",
    "normalize_mode",
    "rating_weight",
    "weighted_shuffle",
]
