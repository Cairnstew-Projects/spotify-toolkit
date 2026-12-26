"""Logging and rate-limit proxy installed around a spotipy client."""

from __future__ import annotations

import logging
import time
from typing import Any

import spotipy

from .logging_config import log_event
from .rate_limit import RateLimitGuard, retry_after_seconds

_API_LOG = logging.getLogger("spotify_playlist_manager.api")


def _endpoint_from_url(url: str) -> str:
    """Strip the base URL prefix and auth params, leaving just the path."""
    for prefix in ("https://api.spotify.com", "http://api.spotify.com"):
        if url.startswith(prefix):
            url = url[len(prefix):]
            break
    if "?" in url:
        url = url.split("?", 1)[0]
    return url


class _ApiProxy:
    """Thin proxy around ``spotipy.Spotify`` that logs every HTTP call.

    Intercepts ``_internal_call`` — the single dispatch point for all
    spotipy API methods — to record method, endpoint, response status,
    latency, and errors, and to apply the :class:`RateLimitGuard` (pacing
    before each call, backoff after a 429).  All other attribute access is
    forwarded to the underlying ``Spotify`` instance.
    """

    def __init__(
        self,
        client: spotipy.Spotify,
        rate_limit: RateLimitGuard | None = None,
    ) -> None:
        from .rate_limit import disable_429_retries

        object.__setattr__(self, "_client", client)
        object.__setattr__(
            self,
            "_guard",
            rate_limit if rate_limit is not None else RateLimitGuard(),
        )
        disable_429_retries(client)

        # spotipy's public methods call ``self._internal_call`` on the *real*
        # client, so forwarding attribute lookups alone would bypass the
        # guard.  Install this proxy's dispatch method on the client instance
        # (keeping the original callable to avoid recursion).
        raw_call = getattr(client, "_spm_raw_internal_call", None)
        if raw_call is None:
            candidate = getattr(client, "_internal_call", None)
            if callable(candidate):
                raw_call = candidate
                try:
                    object.__setattr__(client, "_spm_raw_internal_call", candidate)
                except (AttributeError, TypeError):
                    pass
        if callable(raw_call):
            try:
                setattr(client, "_internal_call", self._internal_call)
            except (AttributeError, TypeError):
                pass
        object.__setattr__(self, "_raw_call", raw_call)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_client"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(object.__getattribute__(self, "_client"), name, value)

    def __repr__(self) -> str:
        return f"<ApiProxy wrapping {object.__getattribute__(self, '_client')!r}>"

    def _internal_call(self, method: str, url: str, payload: Any, params: Any) -> Any:
        client = object.__getattribute__(self, "_client")
        guard = object.__getattribute__(self, "_guard")
        raw_call = object.__getattribute__(self, "_raw_call")
        endpoint = _endpoint_from_url(url)

        guard.acquire()
        start = time.monotonic()

        try:
            if raw_call is not None:
                result = raw_call(method, url, payload, params)
            else:
                result = client._internal_call(method, url, payload, params)
            guard.record_success()
            elapsed_ms = round((time.monotonic() - start) * 1000)
            log_event(
                _API_LOG,
                f"{method} {endpoint}",
                http_method=method,
                endpoint=endpoint,
                status="ok",
                latency_ms=elapsed_ms,
            )
            return result
        except spotipy.SpotifyException as exc:
            elapsed_ms = round((time.monotonic() - start) * 1000)
            if exc.http_status == 429:
                retry_after = retry_after_seconds(getattr(exc, "headers", None))
                reason = getattr(exc, "reason", None)
                guard.record_429(retry_after, reason=reason)
                quota = reason == "QUOTA_EXCEEDED"
                log_event(
                    _API_LOG,
                    f"{method} {endpoint}",
                    http_method=method,
                    endpoint=endpoint,
                    status="quota_exceeded" if quota else "rate_limited",
                    latency_ms=elapsed_ms,
                    http_status=exc.http_status,
                    retry_after=retry_after,
                    reason=reason,
                )
            else:
                log_event(
                    _API_LOG,
                    f"{method} {endpoint}",
                    http_method=method,
                    endpoint=endpoint,
                    status="error",
                    latency_ms=elapsed_ms,
                    http_status=exc.http_status,
                    reason=exc.reason,
                )
            raise
        except Exception as exc:
            elapsed_ms = round((time.monotonic() - start) * 1000)
            log_event(
                _API_LOG,
                f"{method} {endpoint}",
                level="ERROR",
                http_method=method,
                endpoint=endpoint,
                status="exception",
                latency_ms=elapsed_ms,
                error_type=type(exc).__name__,
                error=str(exc)[:500],
            )
            raise
