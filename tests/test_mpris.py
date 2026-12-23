"""Offline tests for the MPRIS bridge helpers and controller."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from spotify_playlist_manager.mpris import (
    AUTO_REPROBE_INTERVAL,
    NO_TRACK_ID,
    WEB_API_IDLE_POLL_INTERVAL,
    WEB_API_POLL_INTERVAL_FLOOR,
    AutoBackend,
    MprisBridge,
    MprisController,
    MprisError,
    MprisState,
    SoloistBackend,
    WebApiBackend,
    build_metadata,
    choose_backend,
    choose_mpris_backend,
    loop_status_from_repeat,
    repeat_from_loop_status,
    state_from_now_playing,
    track_object_path,
)
from spotify_playlist_manager.models import NowPlaying, PlaybackContext, Track


def _now(*, playing: bool = True, track_id: str = "4uLU6hMCjMI75M1A2tKUQC") -> NowPlaying:
    return NowPlaying(
        track=Track(
            id=track_id,
            name="Instant Crush",
            artists=["Daft Punk"],
            album="Random Access Memories",
            uri=f"spotify:track:{track_id}",
            duration_ms=337000,
        ),
        is_playing=playing,
        progress_ms=42000,
        device_name="Kitchen",
        volume_percent=65,
        shuffle=True,
        repeat="context",
        context=PlaybackContext(type="playlist", uri="spotify:playlist:pl1"),
    )


class FakeBackend:
    def __init__(self, now: NowPlaying | None = None) -> None:
        self.value = now
        self.calls: list[tuple[str, tuple]] = []

    def now_playing(self):
        return self.value

    def play(self, uri=None):
        self.calls.append(("play", (uri,)))

    def pause(self):
        self.calls.append(("pause", ()))

    def next(self):
        self.calls.append(("next", ()))

    def previous(self):
        self.calls.append(("previous", ()))

    def seek(self, position_ms):
        self.calls.append(("seek", (position_ms,)))
        if self.value is not None:
            self.value.progress_ms = position_ms

    def set_volume(self, percent):
        self.calls.append(("set_volume", (percent,)))

    def set_shuffle(self, enabled):
        self.calls.append(("set_shuffle", (enabled,)))

    def set_repeat(self, mode):
        self.calls.append(("set_repeat", (mode,)))


def test_track_object_path_is_valid_for_digit_and_odd_ids() -> None:
    assert track_object_path("4uLU6hMCjMI75M1A2tKUQC") == "/com/spotify/track/t4uLU6hMCjMI75M1A2tKUQC"
    assert track_object_path("a-b/c") == "/com/spotify/track/ta_b_c"
    assert track_object_path("") == NO_TRACK_ID
    assert track_object_path("   ") == NO_TRACK_ID


def test_loop_status_mapping_round_trips() -> None:
    assert loop_status_from_repeat("off") == "None"
    assert loop_status_from_repeat("context") == "Playlist"
    assert loop_status_from_repeat("track") == "Track"
    assert repeat_from_loop_status("None") == "off"
    assert repeat_from_loop_status("Playlist") == "context"
    assert repeat_from_loop_status("Track") == "track"
    assert repeat_from_loop_status("bogus") == "off"


def test_build_metadata_and_state_from_now_playing() -> None:
    now = _now()
    meta = build_metadata(now)
    assert meta["mpris:trackid"] == ("o", "/com/spotify/track/t4uLU6hMCjMI75M1A2tKUQC")
    assert meta["mpris:length"] == ("x", 337000000)
    assert meta["xesam:title"] == ("s", "Instant Crush")
    assert meta["xesam:artist"] == ("as", ["Daft Punk"])
    assert meta["xesam:album"] == ("s", "Random Access Memories")
    assert meta["xesam:url"] == ("s", "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC")

    state = state_from_now_playing(now)
    assert state.playback_status == "Playing"
    assert state.loop_status == "Playlist"
    assert state.shuffle is True
    assert state.volume == 0.65
    assert state.position_ms == 42000
    assert state.duration_ms == 337000
    assert state.track_id == "/com/spotify/track/t4uLU6hMCjMI75M1A2tKUQC"

    paused = state_from_now_playing(_now(playing=False))
    assert paused.playback_status == "Paused"

    stopped = state_from_now_playing(None)
    assert stopped == MprisState()
    assert stopped.playback_status == "Stopped"
    assert stopped.metadata == {}


def test_controller_refresh_reports_changes_and_controls() -> None:
    backend = FakeBackend(_now())
    controller = MprisController(backend)
    changed = controller.refresh()
    assert changed["PlaybackStatus"] == "Playing"
    assert changed["LoopStatus"] == "Playlist"
    assert changed["Shuffle"] is True
    assert changed["Volume"] == 0.65
    assert "Metadata" in changed

    # No change on a second refresh with the same snapshot.
    assert controller.refresh() == {}

    controller.next()
    controller.previous()
    controller.pause()
    controller.play("spotify:track:abc")
    controller.set_volume(1.5)
    controller.set_shuffle(False)
    controller.set_loop_status("Track")
    controller.open_uri("spotify:track:xyz")
    assert ("next", ()) in backend.calls
    assert ("previous", ()) in backend.calls
    assert ("pause", ()) in backend.calls
    assert ("play", ("spotify:track:abc",)) in backend.calls
    assert ("set_volume", (100,)) in backend.calls
    assert ("set_shuffle", (False,)) in backend.calls
    assert ("set_repeat", ("track",)) in backend.calls
    assert ("play", ("spotify:track:xyz",)) in backend.calls


def test_controller_play_pause_and_stop() -> None:
    backend = FakeBackend(_now(playing=True))
    controller = MprisController(backend)
    controller.refresh()
    controller.play_pause()
    assert backend.calls[-1] == ("pause", ())

    backend.value = _now(playing=False)
    controller.refresh()
    controller.play_pause()
    assert backend.calls[-1] == ("play", (None,))

    controller.stop()
    assert backend.calls[-1] == ("pause", ())


def test_controller_seek_and_set_position() -> None:
    backend = FakeBackend(_now())
    controller = MprisController(backend)
    controller.refresh()
    position = controller.seek(5000000)  # +5s in us
    assert backend.calls[-1] == ("seek", (47000,))
    assert position >= 47000000

    controller.set_position(NO_TRACK_ID, 10000000)
    assert backend.calls[-1] == ("seek", (10000,))

    # Wrong track id is ignored.
    calls_before = len(backend.calls)
    controller.set_position("/com/spotify/track/tother", 20000000)
    assert len(backend.calls) == calls_before


def test_controller_position_extrapolates_while_playing() -> None:
    backend = FakeBackend(_now())
    controller = MprisController(backend)
    controller.refresh()
    first = controller.current_position_us()
    controller._captured_at -= 2.0  # simulate two seconds elapsed
    second = controller.current_position_us()
    assert second >= first + 1900000

    backend.value = _now(playing=False)
    controller.refresh()
    paused_first = controller.current_position_us()
    controller._captured_at -= 2.0
    assert controller.current_position_us() == paused_first


def test_choose_backend_auto_soloist_vs_web(monkeypatch: pytest.MonkeyPatch) -> None:
    from spotify_playlist_manager import mpris as mpris_mod

    device = MagicMock()
    device.data_path = "/tmp/soloist"
    monkeypatch.setattr(mpris_mod, "soloist_reachable", lambda _d: True)
    backend = choose_backend("auto", soloist_device=device, manager_factory=lambda: "manager")
    assert isinstance(backend, SoloistBackend)

    monkeypatch.setattr(mpris_mod, "soloist_reachable", lambda _d: False)
    backend = choose_backend("auto", soloist_device=device, manager_factory=lambda: "manager")
    assert isinstance(backend, WebApiBackend)
    assert backend.manager == "manager"

    with pytest.raises(mpris_mod.MprisError):
        choose_backend("bogus")


def test_auto_backend_upgrades_web_fallback_to_soloist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from spotify_playlist_manager import mpris as mpris_mod

    device = MagicMock()
    device.data_path = "/tmp/soloist"
    device.name = "Spm-Soloist"
    device.now_playing.return_value = _now()
    manager = MagicMock()
    manager.now_playing.return_value = None

    reachable = {"value": False}
    probes: list[object] = []

    def fake_reachable(probe_device: object) -> bool:
        probes.append(probe_device)
        return bool(reachable["value"])

    monkeypatch.setattr(mpris_mod, "soloist_reachable", fake_reachable)
    now = [100.0]
    backend = AutoBackend(
        device,
        manager_factory=lambda: manager,
        reprobe_interval=5.0,
        clock=lambda: now[0],
    )
    assert isinstance(backend.active_backend, WebApiBackend)
    assert backend.backend_name == "WebApiBackend"
    assert backend.poll_interval_floor == WEB_API_POLL_INTERVAL_FLOOR
    assert backend.idle_poll_interval == AUTO_REPROBE_INTERVAL
    assert len(probes) == 1  # initial auto selection probe

    bridge = MprisBridge(MprisController(backend), interval=1.0)
    assert bridge.poll_interval("Playing") == WEB_API_POLL_INTERVAL_FLOOR
    assert bridge.poll_interval("Stopped") == AUTO_REPROBE_INTERVAL

    # Inside the reprobe interval: no extra Soloist probe.
    assert backend.now_playing() is None
    assert manager.now_playing.call_count == 1
    assert len(probes) == 1

    # Once Soloist answers, the same controller backend switches over.
    reachable["value"] = True
    now[0] = 106.0
    result = backend.now_playing()
    assert result is not None
    assert result.track.id == "4uLU6hMCjMI75M1A2tKUQC"
    assert isinstance(backend.active_backend, SoloistBackend)
    assert backend.backend_name == "SoloistBackend"
    assert backend.poll_interval_floor == 0.0
    assert backend.idle_poll_interval == 0.0
    assert len(probes) == 2
    assert manager.now_playing.call_count == 1
    device.now_playing.assert_called_once_with()


def test_auto_backend_throttles_stopped_web_api_while_probing_soloist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from spotify_playlist_manager import mpris as mpris_mod

    device = MagicMock()
    device.data_path = "/tmp/soloist"
    manager = MagicMock()
    manager.now_playing.return_value = None
    probes: list[object] = []
    monkeypatch.setattr(
        mpris_mod,
        "soloist_reachable",
        lambda probe_device: probes.append(probe_device) or False,
    )
    now = [100.0]
    backend = AutoBackend(
        device,
        manager_factory=lambda: manager,
        reprobe_interval=AUTO_REPROBE_INTERVAL,
        clock=lambda: now[0],
    )
    assert len(probes) == 1

    assert backend.now_playing() is None
    assert manager.now_playing.call_count == 1

    # Woken to re-probe Soloist within the Web API idle window, but the
    # stopped Web API result is cached: no extra /me/player calls.
    now[0] = 104.0
    assert backend.now_playing() is None
    assert manager.now_playing.call_count == 1
    now[0] = 105.0
    assert backend.now_playing() is None
    assert len(probes) == 2
    assert manager.now_playing.call_count == 1

    # Once the idle window expires, the Web API is checked again.
    now[0] = 100.0 + WEB_API_IDLE_POLL_INTERVAL
    assert backend.now_playing() is None
    assert manager.now_playing.call_count == 2


def test_auto_backend_control_probes_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from spotify_playlist_manager import mpris as mpris_mod

    device = MagicMock()
    device.data_path = "/tmp/soloist"
    manager = MagicMock()
    reachable = {"value": False}
    monkeypatch.setattr(
        mpris_mod, "soloist_reachable", lambda _dev: bool(reachable["value"])
    )
    backend = AutoBackend(
        device,
        manager_factory=lambda: manager,
        reprobe_interval=999.0,
        clock=lambda: 100.0,
    )
    assert isinstance(backend.active_backend, WebApiBackend)

    reachable["value"] = True
    backend.pause()
    assert isinstance(backend.active_backend, SoloistBackend)
    device.pause.assert_called_once_with()
    manager.client.pause_playback.assert_not_called()


def test_choose_mpris_backend_auto_wraps_and_explicit_is_fixed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from spotify_playlist_manager import mpris as mpris_mod

    device = MagicMock()
    device.data_path = "/tmp/soloist"
    monkeypatch.setattr(mpris_mod, "soloist_reachable", lambda _dev: False)
    manager = MagicMock()

    auto = choose_mpris_backend(
        "auto", soloist_device=device, manager_factory=lambda: manager
    )
    assert isinstance(auto, AutoBackend)
    assert isinstance(auto.active_backend, WebApiBackend)

    web = choose_mpris_backend(
        "web", soloist_device=device, manager_factory=lambda: manager
    )
    assert isinstance(web, WebApiBackend)

    soloist = choose_mpris_backend("soloist", soloist_device=device)
    assert isinstance(soloist, SoloistBackend)

    with pytest.raises(MprisError):
        choose_mpris_backend("bogus", soloist_device=device)


def test_bridge_poll_interval_clamps_web_api_and_honors_soloist():
    web_bridge = MprisBridge(MprisController(WebApiBackend(MagicMock())), interval=1.0)
    assert web_bridge.poll_interval("Playing") == WEB_API_POLL_INTERVAL_FLOOR
    assert web_bridge.poll_interval("Paused") == WEB_API_POLL_INTERVAL_FLOOR
    assert web_bridge.poll_interval("Stopped") == WEB_API_IDLE_POLL_INTERVAL
    assert web_bridge.poll_interval("Stopped") > WEB_API_POLL_INTERVAL_FLOOR

    soloist_bridge = MprisBridge(
        MprisController(SoloistBackend(MagicMock())), interval=1.0
    )
    assert soloist_bridge.poll_interval("Playing") == 1.0
    assert soloist_bridge.poll_interval("Stopped") == 1.0


def test_soloist_and_web_backends_delegate() -> None:
    fake_device = MagicMock()
    backend = SoloistBackend(fake_device)
    backend.play("spotify:track:x")
    backend.pause()
    backend.next()
    backend.previous()
    backend.seek(1000)
    backend.set_volume(50)
    backend.set_shuffle(True)
    backend.set_repeat("context")
    fake_device.play.assert_called_once_with("spotify:track:x")
    fake_device.pause.assert_called_once_with()
    fake_device.next_track.assert_called_once_with()
    fake_device.previous_track.assert_called_once_with()
    fake_device.seek.assert_called_once_with(1000)
    fake_device.set_volume.assert_called_once_with(50)
    fake_device.set_shuffle.assert_called_once_with(True)
    fake_device.set_repeat.assert_called_once_with("context")

    manager = MagicMock()
    web = WebApiBackend(manager)
    web.play("spotify:track:x")
    web.play("spotify:playlist:y")
    web.play(None)
    web.pause()
    web.next()
    web.previous()
    web.seek(500)
    web.set_volume(120)
    web.set_shuffle(False)
    web.set_repeat("off")
    client = manager.client
    client.start_playback.assert_any_call(uris=["spotify:track:x"])
    client.start_playback.assert_any_call(context_uri="spotify:playlist:y")
    client.start_playback.assert_any_call()
    client.pause_playback.assert_called_once_with()
    client.next_track.assert_called_once_with()
    client.previous_track.assert_called_once_with()
    client.seek_track.assert_called_once_with(500)
    client.volume.assert_called_once_with(100)
    client.shuffle.assert_called_once_with(False)
    client.repeat.assert_called_once_with("off")


def test_controller_localises_mpris_artwork_and_drops_remote_on_failure() -> None:
    class FakeArtworkCache:
        def __init__(self, mapping):
            self.mapping = mapping

        def local_url(self, url):
            return self.mapping.get(url, "")

    now = _now()
    now.track.image_url = "https://i.scdn.co/image/abc"
    backend = FakeBackend(now)
    controller = MprisController(
        backend,
        artwork_cache=FakeArtworkCache({"https://i.scdn.co/image/abc": "file:///tmp/art.jpg"}),
    )
    controller.refresh()
    assert controller.state.metadata["mpris:artUrl"] == ("s", "file:///tmp/art.jpg")

    backend.value = _now()
    backend.value.track.image_url = "https://i.scdn.co/image/missing"
    controller = MprisController(
        backend,
        artwork_cache=FakeArtworkCache({}),
    )
    controller.refresh()
    assert "mpris:artUrl" not in controller.state.metadata


def test_controller_refresh_ticks_shuffle_coordinator_for_soloist_only() -> None:
    from unittest.mock import MagicMock

    coordinator = MagicMock()
    # A plain FakeBackend is not the Soloist backend.
    MprisController(FakeBackend(_now()), shuffle_coordinator=coordinator).refresh()
    coordinator.tick.assert_not_called()

    device = MagicMock()
    device.now_playing.return_value = _now()
    controller = MprisController(
        SoloistBackend(device), shuffle_coordinator=coordinator
    )
    controller.refresh()
    coordinator.tick.assert_called_once()
    assert coordinator.tick.call_args.args[0].track.id == "4uLU6hMCjMI75M1A2tKUQC"


def test_dbus_interface_classes_are_available() -> None:
    pytest.importorskip("dbus_next")
    from spotify_playlist_manager.mpris import _interface_classes

    mpris_cls, player_cls = _interface_classes()
    controller = MprisController(FakeBackend(_now()))
    controller.refresh()
    mpris_iface = mpris_cls(controller)
    player_iface = player_cls(controller)
    assert mpris_iface.identity == "Spotify"
    assert player_iface.playback_status == "Playing"
    assert player_iface.metadata["xesam:title"].value == "Instant Crush"
    assert player_iface.position >= 42000000
