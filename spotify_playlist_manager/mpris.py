"""MPRIS bridge for the playlist manager / Spotify Soloist client.

Caelestia's media card and bar (like most Linux desktops) consume MPRIS over
D-Bus.  Spotify Soloist has a local WebSocket/``ctl`` API but no MPRIS, so
this module exposes a playback state + control bridge on
``org.mpris.MediaPlayer2.<instance>`` backed by either:

* :class:`SoloistBackend` — local ``soloist ctl`` calls (no Web API quota use),
* :class:`WebApiBackend` — Spotify Web API playback endpoints (fallback when
  Soloist is not running).

``dbus-next`` is imported lazily so the pure mapping helpers (and the rest of
the package) work without D-Bus installed.
"""

from __future__ import annotations

import asyncio
import logging
import re
import signal
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from .artwork import ArtworkCache
from .logging_config import log_event
from .models import NowPlaying
from .soloist import SoloistDevice, SoloistError

_MPRIS_LOG = logging.getLogger("spotify_playlist_manager.mpris")

MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
DEFAULT_BUS_NAME = "org.mpris.MediaPlayer2.spotify_playlist_manager"
DEFAULT_IDENTITY = "Spotify"
DEFAULT_DESKTOP_ENTRY = "spotify-playlist-manager"
NO_TRACK_ID = "/org/mpris/MediaPlayer2/TrackList/NoTrack"

# The Web API fallback is not a local daemon: polling /me/player every second
# is ~86k requests/day and burns the personal quota. Keep fallback polling
# gentle while Soloist (local ctl, no API quota) stays at the requested rate.
WEB_API_POLL_INTERVAL_FLOOR = 10.0
WEB_API_IDLE_POLL_INTERVAL = 60.0
# How often the auto backend re-probes local Soloist while on the Web API
# fallback (local `soloist ctl` calls, no Web API quota).
AUTO_REPROBE_INTERVAL = 5.0

_SAFE_TRACK_CHARS = re.compile(r"[^A-Za-z0-9_]")


class MprisError(Exception):
    """Raised when the MPRIS bridge cannot start."""


def track_object_path(track_id: str) -> str:
    """Return a valid MPRIS ``mpris:trackid`` object path for a Spotify id."""
    clean = _SAFE_TRACK_CHARS.sub("_", (track_id or "").strip())
    if not clean:
        return NO_TRACK_ID
    # Object path elements cannot start with a digit; the `t` prefix also
    # keeps the element non-empty for every Spotify base62 id.
    return f"/com/spotify/track/t{clean}"


def loop_status_from_repeat(repeat: str) -> str:
    """Map Spotify repeat state to MPRIS ``LoopStatus``."""
    value = (repeat or "off").strip().lower()
    if value in ("track", "one"):
        return "Track"
    if value in ("context", "playlist", "all"):
        return "Playlist"
    return "None"


def repeat_from_loop_status(loop_status: str) -> str:
    """Map MPRIS ``LoopStatus`` back to Spotify repeat state."""
    value = (loop_status or "None").strip().lower()
    if value == "track":
        return "track"
    if value == "playlist":
        return "context"
    return "off"


def build_metadata(now: NowPlaying | None) -> dict[str, tuple[str, Any]]:
    """Build MPRIS metadata as ``{name: (dbus_signature, value)}`` pairs."""
    if now is None:
        return {"mpris:trackid": ("o", NO_TRACK_ID)}
    track = now.track
    metadata: dict[str, tuple[str, Any]] = {
        "mpris:trackid": ("o", track_object_path(track.id)),
    }
    if track.name:
        metadata["xesam:title"] = ("s", track.name)
    if track.artists:
        metadata["xesam:artist"] = ("as", list(track.artists))
    if track.album:
        metadata["xesam:album"] = ("s", track.album)
    if track.duration_ms > 0:
        metadata["mpris:length"] = ("x", int(track.duration_ms) * 1000)
    if track.image_url:
        metadata["mpris:artUrl"] = ("s", track.image_url)
    if track.id:
        metadata["xesam:url"] = ("s", f"https://open.spotify.com/track/{track.id}")
    return metadata


@dataclass(slots=True)
class MprisState:
    """Snapshot of the properties exposed through ``MediaPlayer2.Player``."""

    playback_status: str = "Stopped"
    loop_status: str = "None"
    shuffle: bool = False
    volume: float = 1.0
    metadata: dict[str, tuple[str, Any]] = field(default_factory=dict)
    position_ms: int = 0
    duration_ms: int = 0
    track_id: str = NO_TRACK_ID


