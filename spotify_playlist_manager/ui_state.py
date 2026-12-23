"""Persistent desktop-UI state (last used playlist).

The Caelestia dashboard tab resumes on the last playlist the user opened or
played. That preference is client state, not a rating, so it lives in a tiny
atomic JSON file under the XDG state directory.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path

from .logging_config import log_event

_LOG = logging.getLogger("spotify_playlist_manager.ui_state")

ENV_UI_STATE_PATH = "SPOTIFY_UI_STATE_PATH"
DEFAULT_STATE_RELATIVE = Path("spotify-playlist-manager") / "ui-state.json"


def default_ui_state_path() -> Path:
    """Return the UI state path, honoring env overrides and XDG_STATE_HOME."""
    override = os.environ.get(ENV_UI_STATE_PATH)
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_STATE_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "state"
    return root / DEFAULT_STATE_RELATIVE


class UIStateStore:
    """Best-effort atomic JSON store for desktop-UI preferences."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self._path = (
            Path(path).expanduser() if path is not None else default_ui_state_path()
        )
        self._lock = threading.RLock()
        self._data: dict[str, object] = {}
        self._load()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def last_playlist_id(self) -> str:
        """Return the last playlist ID used, or an empty string."""
        with self._lock:
            value = self._data.get("last_playlist_id")
            return value if isinstance(value, str) else ""

    def set_last_playlist_id(self, playlist_id: str) -> None:
        """Remember *playlist_id* as the last used playlist."""
        clean = (playlist_id or "").strip()
        if not clean:
            log_event(
                _LOG,
                "ui_state.set_ignored",
                level="DEBUG",
                path=str(self._path),
                reason="empty playlist id",
            )
            return
        with self._lock:
            if self._data.get("last_playlist_id") == clean:
                log_event(
                    _LOG,
                    "ui_state.unchanged",
                    level="DEBUG",
                    path=str(self._path),
                    playlist_id=clean,
                )
                return
            self._data["last_playlist_id"] = clean
            self._save()
        log_event(
            _LOG,
            "ui_state.last_playlist_set",
            path=str(self._path),
            playlist_id=clean,
        )

    def _load(self) -> None:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            log_event(
                _LOG,
                "ui_state.load_empty",
                level="DEBUG",
                path=str(self._path),
            )
            return
        except OSError as exc:
            log_event(
                _LOG,
                "ui_state.load_failed",
                level="WARNING",
                path=str(self._path),
                error=str(exc),
            )
            return
        try:
            data = json.loads(raw)
        except ValueError:
            log_event(
                _LOG,
                "ui_state.corrupt",
                level="WARNING",
                path=str(self._path),
            )
            return
        if isinstance(data, dict):
            self._data = dict(data)
            log_event(
                _LOG,
                "ui_state.loaded",
                level="DEBUG",
                path=str(self._path),
                last_playlist_id=self.last_playlist_id,
                keys=len(self._data),
            )
        else:
            log_event(
                _LOG,
                "ui_state.invalid_document",
                level="WARNING",
                path=str(self._path),
                document_type=type(data).__name__,
            )

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{self._path.name}.", dir=self._path.parent
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(self._data, handle, indent=2, sort_keys=True)
                    handle.write("\n")
                os.replace(tmp_name, self._path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            # UI state is a convenience; a read-only or missing state dir must
            # never break playlist browsing or playback.
            log_event(
                _LOG,
                "ui_state.save_failed",
                level="WARNING",
                path=str(self._path),
                error=str(exc),
            )
            return
        log_event(
            _LOG,
            "ui_state.saved",
            level="DEBUG",
            path=str(self._path),
            last_playlist_id=self.last_playlist_id,
        )


__all__ = [
    "DEFAULT_STATE_RELATIVE",
    "ENV_UI_STATE_PATH",
    "UIStateStore",
    "default_ui_state_path",
]
