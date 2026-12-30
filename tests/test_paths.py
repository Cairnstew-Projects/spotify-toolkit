"""Tests for shared XDG path resolution helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from spotify_playlist_manager.paths import configured_path, xdg_dir


def test_xdg_dir_uses_trimmed_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TEST_XDG_DIR", f"  {tmp_path / 'state'}  ")
    assert xdg_dir("TEST_XDG_DIR", (".local", "state")) == tmp_path / "state"


def test_xdg_dir_falls_back_to_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("TEST_XDG_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert xdg_dir("TEST_XDG_DIR", (".local", "state")) == (
        tmp_path / ".local" / "state"
    )


def test_configured_path_prefers_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    override = tmp_path / "custom" / "file.json"
    monkeypatch.setenv("TEST_OVERRIDE", f" {override} ")
    monkeypatch.setenv("TEST_XDG_DIR", str(tmp_path / "xdg"))
    assert configured_path(
        "TEST_OVERRIDE", "TEST_XDG_DIR", Path("app") / "file.json", (".cache",)
    ) == override


def test_configured_path_uses_xdg_relative_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("TEST_OVERRIDE", raising=False)
    monkeypatch.setenv("TEST_XDG_DIR", str(tmp_path / "xdg"))
    assert configured_path(
        "TEST_OVERRIDE", "TEST_XDG_DIR", Path("app") / "file.json", (".cache",)
    ) == tmp_path / "xdg" / "app" / "file.json"