def state_from_now_playing(now: NowPlaying | None) -> MprisState:
    """Convert a :class:`NowPlaying` snapshot into MPRIS state."""
    if now is None:
        return MprisState()
    status = "Playing" if now.is_playing else "Paused"
    volume = max(0, min(100, int(now.volume_percent or 0))) / 100.0
    metadata = build_metadata(now)
    return MprisState(
        playback_status=status,
        loop_status=loop_status_from_repeat(now.repeat),
        shuffle=bool(now.shuffle),
        volume=volume,
        metadata=metadata,
        position_ms=max(0, int(now.progress_ms or 0)),
        duration_ms=max(0, int(now.track.duration_ms or 0)),
        track_id=metadata["mpris:trackid"][1],
    )


class PlaybackBackend(Protocol):
    """Playback state + controls backing the MPRIS service."""

    def now_playing(self) -> NowPlaying | None: ...
    def play(self, uri: str | None = None) -> None: ...
    def pause(self) -> None: ...
    def next(self) -> None: ...
    def previous(self) -> None: ...
    def seek(self, position_ms: int) -> None: ...
    def set_volume(self, percent: int) -> None: ...
    def set_shuffle(self, enabled: bool) -> None: ...
    def set_repeat(self, mode: str) -> None: ...


class SoloistBackend:
    """Backend that talks to a local Spotify Soloist daemon via ``ctl``."""

    poll_interval_floor = 0.0
    idle_poll_interval = 0.0

    def __init__(self, device: SoloistDevice):
        self.device = device

    def now_playing(self) -> NowPlaying | None:
        return self.device.now_playing()

    def play(self, uri: str | None = None) -> None:
        self.device.play(uri)

    def pause(self) -> None:
        self.device.pause()

    def next(self) -> None:
        self.device.next_track()

    def previous(self) -> None:
        self.device.previous_track()

    def seek(self, position_ms: int) -> None:
        self.device.seek(position_ms)

    def set_volume(self, percent: int) -> None:
        self.device.set_volume(percent)

    def set_shuffle(self, enabled: bool) -> None:
        self.device.set_shuffle(enabled)

    def set_repeat(self, mode: str) -> None:
        self.device.set_repeat(mode)


class WebApiBackend:
    """Backend that drives the account's active Spotify Connect device."""

    poll_interval_floor = WEB_API_POLL_INTERVAL_FLOOR
    idle_poll_interval = WEB_API_IDLE_POLL_INTERVAL

    def __init__(self, manager: Any):
        self.manager = manager

    def now_playing(self) -> NowPlaying | None:
        return self.manager.now_playing()

    def play(self, uri: str | None = None) -> None:
        client = self.manager.client
        if not uri:
            client.start_playback()
        elif ":track:" in uri or uri.startswith("spotify:episode:"):
            client.start_playback(uris=[uri])
        else:
            client.start_playback(context_uri=uri)

    def pause(self) -> None:
        self.manager.client.pause_playback()

    def next(self) -> None:
        self.manager.client.next_track()

    def previous(self) -> None:
        self.manager.client.previous_track()

    def seek(self, position_ms: int) -> None:
        self.manager.client.seek_track(max(0, int(position_ms)))

    def set_volume(self, percent: int) -> None:
        self.manager.client.volume(max(0, min(100, int(percent))))

    def set_shuffle(self, enabled: bool) -> None:
        self.manager.client.shuffle(bool(enabled))

    def set_repeat(self, mode: str) -> None:
        self.manager.client.repeat(mode)


def _soloist_device_fields(device: Any) -> dict[str, Any]:
    return {
        "device_name": getattr(device, "name", None),
        "data_path": (
            str(device.data_path)
            if getattr(device, "data_path", None) is not None
            else None
        ),
    }


def soloist_reachable(device: SoloistDevice) -> bool:
    """True when a Soloist daemon is running and answers ``ctl now``."""
    try:
        reachable = device.playback_state() is not None
    except SoloistError as exc:
        log_event(
            _MPRIS_LOG,
            "mpris.soloist_probe",
            level="DEBUG",
            reachable=False,
            error=str(exc),
            **_soloist_device_fields(device),
        )
        return False
    except Exception as exc:  # noqa: BLE001 - probe must not break backend selection
        log_event(
            _MPRIS_LOG,
            "mpris.soloist_probe",
            level="DEBUG",
            reachable=False,
            error_type=type(exc).__name__,
            error=str(exc),
            **_soloist_device_fields(device),
        )
        return False
    log_event(
        _MPRIS_LOG,
        "mpris.soloist_probe",
        level="DEBUG",
        reachable=reachable,
        **_soloist_device_fields(device),
    )
    return reachable


