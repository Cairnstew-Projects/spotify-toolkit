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

_LOG = logging.getLogger(__name__)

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
            return
        with self._lock:
            if self._data.get("last_playlist_id") == clean:
                return
            self._data["last_playlist_id"] = clean
            self._save()

    def _load(self) -> None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            self._data = dict(data)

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
            _LOG.debug("could not persist UI state to %s: %s", self._path, exc)


__all__ = [
    "DEFAULT_STATE_RELATIVE",
    "ENV_UI_STATE_PATH",
    "UIStateStore",
    "default_ui_state_path",
]
