"""Exception hierarchy for the Spotify Playlist Manager wrapper."""

from __future__ import annotations


class SpotifyPlaylistError(Exception):
    """Base class for all errors raised by this package."""


class AuthenticationError(SpotifyPlaylistError):
    """Raised when credentials are missing, invalid, or a token cannot be obtained."""


class ConfigurationError(SpotifyPlaylistError):
    """Raised when required environment/config values are missing."""


class PlaylistNotFoundError(SpotifyPlaylistError):
    """Raised when a playlist cannot be found on the Spotify account."""


class TrackNotFoundError(SpotifyPlaylistError):
    """Raised when a track reference cannot be resolved to a real track."""


class TrackReferenceError(SpotifyPlaylistError):
    """Raised when a track reference is in an unrecognized format."""


class RateLimitCooldownError(SpotifyPlaylistError):
    """Raised when the API cooldown exceeds the caller's maximum wait.

    Long ``Retry-After`` cooldowns (for example Spotify's multi-hour
    ``QUOTA_EXCEEDED`` window) must not block short-lived CLI/UI commands
    indefinitely; callers can catch this and fall back to cached data or
    surface the retry time to the user.
    """

    def __init__(
        self,
        wait_seconds: float,
        reason: str = "",
        *,
        max_wait: float | None = None,
    ) -> None:
        self.wait_seconds = max(0.0, float(wait_seconds))
        self.reason = str(reason or "")
        self.max_wait = max_wait
        if self.wait_seconds >= 60.0:
            minutes = self.wait_seconds / 60.0
            retry = f"{minutes:.0f}m" if minutes >= 10 else f"{minutes:.1f}m"
        else:
            retry = f"{self.wait_seconds:.1f}s"
        detail = (
            "Spotify API quota exhausted"
            if self.reason == "QUOTA_EXCEEDED"
            else "Spotify API rate limited"
        )
        super().__init__(f"{detail}; retry in {retry}")