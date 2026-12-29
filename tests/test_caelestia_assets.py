"""Offline checks for bundled Caelestia QML assets."""

from __future__ import annotations

import re
from pathlib import Path

QML_DIR = Path(__file__).resolve().parents[1] / "caelestia"


def _qml(name: str) -> str:
    return (QML_DIR / name).read_text(encoding="utf-8")


def test_spotify_tab_refresh_forces_playlist_and_search_refresh() -> None:
    text = _qml("Spotify.qml")
    match = re.search(
        r"function refreshCurrentView\(\) \{(?P<body>.*?)\n    \}",
        text,
        re.DOTALL,
    )
    assert match is not None
    body = match.group("body")
    assert "backend.loadPlaylist(backend.selectedPlaylistId, true)" in body
    assert "backend.search(root.searchQuery, true)" in body
