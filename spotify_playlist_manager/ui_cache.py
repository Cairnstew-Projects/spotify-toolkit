"""Persistent cache for desktop library/UI API responses.

The Caelestia Spotify tab is destroyed and recreated whenever the dashboard is
opened, and its QML backend calls ``ui playlists`` / ``ui playlist`` each time.
Those commands hit the Spotify Web API, so simply opening the drawer used to
spend API quota (and during a 429 cooldown the command could block for hours).
This module is the generic atomic JSON store behind
:class:`~spotify_playlist_manager.library.LibraryService`: it caches the last
successful library payloads on disk with a timestamp so the UI can render
immediately and fall back to stale data while the API is cooling down.
Manual refresh passes ``refresh=True`` to bypass the freshness check; a failed
refresh still falls back to the cached payload.

Storage is a single atomic JSON document under the XDG cache directory,
guarded by a sibling ``.lock`` file because the QML backend can run
``ui playlists`` and ``ui playlist <id>`` concurrently.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .logging_config import log_event

_LOG = logging.getLogger("spotify_playlist_manager.ui_cache")

ENV_UI_CACHE_PATH = "SPM_UI_CACHE_PATH"
DEFAULT_CACHE_RELATIVE = Path("spotify-playlist-manager") / "ui-cache.json"
DEFAULT_MAX_ENTRIES = 64


def default_ui_cache_path() -> Path:
    """Return the UI cache path, honoring env overrides and XDG_CACHE_HOME."""
    override = os.environ.get(ENV_UI_CACHE_PATH, "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CACHE_HOME", "").strip()
    root = Path(base).expanduser() if base else Path.home() / ".cache"
    return root / DEFAULT_CACHE_RELATIVE


class UICache:
    """Small atomic JSON store keyed by UI command (``playlists``, ...)."""

    def __init__(
        self,
        path: str | os.PathLike[str] | None = None,
        *,
        max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        self._path = Path(path).expanduser() if path is not None else default_ui_cache_path()
        self._max_entries = max(1, int(max_entries))

    @property
    def path(self) -> Path:
        return self._path

    def lookup(
        self,
        key: str,
        *,
        max_age: float | None = None,
    ) -> tuple[dict[str, Any] | None, float]:
        """Return ``(payload, age_seconds)``; payload is None on miss/expiry."""
        try:
            with self._locked():
                entries = self._read_entries_unlocked()
                entry = entries.get(key)
                if not isinstance(entry, dict):
                    return None, 0.0
                payload = entry.get("payload")
                updated_at = entry.get("updated_at")
                if not isinstance(payload, dict):
                    return None, 0.0
                try:
                    updated = float(updated_at)
                except (TypeError, ValueError):
                    return None, 0.0
                age = max(0.0, time.time() - updated)
                if max_age is not None and (max_age <= 0 or age > max_age):
                    return None, age
                return payload, age
        except OSError as exc:
            log_event(
                _LOG,
                "ui_cache.read_failed",
                level="WARNING",
                path=str(self._path),
                error=str(exc),
            )
            return None, 0.0

    def store(self, key: str, payload: dict[str, Any]) -> None:
        """Store *payload* for *key*, pruning the oldest entries."""
        try:
            with self._locked():
                entries = self._read_entries_unlocked()
                entries[key] = {"updated_at": time.time(), "payload": payload}
                if len(entries) > self._max_entries:
                    ordered = sorted(
                        entries.items(),
                        key=lambda item: float(
                            (item[1] or {}).get("updated_at") or 0.0
                        ),
                        reverse=True,
                    )[: self._max_entries]
                    entries = dict(ordered)
                self._write_entries_unlocked(entries)
        except OSError as exc:
            log_event(
                _LOG,
                "ui_cache.write_failed",
                level="WARNING",
                path=str(self._path),
                key=key,
                error=str(exc),
            )
            return
        log_event(
            _LOG,
            "ui_cache.stored",
            level="DEBUG",
            path=str(self._path),
            key=key,
            entries=len(entries),
        )

    def delete(self, key: str) -> bool:
        """Remove *key* from the cache; return whether it existed."""
        try:
            with self._locked():
                entries = self._read_entries_unlocked()
                existed = key in entries
                if not existed:
                    return False
                del entries[key]
                self._write_entries_unlocked(entries)
        except OSError as exc:
            log_event(
                _LOG,
                "ui_cache.write_failed",
                level="WARNING",
                path=str(self._path),
                key=key,
                error=str(exc),
            )
            return False
        log_event(
            _LOG,
            "ui_cache.deleted",
            level="DEBUG",
            path=str(self._path),
            key=key,
        )
        return True

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self._path.with_name(self._path.name + ".lock")
        with open(lock_path, "a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _read_entries_unlocked(self) -> dict[str, Any]:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            document = json.loads(raw)
        except ValueError:
            log_event(
                _LOG,
                "ui_cache.corrupt",
                level="WARNING",
                path=str(self._path),
            )
            return {}
        if not isinstance(document, dict):
            return {}
        entries = document.get("entries")
        if not isinstance(entries, dict):
            return {}
        return dict(entries)

    def _write_entries_unlocked(self, entries: dict[str, Any]) -> None:
        document = {"version": 1, "entries": entries}
        payload = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self._path.name}.", dir=str(self._path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self._path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


__all__ = [
    "DEFAULT_CACHE_RELATIVE",
    "ENV_UI_CACHE_PATH",
    "UICache",
    "default_ui_cache_path",
]
