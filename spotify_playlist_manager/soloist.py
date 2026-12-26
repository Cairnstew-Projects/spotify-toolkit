"""Spotify Soloist headless Connect client wrapper.

Spotify Soloist is an official headless Spotify Connect player that supports
local audio output, `soloist ctl` control, and a local WebSocket API.  This
module wraps it for the playlist manager: start/stop the daemon, discover its
WebSocket endpoint, run `soloist ctl` commands, and convert its
`playback_state` JSON into our :class:`~spotify_playlist_manager.models.NowPlaying`.

The Soloist binary is not vendored (Spotify asks users to download it
themselves and not redistribute it).  Point ``SOLOIST_BINARY`` at the
executable or put it on PATH.  The API key is read from ``SOLOIST_API_KEY`` or
passed explicitly; it is never written to logs.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import SpotifyPlaylistError
from .logging_config import RedactionFilter, log_event
from .models import NowPlaying, PlaybackContext, Track, cover_image_url
from .storage import xdg_base

_SOLOIST_LOG = logging.getLogger("spotify_playlist_manager.soloist")

ENV_SOLOIST_BINARY = "SOLOIST_BINARY"
ENV_SOLOIST_API_KEY = "SOLOIST_API_KEY"
ENV_SOLOIST_DATA_DIR = "SOLOIST_DATA_DIR"
ENV_SOLOIST_CACHE_DIR = "SOLOIST_CACHE_DIR"

DEFAULT_DEVICE_NAME = "Spm-Soloist"
DEFAULT_LOG_PATH = "soloist.log"
DEFAULT_WS = "127.0.0.1:0"
STARTUP_WAIT = 15.0
EXIT_BUILD_EXPIRED = 10


class SoloistError(SpotifyPlaylistError):
    """Raised when the Spotify Soloist binary/daemon/ctl command fails."""


def find_soloist() -> str:
    """Return the ``soloist`` executable path, raising a clear error if absent."""
    override = os.environ.get(ENV_SOLOIST_BINARY, "").strip()
    if override:
        log_event(
            _SOLOIST_LOG,
            "soloist.binary_resolved",
            level="DEBUG",
            path=override,
            source="env",
            env=ENV_SOLOIST_BINARY,
        )
        return override
    path = shutil.which("soloist")
    if not path:
        log_event(
            _SOLOIST_LOG,
            "soloist.binary_missing",
            level="DEBUG",
            env=ENV_SOLOIST_BINARY,
            path_env=os.environ.get("PATH", ""),
        )
        raise SoloistError(
            "soloist is not on PATH. Download the official build from "
            "https://developer.spotify.com/personal/documentation/soloist/"
            "reference/downloads-and-updates and set SOLOIST_BINARY or add "
            "it to PATH."
        )
    log_event(
        _SOLOIST_LOG,
        "soloist.binary_resolved",
        level="DEBUG",
        path=path,
        source="PATH",
    )
    return path


def _xdg_dir(env_name: str, xdg_env: str, fallback: str) -> Path:
    override = os.environ.get(env_name, "").strip()
    if override:
        return Path(override).expanduser()
    return xdg_base(xdg_env, fallback) / "soloist"


def default_data_dir() -> Path:
    """Soloist's Linux data dir (``$SOLOIST_DATA_DIR`` or XDG)."""
    return _xdg_dir(ENV_SOLOIST_DATA_DIR, "XDG_DATA_HOME", ".local/share")


def default_cache_dir() -> Path:
    """Soloist's Linux cache dir (``$SOLOIST_CACHE_DIR`` or XDG)."""
    return _xdg_dir(ENV_SOLOIST_CACHE_DIR, "XDG_CACHE_HOME", ".cache")


def _redact_args(args: list[str]) -> list[str]:
    """Redact ``-k/--api-key`` values and ``spak_`` tokens from argv."""
    safe = RedactionFilter.redact_argv(args)
    out: list[str] = []
    skip = False
    for item in safe:
        if skip:
            out.append("[REDACTED]")
            skip = False
            continue
        if item in ("-k", "--api-key"):
            out.append(item)
            skip = True
        else:
            out.append(item)
    return out


