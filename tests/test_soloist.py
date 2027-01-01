"""Offline tests for the Spotify Soloist wrapper."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from spotify_playlist_manager import soloist as soloist_mod
from spotify_playlist_manager.soloist import (
    MAX_API_KEY_LENGTH,
    SoloistDevice,
    SoloistError,
    _redact_args,
    now_playing_from_soloist,
    setup_api_key,
)

STATE = {
    "type": "playback_state",
    "status": "playing",
    "item": {
        "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
        "entity_type": "track",
        "decorations": {
            "identity": {"name": "Instant Crush"},
            "creators": [
                {
                    "entity": {
                        "uri": "spotify:artist:4tZwfgrHOc3mvqYlEYSvVi",
                        "decorations": {"identity": {"name": "Daft Punk"}},
                    }
                }
            ],
            "parent": {
                "entity": {
                    "uri": "spotify:album:2mBaRN4tJgiI8yRQ7nun5n",
                    "decorations": {"identity": {"name": "Random Access Memories"}},
                }
            },
            "visual_identity": {
                "cover": [
                    {
                        "url": "https://i.scdn.co/image/ab67616d00004851small",
                        "size": "small",
                    },
                    {
                        "url": "https://i.scdn.co/image/ab67616d00001e02default",
                        "size": "default",
                    },
                    {
                        "url": "https://i.scdn.co/image/ab67616d0000b273large",
                        "size": "large",
                    },
                ]
            },
            "playback": {"duration_ms": 337000},
        },
    },
    "context": {
        "uri": "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M",
        "entity_type": "playlist",
        "decorations": {"identity": {"name": "Road Trip"}},
    },
    "position": {"position_ms": 42000, "timestamp_ms": 1, "speed": 1.0},
    "volume": 65,
    "is_active": True,
    "options": {"shuffle": False, "repeat": "context"},
}


def test_now_playing_from_soloist_maps_entities() -> None:
    now = now_playing_from_soloist(STATE, device_name="Kitchen")
    assert now is not None
    assert now.is_playing is True
    assert now.track.id == "4uLU6hMCjMI75M1A2tKUQC"
    assert now.track.name == "Instant Crush"
    assert now.track.artists == ["Daft Punk"]
    assert now.track.album == "Random Access Memories"
    assert now.track.duration_ms == 337000
    assert now.track.image_url == "https://i.scdn.co/image/ab67616d00001e02default"
    assert now.device_name == "Kitchen"
    assert now.device_type == "Soloist"
    assert now.progress_ms == 42000
    assert now.volume_percent == 65
    assert now.repeat == "context"
    assert now.context.type == "playlist"
    assert now.context_playlist_id == "37i9dQZF1DXcBWIGoYBM5M"


def test_now_playing_idle_or_none_returns_none() -> None:
    assert now_playing_from_soloist(None) is None
    assert now_playing_from_soloist({"status": "idle"}) is None


def test_command_contains_options_and_redaction_hides_key() -> None:
    device = SoloistDevice(
        name="Kitchen",
        api_key="spak_secret_key_value",
        data_dir="/tmp/soloist-data",
        cache_dir="/tmp/soloist-cache",
        ws="127.0.0.1:0",
        audio_device="alsa_output",
        binary="/tmp/soloist",
        extra_args=["--verbose"],
    )
    cmd = device.command()
    assert cmd[:5] == ["/tmp/soloist", "-n", "Kitchen", "-D", "/tmp/soloist-data"]
    assert "-k" in cmd and "spak_secret_key_value" in cmd
    assert "--verbose" in cmd
    safe = _redact_args(cmd)
    assert "spak_secret_key_value" not in safe
    assert "[REDACTED]" in safe


def test_setup_api_key_passes_key_via_stdin(tmp_path: Path) -> None:
    out = tmp_path / "captured.txt"
    binary = tmp_path / "fake-soloist"
    binary.write_text(
        f"#!{sys.executable}\n"
        "import sys, pathlib\n"
        f"pathlib.Path({str(out)!r}).write_text(' '.join(sys.argv[1:]) + '\\n' + sys.stdin.read())\n",
        encoding="utf-8",
    )
    binary.chmod(0o755)

    setup_api_key("spak_abc", data_dir=tmp_path / "data", binary=str(binary))
    captured = out.read_text()
    assert "setup-api-key" in captured
    assert "--data-dir" in captured
    assert "spak_abc" in captured


def test_setup_api_key_rejects_oversized_key(tmp_path: Path) -> None:
    with pytest.raises(SoloistError, match="too long"):
        setup_api_key(
            "x" * (MAX_API_KEY_LENGTH + 1),
            data_dir=tmp_path / "data",
            binary="/fake/soloist",
        )
    assert not (tmp_path / "data").exists()


def test_setup_api_key_times_out(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kwargs.get("timeout", 0))

    monkeypatch.setattr(soloist_mod.subprocess, "run", fake_run)
    with pytest.raises(SoloistError, match="timed out"):
        setup_api_key("spak_abc", data_dir=tmp_path / "data", binary="/fake/soloist")


def test_setup_api_key_redacts_key_in_failure_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    key = "spak_secret_key_value"
    events: list[dict] = []

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args[0], 1, stdout="", stderr=f"invalid key {key}"
        )

    def capture(logger, event, **fields):
        events.append({"event": event, **fields})

    monkeypatch.setattr(soloist_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(soloist_mod, "log_event", capture)
    with pytest.raises(SoloistError) as excinfo:
        setup_api_key(key, data_dir=tmp_path / "data", binary="/fake/soloist")

    assert key not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)
    assert all(key not in str(event) for event in events)


def test_daemon_start_discover_ctl_and_stop(tmp_path: Path) -> None:
    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps(STATE), encoding="utf-8")
    binary = tmp_path / "fake-soloist"
    binary.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "args = sys.argv[1:]\n"
        f"state = {str(state_file)!r}\n"
        "if args and args[0] == 'ctl':\n"
        "    data = pathlib.Path(args[args.index('-D') + 1])\n"
        "    cmd = args[3:]\n"
        "    if cmd[:1] == ['status']:\n"
        "        print('soloist: running\\n  logged in: yes'); raise SystemExit(0)\n"
        "    if cmd[:1] == ['now']:\n"
        "        print(pathlib.Path(state).read_text()); raise SystemExit(0)\n"
        "    print('ok'); raise SystemExit(0)\n"
        "data = pathlib.Path(args[args.index('-D') + 1])\n"
        "data.mkdir(parents=True, exist_ok=True)\n"
        "(data / 'soloist.pid').write_text(str(os.getpid()))\n"
        "(data / 'ws.addr').write_text('127.0.0.1')\n"
        "(data / 'ws.port').write_text('9999')\n"
        "while True: time.sleep(1)\n",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    data_dir = tmp_path / "data"
    device = SoloistDevice(
        name="Test",
        data_dir=str(data_dir),
        cache_dir=str(tmp_path / "cache"),
        log_path=str(tmp_path / "soloist.log"),
        binary=str(binary),
    )
    with device:
        assert device.ws_endpoint == "ws://127.0.0.1:9999"
        assert device.is_logged_in() is True
        state = device.playback_state()
        assert state["status"] == "playing"
        now = device.now_playing()
        assert now is not None and now.track.name == "Instant Crush"
        device.pause()
    assert not device.running


def test_expired_build_raises_clear_error(tmp_path: Path) -> None:
    binary = tmp_path / "expired"
    binary.write_text(f"#!{sys.executable}\nraise SystemExit(10)\n", encoding="utf-8")
    binary.chmod(0o755)
    device = SoloistDevice(
        data_dir=str(tmp_path / "data"),
        log_path=str(tmp_path / "log"),
        binary=str(binary),
    )
    device.start()
    with pytest.raises(SoloistError, match="expired"):
        device.wait_until_ready(timeout=5)
    device.stop()