def choose_backend(
    kind: str,
    *,
    soloist_device: SoloistDevice | None = None,
    manager_factory: Any = None,
) -> PlaybackBackend:
    """Build the backend selected by ``auto`` / ``soloist`` / ``web``."""
    kind = (kind or "auto").strip().lower()
    if kind not in ("auto", "soloist", "web"):
        raise MprisError(f"unknown MPRIS backend: {kind!r}")

    device = soloist_device
    if kind in ("auto", "soloist") and device is None:
        device = SoloistDevice()

    reachable = kind == "soloist"
    if kind == "auto" and device is not None:
        reachable = soloist_reachable(device)

    if kind == "soloist" or (kind == "auto" and reachable):
        if device is None:  # pragma: no cover - defensive
            raise MprisError("no Soloist device configured")
        log_event(
            _MPRIS_LOG,
            "mpris.backend_selected",
            backend="soloist",
            requested=kind,
            reason="explicit" if kind == "soloist" else "reachable",
            **_soloist_device_fields(device),
        )
        return SoloistBackend(device)

    if manager_factory is None:
        from .client import PlaylistManager

        manager_factory = PlaylistManager.from_env
    log_event(
        _MPRIS_LOG,
        "mpris.backend_selected",
        backend="web",
        requested=kind,
        device_present=device is not None,
        reason=(
            "explicit"
            if kind == "web"
            else "probe_failed"
            if device is not None
            else "no_soloist_device"
        ),
    )
    return WebApiBackend(manager_factory())


def backend_name(backend: Any) -> str:
    """Human-facing class name of a (possibly dynamic) playback backend."""
    return str(getattr(backend, "backend_name", type(backend).__name__))


class AutoBackend:
    """Auto-selected playback backend that can upgrade from Web API to Soloist.

    ``choose_backend("auto")`` probes Soloist once.  A long-lived service can
    race with Soloist startup/login and land on the Web API fallback forever.
    This backend keeps the current concrete backend and periodically re-probes
    local Soloist while the Web API fallback is active, switching to
    :class:`SoloistBackend` as soon as it answers.  Controls probe immediately
    so the next user action uses the local path.  The wrapper exposes the
    active backend's poll cadence so the MPRIS bridge slows down with the Web
    API fallback and speeds up after switching to Soloist.
    """

    def __init__(
        self,
        soloist_device: SoloistDevice,
        *,
        manager_factory: Any = None,
        reprobe_interval: float = AUTO_REPROBE_INTERVAL,
        clock: Any = time.monotonic,
    ) -> None:
        self.soloist_device = soloist_device
        self._manager_factory = manager_factory
        self._reprobe_interval = max(0.0, float(reprobe_interval))
        self._clock = clock
        self._backend: PlaybackBackend = choose_backend(
            "auto",
            soloist_device=soloist_device,
            manager_factory=manager_factory,
        )
        self._last_probe = float(self._clock())
        self._last_web_call: float | None = None
        self._web_stopped = False

    @property
    def active_backend(self) -> PlaybackBackend:
        return self._backend

    @property
    def backend_name(self) -> str:
        return type(self._backend).__name__

    @property
    def poll_interval_floor(self) -> float:
        return float(getattr(self._backend, "poll_interval_floor", 0.0) or 0.0)

    @property
    def idle_poll_interval(self) -> float:
        if isinstance(self._backend, WebApiBackend):
            # Keep waking often enough to re-probe local Soloist even while
            # the Web API fallback is stopped; now_playing() throttles the
            # actual Web API calls to WEB_API_IDLE_POLL_INTERVAL.
            return float(AUTO_REPROBE_INTERVAL)
        return float(getattr(self._backend, "idle_poll_interval", 0.0) or 0.0)

    def _maybe_switch(self, *, force: bool = False) -> bool:
        """Upgrade to Soloist when reachable; return True if switched."""
        if not isinstance(self._backend, WebApiBackend):
            return False
        now = float(self._clock())
        if not force and now - self._last_probe < self._reprobe_interval:
            return False
        self._last_probe = now
        if not soloist_reachable(self.soloist_device):
            return False
        self._backend = SoloistBackend(self.soloist_device)
        log_event(
            _MPRIS_LOG,
            "mpris.backend_switched",
            backend="soloist",
            previous_backend="web",
            requested="auto",
            reason="reachable",
            **_soloist_device_fields(self.soloist_device),
        )
        return True

    def now_playing(self) -> NowPlaying | None:
        if self._maybe_switch():
            return self._backend.now_playing()
        if isinstance(self._backend, WebApiBackend):
            now = float(self._clock())
            if (
                self._last_web_call is not None
                and self._web_stopped
                and now - self._last_web_call < WEB_API_IDLE_POLL_INTERVAL
            ):
                # Cached Stopped: skip /me/player while we keep probing Soloist.
                return None
            result = self._backend.now_playing()
            self._last_web_call = now
            self._web_stopped = result is None
            return result
        return self._backend.now_playing()

    def _control(self, name: str, *args: Any) -> Any:
        self._maybe_switch(force=True)
        return getattr(self._backend, name)(*args)

    def play(self, uri: str | None = None) -> None:
        self._control("play", uri)

    def pause(self) -> None:
        self._control("pause")

    def next(self) -> None:
        self._control("next")

    def previous(self) -> None:
        self._control("previous")

    def seek(self, position_ms: int) -> None:
        self._control("seek", position_ms)

    def set_volume(self, percent: int) -> None:
        self._control("set_volume", percent)

    def set_shuffle(self, enabled: bool) -> None:
        self._control("set_shuffle", enabled)

    def set_repeat(self, mode: str) -> None:
        self._control("set_repeat", mode)


