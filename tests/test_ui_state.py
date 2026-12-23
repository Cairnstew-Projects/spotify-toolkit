"""Unit tests for persistent desktop-UI state."""

from __future__ import annotations

import json

from spotify_playlist_manager.ui_state import (
    ENV_UI_STATE_PATH,
    UIStateStore,
    default_ui_state_path,
)


def test_ui_state_store_round_trip(tmp_path):
    path = tmp_path / "state" / "ui-state.json"
    store = UIStateStore(path)
    assert store.last_playlist_id == ""

    store.set_last_playlist_id("p1")
    assert store.last_playlist_id == "p1"
    assert json.loads(path.read_text()) == {"last_playlist_id": "p1"}

    reopened = UIStateStore(path)
    assert reopened.last_playlist_id == "p1"


def test_ui_state_store_ignores_corrupt_and_empty_ids(tmp_path):
    path = tmp_path / "ui-state.json"
    path.write_text("not-json", encoding="utf-8")
    store = UIStateStore(path)
    assert store.last_playlist_id == ""

    store.set_last_playlist_id("")
    store.set_last_playlist_id("   ")
    assert store.last_playlist_id == ""
    assert not path.exists() or path.read_text(encoding="utf-8") == "not-json"


def test_ui_state_path_env_override(monkeypatch, tmp_path):
    custom = tmp_path / "custom-state.json"
    monkeypatch.setenv(ENV_UI_STATE_PATH, str(custom))
    assert default_ui_state_path() == custom


def test_ui_state_path_xdg_state_home(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV_UI_STATE_PATH, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    assert (
        default_ui_state_path()
        == tmp_path / "xdg-state" / "spotify-playlist-manager" / "ui-state.json"
    )
