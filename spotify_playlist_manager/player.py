"""Compatibility shim: live playback helpers moved to :mod:`.live`.

Kept so existing ``from spotify_playlist_manager.player import ...`` imports
keep working. New code should import from :mod:`spotify_playlist_manager.live`.
"""

from __future__ import annotations

from .live import (
    blocks_until_change,
    current_playlist,
    current_playlist_id,
    find_playlist_for_track,
    watch_now_playing,
)

__all__ = [
    "watch_now_playing",
    "blocks_until_change",
    "current_playlist",
    "current_playlist_id",
    "find_playlist_for_track",
]
