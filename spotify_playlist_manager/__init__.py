"""Spotify Toolkit.

A Python suite for Spotify: a friendly wrapper around the Web API for
playlists/ratings/library reads, a local-first Soloist/MPRIS playback bridge,
and the JSON desktop UI surface used by Caelestia.
"""

from __future__ import annotations

import logging

from .auth import (
    client_from_credentials,
    client_from_env,
)
from .client import PlaylistManager
from .errors import (
    AuthenticationError,
    ConfigurationError,
    PlaylistNotFoundError,
    SpotifyPlaylistError,
    TrackNotFoundError,
    TrackReferenceError,
)
from .live import (
    PlayingPlaylist,
    blocks_until_change,
    current_playlist,
    current_playlist_id,
    find_playlist_for_track,
    playing_playlist,
    watch_now_playing,
)
from .models import NowPlaying, PlaybackContext, Playlist, Track
from .rate_limit import RateLimitGuard, default_state_path, retry_after_seconds
from .ratings import (
    Rating,
    RatingEvent,
    RatingStore,
    RatingSyncResult,
    apply_ratings,
    format_rating,
)
from .soloist import (
    SoloistDevice,
    SoloistError,
    default_data_dir,
    default_cache_dir,
    find_soloist,
    now_playing_from_soloist,
    setup_api_key,
    soloist_status,
)
from .stream import ConnectDevice, find_librespot
from .theme import (
    DEFAULT_DARK,
    DEFAULT_LIGHT,
    Palette,
    load_palette,
    resolve_palette,
    theme_css,
)
from .ui import UIService
from .mpris import (
    AutoBackend,
    MprisBridge,
    MprisController,
    MprisError,
    SoloistBackend,
    WebApiBackend,
    choose_backend,
    choose_mpris_backend,
    run_mpris,
)

__version__ = "0.1.0"

# Library-safe default: attach a NullHandler so that importing the package
# never configures logging or emits output.  Call setup_logging() from the
# CLI entry-point (or your application) to attach real handlers.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "PlaylistManager",
    "Playlist",
    "Track",
    "NowPlaying",
    "PlaybackContext",
    "watch_now_playing",
    "blocks_until_change",
    "current_playlist",
    "current_playlist_id",
    "PlayingPlaylist",
    "playing_playlist",
    "ConnectDevice",
    "find_librespot",
    "Palette",
    "DEFAULT_DARK",
    "DEFAULT_LIGHT",
    "load_palette",
    "resolve_palette",
    "theme_css",
    "AutoBackend",
    "MprisBridge",
    "MprisController",
    "MprisError",
    "SoloistBackend",
    "WebApiBackend",
    "choose_backend",
    "choose_mpris_backend",
    "run_mpris",
    "UIService",
    "SoloistDevice",
    "SoloistError",
    "find_soloist",
    "default_data_dir",
    "default_cache_dir",
    "setup_api_key",
    "soloist_status",
    "now_playing_from_soloist",
    "find_playlist_for_track",
    "client_from_env",
    "client_from_credentials",
    "RateLimitGuard",
    "default_state_path",
    "retry_after_seconds",
    "Rating",
    "RatingEvent",
    "RatingStore",
    "RatingSyncResult",
    "apply_ratings",
    "format_rating",
    "AuthenticationError",
    "ConfigurationError",
    "PlaylistNotFoundError",
    "SpotifyPlaylistError",
    "TrackNotFoundError",
    "TrackReferenceError",
    "__version__",
]