def choose_mpris_backend(
    kind: str,
    *,
    soloist_device: SoloistDevice | None = None,
    manager_factory: Any = None,
    reprobe_interval: float = AUTO_REPROBE_INTERVAL,
) -> PlaybackBackend:
    """Build the backend for the long-lived MPRIS bridge.

    Explicit ``soloist``/``web`` modes stay fixed; ``auto`` returns an
    :class:`AutoBackend` that can upgrade from Web API to Soloist at runtime.
    """
    clean = (kind or "auto").strip().lower()
    if clean != "auto":
        return choose_backend(
            clean,
            soloist_device=soloist_device,
            manager_factory=manager_factory,
        )
    device = soloist_device
    if device is None:
        device = SoloistDevice()
    return AutoBackend(
        device,
        manager_factory=manager_factory,
        reprobe_interval=reprobe_interval,
    )


class MprisController:
    """Owns MPRIS state/controls; the D-Bus layer delegates to it."""

    def __init__(
        self,
        backend: PlaybackBackend,
        *,
        identity: str = DEFAULT_IDENTITY,
        desktop_entry: str = DEFAULT_DESKTOP_ENTRY,
        shuffle_coordinator: Any = None,
        artwork_cache: ArtworkCache | None = None,
    ) -> None:
        self.backend = backend
        self.identity = identity or DEFAULT_IDENTITY
        self.desktop_entry = desktop_entry or DEFAULT_DESKTOP_ENTRY
        self.shuffle_coordinator = shuffle_coordinator
        self.artwork_cache = artwork_cache
        self.state = MprisState()
        self.on_quit: Any = None
        self._captured_at = time.monotonic()
        self._last_refresh_error: str | None = None
        log_event(
            _MPRIS_LOG,
            "mpris.controller_init",
            level="DEBUG",
            identity=self.identity,
            desktop_entry=self.desktop_entry,
            backend=backend_name(backend),
        )

    # -- state ---------------------------------------------------------
    def refresh(self) -> dict[str, Any]:
        """Poll the backend; return changed Player properties (raw values)."""
        try:
            now = self.backend.now_playing()
        except Exception as exc:  # noqa: BLE001 - keep serving stale state
            message = str(exc)
            if self._last_refresh_error is None:
                log_event(
                    _MPRIS_LOG,
                    "mpris.refresh_failed",
                    level="WARNING",
                    backend=backend_name(self.backend),
                    error_type=type(exc).__name__,
                    error=message,
                )
            else:
                log_event(
                    _MPRIS_LOG,
                    "mpris.refresh_failed",
                    level="DEBUG",
                    backend=backend_name(self.backend),
                    error_type=type(exc).__name__,
                    error=message,
                    repeated=True,
                )
            self._last_refresh_error = message
            return {}
        if self._last_refresh_error is not None:
            log_event(
                _MPRIS_LOG,
                "mpris.refresh_recovered",
                backend=backend_name(self.backend),
                previous_error=self._last_refresh_error,
            )
            self._last_refresh_error = None

        new_state = state_from_now_playing(now)
        if now is not None and self.artwork_cache is not None:
            art_entry = new_state.metadata.get("mpris:artUrl")
            source_art = str(art_entry[1]) if art_entry else ""
            local_art = (
                self.artwork_cache.local_url(source_art) if source_art else ""
            )
            if local_art:
                new_state.metadata["mpris:artUrl"] = ("s", local_art)
            else:
                new_state.metadata.pop("mpris:artUrl", None)
        old_state = self.state
        self.state = new_state
        self._captured_at = time.monotonic()

        if (
            now is not None
            and self.shuffle_coordinator is not None
            and backend_name(self.backend) == "SoloistBackend"
        ):
            try:
                self.shuffle_coordinator.tick(now)
            except Exception as exc:  # noqa: BLE001 - never break MPRIS polling
                log_event(
                    _MPRIS_LOG,
                    "mpris.shuffle_tick_failed",
                    level="WARNING",
                    error_type=type(exc).__name__,
                    error=str(exc)[:300],
                )

        changed: dict[str, Any] = {}
        for name, attr in (
            ("PlaybackStatus", "playback_status"),
            ("LoopStatus", "loop_status"),
            ("Shuffle", "shuffle"),
            ("Volume", "volume"),
            ("Metadata", "metadata"),
        ):
            if getattr(new_state, attr) != getattr(old_state, attr):
                changed[name] = getattr(new_state, attr)
        if changed:
            log_event(
                _MPRIS_LOG,
                "mpris.state_changed",
                backend=backend_name(self.backend),
                changed=sorted(changed),
                playback_status=new_state.playback_status,
                previous_playback_status=old_state.playback_status,
                track_id=new_state.track_id,
                previous_track_id=old_state.track_id,
                volume=new_state.volume,
                loop_status=new_state.loop_status,
                shuffle=new_state.shuffle,
                duration_ms=new_state.duration_ms,
            )
        else:
            log_event(
                _MPRIS_LOG,
                "mpris.refresh",
                level="DEBUG",
                backend=backend_name(self.backend),
                playback_status=new_state.playback_status,
                track_id=new_state.track_id,
            )
        return changed

    def current_position_us(self) -> int:
        """Position in microseconds, extrapolated while playing."""
        position_ms = max(0, int(self.state.position_ms))
        if self.state.playback_status == "Playing":
            elapsed_ms = (time.monotonic() - self._captured_at) * 1000.0
            position_ms += int(elapsed_ms)
        if self.state.duration_ms > 0:
            position_ms = min(position_ms, self.state.duration_ms)
        return int(position_ms * 1000)

    # -- controls ------------------------------------------------------
    def _call(self, fn: Any, *args: Any) -> Any:
        action = getattr(fn, "__name__", str(fn))
        started = time.monotonic()
        try:
            result = fn(*args)
        except Exception as exc:  # noqa: BLE001 - never kill the bridge
            log_event(
                _MPRIS_LOG,
                "mpris.control_failed",
                level="WARNING",
                action=action,
                control_args=list(args),
                backend=backend_name(self.backend),
                error_type=type(exc).__name__,
                error=str(exc),
                duration_ms=round((time.monotonic() - started) * 1000),
            )
            return None
        log_event(
            _MPRIS_LOG,
            "mpris.control",
            action=action,
            control_args=list(args),
            backend=backend_name(self.backend),
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        self.refresh()
        return result

    def play(self, uri: str | None = None) -> None:
        self._call(self.backend.play, uri)

    def pause(self) -> None:
        self._call(self.backend.pause)

    def play_pause(self) -> None:
        if self.state.playback_status == "Playing":
            self.pause()
        else:
            self.play()

    def stop(self) -> None:
        self._call(self.backend.pause)

    def next(self) -> None:
        self._call(self.backend.next)

    def previous(self) -> None:
        self._call(self.backend.previous)

    def seek(self, offset_us: int) -> int:
        target_ms = max(0, (self.current_position_us() + int(offset_us)) // 1000)
        self._call(self.backend.seek, target_ms)
        return self.current_position_us()

    def set_position(self, track_id: str, position_us: int) -> None:
        if track_id not in ("", NO_TRACK_ID, self.state.track_id):
            return
        self._call(self.backend.seek, max(0, int(position_us) // 1000))

    def set_volume(self, value: float) -> None:
        percent = int(round(max(0.0, min(1.0, float(value))) * 100))
        self._call(self.backend.set_volume, percent)

    def set_shuffle(self, value: bool) -> None:
        self._call(self.backend.set_shuffle, bool(value))

    def set_loop_status(self, value: str) -> None:
        self._call(self.backend.set_repeat, repeat_from_loop_status(value))

    def open_uri(self, uri: str) -> None:
        self._call(self.backend.play, uri)

    def request_quit(self) -> None:
        log_event(
            _MPRIS_LOG,
            "mpris.quit_requested",
            backend=backend_name(self.backend),
        )
        if callable(self.on_quit):
            self.on_quit()


def _interface_classes() -> tuple[type, type]:
    """Define the dbus-next ServiceInterface classes lazily."""
    try:
        from dbus_next import Variant
        from dbus_next.constants import PropertyAccess
        from dbus_next.service import ServiceInterface, dbus_property, method, signal
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise MprisError(
            "dbus-next is required for MPRIS support. Install the "
            "'dbus-next' Python package (included in the Nix package/dev shell)."
        ) from exc

    class MediaPlayer2Interface(ServiceInterface):
        def __init__(self, controller: MprisController) -> None:
            super().__init__("org.mpris.MediaPlayer2")
            self._c = controller

        @method(name="Raise")
        def raise_(self):
            return None

        @method(name="Quit")
        def quit_(self):
            self._c.request_quit()
            return None

        @dbus_property(access=PropertyAccess.READ, name="CanQuit")
        def can_quit(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ, name="CanRaise")
        def can_raise(self) -> "b":
            return False

        @dbus_property(access=PropertyAccess.READ, name="HasTrackList")
        def has_track_list(self) -> "b":
            return False

        @dbus_property(access=PropertyAccess.READ, name="Identity")
        def identity(self) -> "s":
            return self._c.identity

        @dbus_property(access=PropertyAccess.READ, name="DesktopEntry")
        def desktop_entry(self) -> "s":
            return self._c.desktop_entry

        @dbus_property(access=PropertyAccess.READ, name="SupportedUriSchemes")
        def supported_uri_schemes(self) -> "as":
            return ["spotify"]

        @dbus_property(access=PropertyAccess.READ, name="SupportedMimeTypes")
        def supported_mime_types(self) -> "as":
            return []

    class PlayerInterface(ServiceInterface):
        def __init__(self, controller: MprisController) -> None:
            super().__init__("org.mpris.MediaPlayer2.Player")
            self._c = controller

        def metadata_variants(self) -> dict[str, Any]:
            return {
                key: Variant(sig, value)
                for key, (sig, value) in self._c.state.metadata.items()
            }

        @method(name="Next")
        def next_(self):
            self._c.next()
            return None

        @method(name="Previous")
        def previous_(self):
            self._c.previous()
            return None

        @method(name="Pause")
        def pause_(self):
            self._c.pause()
            return None

        @method(name="PlayPause")
        def play_pause_(self):
            self._c.play_pause()
            return None

        @method(name="Stop")
        def stop_(self):
            self._c.stop()
            return None

        @method(name="Play")
        def play_(self):
            self._c.play()
            return None

        @method(name="Seek")
        def seek_(self, offset: "x"):
            position = self._c.seek(offset)
            self.seeked(position)
            return None

        @method(name="SetPosition")
        def set_position_(self, track_id: "o", position: "x"):
            self._c.set_position(str(track_id), int(position))
            return None

        @method(name="OpenUri")
        def open_uri_(self, uri: "s"):
            self._c.open_uri(str(uri))
            return None

        @signal(name="Seeked")
        def seeked(self, position: "x") -> "x":
            return position

        @dbus_property(access=PropertyAccess.READ, name="PlaybackStatus")
        def playback_status(self) -> "s":
            return self._c.state.playback_status

        @dbus_property(access=PropertyAccess.READWRITE, name="LoopStatus")
        def loop_status(self) -> "s":
            return self._c.state.loop_status

        @loop_status.setter
        def loop_status(self, value: "s"):
            self._c.set_loop_status(str(value))

        @dbus_property(access=PropertyAccess.READWRITE, name="Rate")
        def rate(self) -> "d":
            return 1.0

        @rate.setter
        def rate(self, value: "d"):
            return None

        @dbus_property(access=PropertyAccess.READWRITE, name="Shuffle")
        def shuffle(self) -> "b":
            return self._c.state.shuffle

        @shuffle.setter
        def shuffle(self, value: "b"):
            self._c.set_shuffle(bool(value))

        @dbus_property(access=PropertyAccess.READ, name="Metadata")
        def metadata(self) -> "a{sv}":
            return self.metadata_variants()

        @dbus_property(access=PropertyAccess.READWRITE, name="Volume")
        def volume(self) -> "d":
            return self._c.state.volume

        @volume.setter
        def volume(self, value: "d"):
            self._c.set_volume(float(value))

        @dbus_property(access=PropertyAccess.READ, name="Position")
        def position(self) -> "x":
            return self._c.current_position_us()

        @dbus_property(access=PropertyAccess.READ, name="MinimumRate")
        def minimum_rate(self) -> "d":
            return 1.0

        @dbus_property(access=PropertyAccess.READ, name="MaximumRate")
        def maximum_rate(self) -> "d":
            return 1.0

        @dbus_property(access=PropertyAccess.READ, name="CanGoNext")
        def can_go_next(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ, name="CanGoPrevious")
        def can_go_previous(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ, name="CanPlay")
        def can_play(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ, name="CanPause")
        def can_pause(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ, name="CanSeek")
        def can_seek(self) -> "b":
            return True

        @dbus_property(access=PropertyAccess.READ, name="CanControl")
        def can_control(self) -> "b":
            return True

    return MediaPlayer2Interface, PlayerInterface


class MprisBridge:
    """Expose a :class:`MprisController` as an MPRIS player on the session bus."""

    def __init__(
        self,
        controller: MprisController,
        *,
        bus_name: str = DEFAULT_BUS_NAME,
        interval: float = 1.0,
    ) -> None:
        self.controller = controller
        self.bus_name = bus_name
        self.interval = max(0.1, float(interval))

    def poll_interval(self, playback_status: str = "Stopped") -> float:
        """Return the poll delay for *playback_status* on this backend.

        Local Soloist polls honour the configured interval; the Web API
        fallback is clamped to a gentle active/idle cadence so a forgotten
        MPRIS bridge cannot spray /me/player requests.
        """
        backend = self.controller.backend
        floor = float(getattr(backend, "poll_interval_floor", 0.0) or 0.0)
        if playback_status == "Stopped":
            idle = float(getattr(backend, "idle_poll_interval", 0.0) or 0.0)
            return max(self.interval, idle, 0.1)
        return max(self.interval, floor, 0.1)

    async def run(self) -> None:
        try:
            from dbus_next.aio import MessageBus
            from dbus_next.constants import BusType, NameFlag
        except ImportError as exc:  # pragma: no cover
            log_event(
                _MPRIS_LOG,
                "mpris.dbus_unavailable",
                level="ERROR",
                error=str(exc),
            )
            raise MprisError(
                "dbus-next is required for MPRIS support."
            ) from exc

        mpris_cls, player_cls = _interface_classes()
        player_iface = player_cls(self.controller)
        mpris_iface = mpris_cls(self.controller)

        log_event(
            _MPRIS_LOG,
            "mpris.bridge_starting",
            bus_name=self.bus_name,
            identity=self.controller.identity,
            interval=self.interval,
            backend=backend_name(self.controller.backend),
            poll_interval_active=self.poll_interval("Playing"),
            poll_interval_paused=self.poll_interval("Paused"),
            poll_interval_idle=self.poll_interval("Stopped"),
        )

        await asyncio.to_thread(self.controller.refresh)

        try:
            bus = await MessageBus(bus_type=BusType.SESSION).connect()
        except Exception as exc:
            log_event(
                _MPRIS_LOG,
                "mpris.dbus_connect_failed",
                level="ERROR",
                bus_name=self.bus_name,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise
        log_event(
            _MPRIS_LOG,
            "mpris.dbus_connected",
            level="DEBUG",
            bus_name=self.bus_name,
        )
        bus.export(MPRIS_OBJECT_PATH, mpris_iface)
        bus.export(MPRIS_OBJECT_PATH, player_iface)

        stop_event = asyncio.Event()
        self.controller.on_quit = stop_event.set

        # Only own the well-known MPRIS name while there is active playback
        # (playing or paused).  Desktop shells enumerate MPRIS players by bus
        # name; a permanently visible idle player would shadow other players
        # (e.g. Caelestia's media card picking Spotify over a video player).
        name_owned = False

        async def sync_name() -> None:
            nonlocal name_owned
            active = self.controller.state.playback_status != "Stopped"
            if active and not name_owned:
                try:
                    await bus.request_name(
                        self.bus_name,
                        NameFlag.REPLACE_EXISTING | NameFlag.ALLOW_REPLACEMENT,
                    )
                except Exception as exc:
                    log_event(
                        _MPRIS_LOG,
                        "mpris.name_sync_failed",
                        level="WARNING",
                        action="acquire",
                        bus_name=self.bus_name,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    return
                name_owned = True
                log_event(
                    _MPRIS_LOG,
                    "mpris.name_acquired",
                    bus_name=self.bus_name,
                    identity=self.controller.identity,
                    backend=backend_name(self.controller.backend),
                    playback_status=self.controller.state.playback_status,
                )
            elif not active and name_owned:
                try:
                    await bus.release_name(self.bus_name)
                except Exception as exc:
                    log_event(
                        _MPRIS_LOG,
                        "mpris.name_sync_failed",
                        level="WARNING",
                        action="release",
                        bus_name=self.bus_name,
                        error_type=type(exc).__name__,
                        error=str(exc),
                    )
                    return
                name_owned = False
                log_event(
                    _MPRIS_LOG,
                    "mpris.name_released",
                    bus_name=self.bus_name,
                    playback_status=self.controller.state.playback_status,
                )

        await sync_name()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._on_signal, sig, stop_event)
            except (NotImplementedError, RuntimeError) as exc:
                log_event(
                    _MPRIS_LOG,
                    "mpris.signal_handler_unavailable",
                    level="DEBUG",
                    signal=sig,
                    error_type=type(exc).__name__,
                    error=str(exc),
                )

        first_poll = True

        async def poll() -> None:
            nonlocal first_poll
            while not stop_event.is_set():
                delay = self.poll_interval(self.controller.state.playback_status)
                is_first = first_poll
                if is_first:
                    # Probe quickly once so external playback appears promptly,
                    # then settle into the backend-specific cadence.
                    delay = self.interval
                    first_poll = False
                log_event(
                    _MPRIS_LOG,
                    "mpris.poll",
                    level="DEBUG",
                    delay_seconds=delay,
                    playback_status=self.controller.state.playback_status,
                    backend=backend_name(self.controller.backend),
                    first_poll=is_first,
                )
                await asyncio.sleep(delay)
                changed = await asyncio.to_thread(self.controller.refresh)
                await sync_name()
                if changed:
                    self._emit_changes(player_iface, changed)

        poll_task = asyncio.ensure_future(poll())
        try:
            await stop_event.wait()
        finally:
            poll_task.cancel()
            try:
                await poll_task
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # noqa: BLE001 - log poll task failure
                log_event(
                    _MPRIS_LOG,
                    "mpris.poll_task_failed",
                    level="ERROR",
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
            log_event(
                _MPRIS_LOG,
                "mpris.bridge_stopped",
                bus_name=self.bus_name,
                name_owned=name_owned,
                backend=backend_name(self.controller.backend),
            )
            bus.disconnect()

    @staticmethod
    def _on_signal(sig: int, stop_event: asyncio.Event) -> None:
        log_event(
            _MPRIS_LOG,
            "mpris.signal",
            signal=signal.Signals(sig).name,
        )
        stop_event.set()

    def _emit_changes(self, player_iface: Any, changed: dict[str, Any]) -> None:
        values: dict[str, Any] = {}
        for name, value in changed.items():
            if name == "Metadata":
                values[name] = player_iface.metadata_variants()
            else:
                values[name] = value
        log_event(
            _MPRIS_LOG,
            "mpris.properties_changed",
            level="DEBUG",
            properties=sorted(values),
        )
        player_iface.emit_properties_changed(values)


def run_mpris(
    backend: PlaybackBackend,
    *,
    identity: str = DEFAULT_IDENTITY,
    desktop_entry: str = DEFAULT_DESKTOP_ENTRY,
    bus_name: str = DEFAULT_BUS_NAME,
    interval: float = 1.0,
    shuffle_coordinator: Any = None,
    artwork_cache: ArtworkCache | None = None,
) -> None:
    """Run the MPRIS bridge until SIGINT/SIGTERM or a D-Bus Quit call."""
    controller = MprisController(
        backend,
        identity=identity,
        desktop_entry=desktop_entry,
        shuffle_coordinator=shuffle_coordinator,
        artwork_cache=artwork_cache,
    )
    bridge = MprisBridge(controller, bus_name=bus_name, interval=interval)
    asyncio.run(bridge.run())
