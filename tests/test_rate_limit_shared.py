"""Offline tests for the cross-process (file-backed) rate-limit guard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import spotipy

from spotify_playlist_manager import PlaylistManager
from spotify_playlist_manager import auth as auth_mod
from spotify_playlist_manager.errors import ConfigurationError
from spotify_playlist_manager.rate_limit import RateLimitGuard, default_state_path


def _guard(path: Path, **kwargs) -> RateLimitGuard:
    defaults = dict(
        requests_per_window=2,
        window_seconds=5.0,
        base_backoff=0.1,
        max_backoff=10.0,
        state_path=path,
    )
    defaults.update(kwargs)
    return RateLimitGuard(**defaults)


def test_429_cooldown_is_shared_between_guards(tmp_path: Path) -> None:
    path = tmp_path / "rate-limit.json"
    first, second = _guard(path), _guard(path)

    first.record_429(retry_after=0.3)

    assert second.retry_after == pytest.approx(0.3)
    assert second.cooldown_remaining > 0
    start = time.monotonic()
    second.acquire()
    assert time.monotonic() - start >= 0.2


def test_sliding_window_is_shared_between_guards(tmp_path: Path) -> None:
    path = tmp_path / "rate-limit.json"
    first = _guard(path, requests_per_window=2, window_seconds=0.6)
    second = _guard(path, requests_per_window=2, window_seconds=0.6)

    start = time.monotonic()
    first.acquire()
    second.acquire()
    first.acquire()  # must wait for the shared window to roll over

    assert time.monotonic() - start >= 0.4


def test_exponential_backoff_counter_is_shared(tmp_path: Path) -> None:
    path = tmp_path / "rate-limit.json"
    first, second = _guard(path), _guard(path)

    first.record_429()  # 0.1
    second.record_429()  # 0.2
    assert second.retry_after == pytest.approx(0.2)

    first.record_success()
    second.record_429()  # reset -> 0.1
    assert second.retry_after == pytest.approx(0.1)


def test_state_file_is_created_with_private_permissions(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "rate-limit.json"
    guard = _guard(path)
    guard.acquire()

    assert path.exists()
    assert path.stat().st_mode & 0o777 == 0o600
    data = json.loads(path.read_text())
    assert data["version"] == 1
    assert len(data["timestamps"]) == 1


def test_corrupt_state_file_is_treated_as_empty(tmp_path: Path) -> None:
    path = tmp_path / "rate-limit.json"
    path.write_text("{not valid json", encoding="utf-8")

    guard = _guard(path)
    assert guard.cooldown_remaining == 0
    guard.acquire()
    assert len(json.loads(path.read_text())["timestamps"]) == 1


def test_default_state_path_honours_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("SPOTIFY_RATE_LIMIT_PATH", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert default_state_path() == tmp_path / "spotify-playlist-manager" / "rate-limit.json"

    override = tmp_path / "custom.json"
    monkeypatch.setenv("SPOTIFY_RATE_LIMIT_PATH", str(override))
    assert default_state_path() == override


def test_from_env_builds_shared_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "shared.json"
    monkeypatch.setenv("SPOTIFY_RATE_LIMIT_PATH", str(path))
    guard = RateLimitGuard.from_env()
    assert guard.shared is True
    assert guard.state_path == path


def test_child_process_sees_parent_cooldown(tmp_path: Path) -> None:
    path = tmp_path / "rate-limit.json"
    _guard(path).record_429(retry_after=1.0)

    repo_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root)
    code = (
        "from pathlib import Path\n"
        "from spotify_playlist_manager.rate_limit import RateLimitGuard\n"
        f"g = RateLimitGuard(state_path=Path({str(path)!r}))\n"
        "print(g.cooldown_remaining)\n"
    )
    out = subprocess.check_output([sys.executable, "-c", code], env=env, text=True)
    assert float(out.strip()) > 0.2


def test_auth_clients_do_not_retry_429(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    class _FakeSpotify:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(auth_mod.spotipy, "Spotify", _FakeSpotify)
    monkeypatch.setenv("SPOTIFY_ACCESS_TOKEN", "token")
    auth_mod.client_from_env(flow="token")

    statuses = captured["status_forcelist"]
    assert 429 not in statuses
    assert 500 in statuses


def test_auth_rejects_unknown_flow() -> None:
    with pytest.raises(ConfigurationError):
        auth_mod.client_from_env(flow="bogus")
    with pytest.raises(ConfigurationError):
        auth_mod.client_from_credentials("id", "secret", flow="token")


def test_from_env_manager_uses_shared_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "shared.json"
    monkeypatch.setenv("SPOTIFY_RATE_LIMIT_PATH", str(path))
    monkeypatch.setattr(auth_mod, "client_from_env", lambda **kwargs: object())

    mgr = PlaylistManager.from_env()

    assert mgr.client._guard.shared is True  # noqa: SLF001 (test-internal)
    assert mgr.client._guard.state_path == path  # noqa: SLF001 (test-internal)


def test_direct_manager_constructor_stays_in_memory() -> None:
    class _Fake:
        pass

    mgr = PlaylistManager(_Fake())  # type: ignore[arg-type]
    assert mgr.client._guard.shared is False  # noqa: SLF001 (test-internal)