@dataclass(slots=True)
class SoloistDevice:
    """A Spotify Soloist daemon managed as a subprocess."""

    name: str = DEFAULT_DEVICE_NAME
    api_key: str | None = None
    data_dir: str | None = None
    cache_dir: str | None = None
    ws: str | None = DEFAULT_WS
    audio_device: str | None = None
    initial_volume: int | None = None
    extra_args: list[str] = field(default_factory=list)
    binary: str | None = None
    log_path: str = DEFAULT_LOG_PATH

    _proc: subprocess.Popen | None = field(default=None, repr=False, init=False)
    _log_fh: object | None = field(default=None, repr=False, init=False)

    @property
    def binary_path(self) -> str:
        return self.binary or find_soloist()

    @property
    def data_path(self) -> Path:
        return (
            Path(self.data_dir).expanduser()
            if self.data_dir
            else default_data_dir()
        )

    @property
    def cache_path(self) -> Path:
        return (
            Path(self.cache_dir).expanduser()
            if self.cache_dir
            else default_cache_dir()
        )

    @property
    def api_key_value(self) -> str:
        return (self.api_key or os.environ.get(ENV_SOLOIST_API_KEY) or "").strip()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def ws_endpoint(self) -> str | None:
        """Discovered ``ws://addr:port`` from the data directory, or None."""
        data = self.data_path
        try:
            addr = (data / "ws.addr").read_text(encoding="utf-8").strip()
            port = (data / "ws.port").read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not addr or not port:
            return None
        return f"ws://{addr}:{port}"

    def command(self) -> list[str]:
        """Build the daemon command line (contains the API key when set)."""
        cmd = [
            self.binary_path,
            "-n", self.name,
            "-D", str(self.data_path),
            "-C", str(self.cache_path),
        ]
        if self.ws:
            cmd += ["-w", self.ws]
        if self.audio_device:
            cmd += ["-d", self.audio_device]
        if self.initial_volume is not None:
            cmd += ["-i", str(self.initial_volume)]
        if self.api_key_value:
            cmd += ["-k", self.api_key_value]
        cmd += self.extra_args
        return cmd

    def start(self) -> None:
        """Spawn the Soloist daemon (does not wait for readiness)."""
        if self.running:
            log_event(
                _SOLOIST_LOG,
                "soloist.start_skipped",
                level="DEBUG",
                device_name=self.name,
                pid=self._proc.pid if self._proc is not None else None,
            )
            return
        self.data_path.mkdir(parents=True, exist_ok=True)
        self.cache_path.mkdir(parents=True, exist_ok=True)
        cmd = self.command()
        safe_cmd = _redact_args(cmd)
        log_event(
            _SOLOIST_LOG,
            "soloist.start",
            device_name=self.name,
            argv=safe_cmd,
            data_path=str(self.data_path),
            cache_path=str(self.cache_path),
            log_path=self.log_path,
        )
        try:
            self._log_fh = open(self.log_path, "a", encoding="utf-8")
            self._proc = subprocess.Popen(
                cmd,
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except Exception as exc:
            if self._log_fh is not None:
                handle = self._log_fh
                self._log_fh = None
                handle.close()
            self._proc = None
            log_event(
                _SOLOIST_LOG,
                "soloist.start_failed",
                level="ERROR",
                device_name=self.name,
                argv=safe_cmd,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise
        log_event(
            _SOLOIST_LOG,
            "soloist.started",
            level="DEBUG",
            device_name=self.name,
            pid=self._proc.pid if self._proc is not None else None,
        )

    def wait_until_ready(self, timeout: float = STARTUP_WAIT) -> str | None:
        """Wait for runtime files/WebSocket endpoint; fail on early exit."""
        deadline = time.monotonic() + timeout
        started = time.monotonic()
        data = self.data_path
        log_event(
            _SOLOIST_LOG,
            "soloist.wait_ready",
            level="DEBUG",
            device_name=self.name,
            data_path=str(data),
            timeout_seconds=timeout,
        )
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                code = self._proc.returncode
                if code == EXIT_BUILD_EXPIRED:
                    log_event(
                        _SOLOIST_LOG,
                        "soloist.exited",
                        level="ERROR",
                        device_name=self.name,
                        returncode=code,
                        reason="build_expired",
                        log_path=self.log_path,
                    )
                    raise SoloistError(
                        "Spotify Soloist build expired; download a newer build."
                    )
                log_event(
                    _SOLOIST_LOG,
                    "soloist.exited",
                    level="ERROR",
                    device_name=self.name,
                    returncode=code,
                    log_path=self.log_path,
                )
                raise SoloistError(
                    f"Spotify Soloist exited with code {code}; see {self.log_path}"
                )
            pid_ok = (data / "soloist.pid").exists()
            endpoint = self.ws_endpoint if self.ws else None
            if pid_ok and (endpoint or not self.ws):
                log_event(
                    _SOLOIST_LOG,
                    "soloist.ready",
                    device_name=self.name,
                    ws_endpoint=endpoint,
                    wait_seconds=round(time.monotonic() - started, 3),
                )
                return endpoint
            time.sleep(0.1)
        log_event(
            _SOLOIST_LOG,
            "soloist.ready_timeout",
            level="ERROR",
            device_name=self.name,
            timeout_seconds=timeout,
            data_path=str(data),
            log_path=self.log_path,
        )
        raise SoloistError(
            f"Spotify Soloist did not become ready within {timeout:g}s; "
            f"see {self.log_path}"
        )

    def stop(self) -> None:
        """Terminate the daemon and close its log file."""
        if self._proc is not None and self._proc.poll() is None:
            pid = self._proc.pid
            self._proc.terminate()
            forced = False
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                forced = True
            log_event(
                _SOLOIST_LOG,
                "soloist.stop",
                device_name=self.name,
                pid=pid,
                returncode=self._proc.returncode,
                forced_kill=forced,
            )
        elif self._proc is not None:
            log_event(
                _SOLOIST_LOG,
                "soloist.stop_skipped",
                level="DEBUG",
                device_name=self.name,
                pid=self._proc.pid,
                returncode=self._proc.returncode,
            )
        self._proc = None
        if self._log_fh is not None:
            handle = self._log_fh
            self._log_fh = None
            handle.close()  # type: ignore[union-attr]

    def __enter__(self) -> "SoloistDevice":
        self.start()
        self.wait_until_ready()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def ctl(
        self,
        *args: str,
        check: bool = False,
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[str]:
        """Run ``soloist ctl -D <data-dir> <args...>``."""
        command = [
            self.binary_path,
            "ctl",
            "-D", str(self.data_path),
            *args,
        ]
        safe_args = _redact_args(list(args))
        read_only = bool(args) and args[0] in ("now", "status")
        started = time.monotonic()
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except Exception as exc:
            elapsed_ms = round((time.monotonic() - started) * 1000)
            log_event(
                _SOLOIST_LOG,
                "soloist.ctl_failed",
                level="ERROR" if check else "DEBUG",
                ctl_args=safe_args,
                data_path=str(self.data_path),
                error_type=type(exc).__name__,
                error=str(exc),
                duration_ms=elapsed_ms,
            )
            raise
        elapsed_ms = round((time.monotonic() - started) * 1000)
        if result.returncode != 0:
            message = (result.stderr or result.stdout or "").strip()
            log_event(
                _SOLOIST_LOG,
                "soloist.ctl_failed" if check else "soloist.ctl_nonzero",
                level="ERROR" if check else "DEBUG",
                ctl_args=safe_args,
                data_path=str(self.data_path),
                returncode=result.returncode,
                duration_ms=elapsed_ms,
                error=message[:500],
            )
            if check:
                raise SoloistError(
                    f"soloist ctl {' '.join(args)} failed "
                    f"(code {result.returncode}): {message}"
                )
            return result
        log_event(
            _SOLOIST_LOG,
            "soloist.ctl",
            level="DEBUG" if read_only else "INFO",
            ctl_args=safe_args,
            data_path=str(self.data_path),
            returncode=0,
            duration_ms=elapsed_ms,
        )
        return result

    def status_text(self) -> str:
        result = self.ctl("status")
        text = (result.stdout or result.stderr or "").strip()
        log_event(
            _SOLOIST_LOG,
            "soloist.status",
            level="DEBUG",
            device_name=self.name,
            returncode=result.returncode,
            logged_in="logged in: yes" in text.lower(),
        )
        return text

    def is_logged_in(self) -> bool:
        return "logged in: yes" in self.status_text().lower()

    def playback_state(self) -> dict[str, Any] | None:
        """Return Soloist's raw ``playback_state`` JSON, or None if unavailable."""
        result = self.ctl("now", "--json")
        if result.returncode != 0:
            return None
        try:
            data = json.loads(result.stdout)
        except ValueError as exc:
            log_event(
                _SOLOIST_LOG,
                "soloist.state_parse_failed",
                level="DEBUG",
                device_name=self.name,
                error=str(exc),
                stdout_prefix=(result.stdout or "")[:200],
            )
            return None
        if not isinstance(data, dict):
            log_event(
                _SOLOIST_LOG,
                "soloist.state_unexpected",
                level="DEBUG",
                device_name=self.name,
                document_type=type(data).__name__,
            )
            return None
        return data

    def now_playing(self) -> NowPlaying | None:
        """Convert Soloist's playback state to a :class:`NowPlaying`."""
        return now_playing_from_soloist(
            self.playback_state(), device_name=self.name
        )

    # Convenience control wrappers -------------------------------------

    def play(self, uri: str | None = None, *, check: bool = True) -> None:
        self.ctl("play", *([uri] if uri else []), check=check)

    def pause(self, *, check: bool = True) -> None:
        self.ctl("pause", check=check)

    def next_track(self, *, check: bool = True) -> None:
        self.ctl("next", check=check)

    def previous_track(self, *, check: bool = True) -> None:
        self.ctl("prev", check=check)

    def seek(self, position_ms: int, *, check: bool = True) -> None:
        self.ctl("seek", str(max(0, int(position_ms))), check=check)

    def set_volume(self, volume: int, *, check: bool = True) -> None:
        self.ctl("volume", str(max(0, min(100, int(volume)))), check=check)

    def set_shuffle(self, enabled: bool, *, check: bool = True) -> None:
        self.ctl("shuffle", "on" if enabled else "off", check=check)

    def set_repeat(self, mode: str, *, check: bool = True) -> None:
        if mode not in ("off", "context", "track"):
            raise ValueError("repeat mode must be 'off', 'context', or 'track'")
        self.ctl("repeat", mode, check=check)

    def add_to_queue(self, uri: str, *, check: bool = True) -> None:
        self.ctl("add-to-queue", uri, check=check)

    def activate(self, *, check: bool = True) -> None:
        self.ctl("activate", check=check)

    def deactivate(self, *, check: bool = True) -> None:
        self.ctl("deactivate", check=check)


def setup_api_key(
    api_key: str,
    *,
    data_dir: str | Path | None = None,
    binary: str | None = None,
) -> None:
    """Store a Soloist API key via ``soloist setup-api-key`` (stdin, not argv)."""
    key = api_key.strip()
    if not key:
        raise SoloistError("Soloist API key is empty")
    data = Path(data_dir).expanduser() if data_dir else default_data_dir()
    data.mkdir(parents=True, exist_ok=True)
    argv = [
        binary or find_soloist(),
        "setup-api-key",
        "--data-dir", str(data),
    ]
    log_event(
        _SOLOIST_LOG,
        "soloist.setup_api_key",
        data_path=str(data),
        key_length=len(key),
    )
    try:
        result = subprocess.run(
            argv,
            input=key,
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
    except Exception as exc:
        log_event(
            _SOLOIST_LOG,
            "soloist.setup_api_key_failed",
            level="ERROR",
            data_path=str(data),
            error_type=type(exc).__name__,
            error=str(exc),
        )
        raise
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip()
        log_event(
            _SOLOIST_LOG,
            "soloist.setup_api_key_failed",
            level="ERROR",
            data_path=str(data),
            returncode=result.returncode,
            error=message[:500],
        )
        raise SoloistError(
            f"soloist setup-api-key failed (code {result.returncode}): {message}"
        )
    log_event(
        _SOLOIST_LOG,
        "soloist.setup_api_key_done",
        data_path=str(data),
        returncode=0,
    )


def soloist_status(
    data_dir: str | Path | None = None,
    *,
    binary: str | None = None,
) -> str:
    """Return human-readable ``soloist ctl status`` output."""
    device = SoloistDevice(data_dir=str(data_dir) if data_dir else None, binary=binary)
    return device.status_text()


def _entity_to_track(entity: dict[str, Any] | None) -> Track:
    entity = entity if isinstance(entity, dict) else {}
    uri = str(entity.get("uri") or "")
    parts = uri.split(":")
    track_id = parts[-1] if len(parts) >= 3 else ""
    decorations = entity.get("decorations")
    if not isinstance(decorations, dict):
        decorations = {}
    identity = decorations.get("identity")
    if not isinstance(identity, dict):
        identity = {}
    name = str(identity.get("name") or "")
    creators = decorations.get("creators")
    if not isinstance(creators, list):
        creators = []
    artists: list[str] = []
    for creator in creators:
        if not isinstance(creator, dict):
            continue
        nested = creator.get("entity")
        if not isinstance(nested, dict):
            nested = creator
        nested_dec = nested.get("decorations")
        if not isinstance(nested_dec, dict):
            nested_dec = {}
        nested_identity = nested_dec.get("identity")
        if not isinstance(nested_identity, dict):
            nested_identity = {}
        artist_name = str(nested_identity.get("name") or "")
        if artist_name:
            artists.append(artist_name)
    parent = decorations.get("parent")
    parent = parent if isinstance(parent, dict) else {}
    parent_entity = parent.get("entity")
    parent_entity = parent_entity if isinstance(parent_entity, dict) else {}
    parent_dec = parent_entity.get("decorations")
    parent_dec = parent_dec if isinstance(parent_dec, dict) else {}
    parent_identity = parent_dec.get("identity")
    parent_identity = parent_identity if isinstance(parent_identity, dict) else {}
    album = str(parent_identity.get("name") or "")
    visual_identity = decorations.get("visual_identity")
    visual_identity = visual_identity if isinstance(visual_identity, dict) else {}
    image_url = cover_image_url(visual_identity.get("cover"))
    playback = decorations.get("playback")
    playback = playback if isinstance(playback, dict) else {}
    try:
        duration_ms = max(0, int(playback.get("duration_ms") or 0))
    except (TypeError, ValueError):
        duration_ms = 0
    return Track(
        id=track_id,
        name=name,
        artists=artists,
        album=album,
        uri=uri,
        duration_ms=duration_ms,
        image_url=image_url,
    )


def now_playing_from_soloist(
    state: dict[str, Any] | None,
    *,
    device_name: str = "",
) -> NowPlaying | None:
    """Convert Soloist's ``playback_state`` JSON into a :class:`NowPlaying`."""
    if not isinstance(state, dict):
        return None
    status = str(state.get("status") or "idle")
    if status == "idle":
        return None
    track = _entity_to_track(state.get("item"))
    context_entity = state.get("context")
    if not isinstance(context_entity, dict):
        context_entity = {}
    context = PlaybackContext(
        type=str(context_entity.get("entity_type") or ""),
        uri=str(context_entity.get("uri") or ""),
    )
    position = state.get("position")
    if not isinstance(position, dict):
        position = {}
    try:
        progress_ms = max(0, int(position.get("position_ms") or 0))
    except (TypeError, ValueError):
        progress_ms = 0
    options = state.get("options")
    if not isinstance(options, dict):
        options = {}
    try:
        volume = max(0, min(100, int(state.get("volume") or 0)))
    except (TypeError, ValueError):
        volume = 0
    try:
        speed = float(position.get("speed") or 0.0)
    except (TypeError, ValueError):
        speed = 0.0
    return NowPlaying(
        track=track,
        is_playing=status == "playing" or (status == "buffering" and speed > 0),
        progress_ms=progress_ms,
        device_name=device_name,
        device_type="Soloist",
        volume_percent=volume,
        shuffle=bool(options.get("shuffle")),
        repeat=str(options.get("repeat") or "off"),
        context=context,
    )


__all__ = [
    "SoloistDevice",
    "SoloistError",
    "find_soloist",
    "default_data_dir",
    "default_cache_dir",
    "setup_api_key",
    "soloist_status",
    "now_playing_from_soloist",
]
