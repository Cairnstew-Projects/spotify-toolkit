"""Cache Spotify artwork as local files for Qt-backed desktop shells.

Caelestia/Quickshell loads QML ``Image`` sources through Qt's network stack,
which can crash in Qt 6.12.0 while parsing HTTP/2 headers from Spotify's image
CDN.  Artwork URLs are content-addressed and immutable, so downloading each
one once into the XDG cache and exposing a ``file://`` URI keeps the shell off
remote network requests entirely.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .logging_config import log_event

_ART_LOG = logging.getLogger("spotify_playlist_manager.artwork")

ENV_ARTWORK_CACHE_DIR = "SPM_ARTWORK_CACHE_DIR"
DEFAULT_CACHE_RELATIVE = Path("spotify-playlist-manager") / "artwork"

_ALLOWED_HOST_SUFFIXES = (".scdn.co", ".spotifycdn.com")
_IMAGE_EXTENSIONS = (".jpg", ".png", ".webp", ".gif", ".avif", ".img")
_MAX_IMAGE_BYTES = 4 * 1024 * 1024
_DOWNLOAD_TIMEOUT = 3.0
_FAILURE_TTL_SECONDS = 60.0
_MAX_WORKERS = 8
_USER_AGENT = "spotify-playlist-manager/0.1 (+artwork-cache)"


def default_artwork_cache_dir() -> Path:
    """Return the artwork cache directory, honoring env and XDG_CACHE_HOME."""
    override = os.environ.get(ENV_ARTWORK_CACHE_DIR)
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".cache"
    return root / DEFAULT_CACHE_RELATIVE


def _host_allowed(host: str) -> bool:
    clean = (host or "").strip().lower().rstrip(".")
    if not clean:
        return False
    return any(
        clean == suffix[1:] or clean.endswith(suffix)
        for suffix in _ALLOWED_HOST_SUFFIXES
    )


def _allowed_remote_url(url: str) -> bool:
    """Only allow https Spotify artwork hosts on the default TLS port."""
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if port not in (None, 443):
        return False
    return _host_allowed(parsed.hostname or "")


def _sniff_extension(data: bytes) -> str:
    """Identify common image formats from magic bytes (no Pillow needed)."""
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if (
        len(data) >= 12
        and data[4:8] == b"ftyp"
        and data[8:12] in (b"avif", b"avis")
    ):
        return ".avif"
    return ""


class _SafeRedirectHandler(HTTPRedirectHandler):
    """Reject redirects that leave the Spotify artwork host allow-list."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_remote_url(newurl):
            raise URLError(f"redirect to disallowed artwork host: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ArtworkCache:
    """Download and cache Spotify artwork URLs as local image files."""

    def __init__(
        self,
        cache_dir: str | os.PathLike[str] | None = None,
        *,
        timeout: float = _DOWNLOAD_TIMEOUT,
        max_bytes: int = _MAX_IMAGE_BYTES,
        failure_ttl: float = _FAILURE_TTL_SECONDS,
        max_workers: int = _MAX_WORKERS,
    ) -> None:
        self._dir = (
            Path(cache_dir).expanduser()
            if cache_dir is not None
            else default_artwork_cache_dir()
        )
        self._timeout = max(0.1, float(timeout))
        self._max_bytes = max(1024, int(max_bytes))
        self._failure_ttl = max(0.0, float(failure_ttl))
        self._max_workers = max(1, int(max_workers))
        self._hits: dict[str, str] = {}
        self._failures: dict[str, float] = {}
        self._lock = threading.RLock()
        self._opener = build_opener(_SafeRedirectHandler())

    @property
    def cache_dir(self) -> Path:
        return self._dir

    def local_url(self, url: str) -> str:
        """Return a local ``file://`` URI for *url*, or ``""`` if unavailable."""
        source = (url or "").strip() if isinstance(url, str) else ""
        if not source:
            return ""
        if source.startswith("file://") or source.startswith("/"):
            return source
        if not _allowed_remote_url(source):
            log_event(
                _ART_LOG,
                "artwork.url_skipped",
                level="DEBUG",
                host=urlparse(source).hostname or "",
                reason="not Spotify artwork host",
            )
            return ""

        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        with self._lock:
            hit = self._hits.get(source)
            if hit and Path(hit).is_file():
                return Path(hit).as_uri()
            failed_until = self._failures.get(source, 0.0)
            if failed_until > time.time():
                return ""
            cached = self._cached_path(digest)
            if cached is not None:
                self._hits[source] = str(cached)
                return cached.as_uri()

        downloaded = self._download(source)
        if downloaded is None:
            with self._lock:
                self._failures[source] = time.time() + self._failure_ttl
            return ""
        data, extension = downloaded
        try:
            path = self._store(digest, data, extension)
        except OSError as exc:
            log_event(
                _ART_LOG,
                "artwork.cache_write_failed",
                level="WARNING",
                host=urlparse(source).hostname or "",
                error_type=type(exc).__name__,
                error=str(exc)[:300],
            )
            return ""
        uri = path.as_uri()
        with self._lock:
            self._hits[source] = str(path)
            self._failures.pop(source, None)
        log_event(
            _ART_LOG,
            "artwork.cached",
            level="DEBUG",
            host=urlparse(source).hostname or "",
            bytes=len(data),
        )
        return uri

    def local_urls(self, urls: Iterable[str]) -> dict[str, str]:
        """Resolve several URLs, deduplicating and downloading concurrently."""
        unique: list[str] = []
        seen: set[str] = set()
        for value in urls:
            if not isinstance(value, str):
                continue
            clean = value.strip()
            if not clean or clean in seen:
                continue
            seen.add(clean)
            unique.append(clean)
        if not unique:
            return {}
        if len(unique) == 1:
            return {unique[0]: self.local_url(unique[0])}
        workers = min(self._max_workers, len(unique))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            resolved = list(pool.map(self.local_url, unique))
        return dict(zip(unique, resolved))

    def _cached_path(self, digest: str) -> Path | None:
        for extension in _IMAGE_EXTENSIONS:
            candidate = self._dir / f"{digest}{extension}"
            try:
                if candidate.is_file() and candidate.stat().st_size > 0:
                    return candidate
            except OSError as exc:
                log_event(
                    _ART_LOG,
                    "artwork.cache_probe_failed",
                    level="WARNING",
                    path=str(candidate),
                    error_type=type(exc).__name__,
                    error=str(exc)[:300],
                )
                continue
        return None

    def _store(self, digest: str, data: bytes, extension: str) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{digest}.", dir=self._dir)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            target = self._dir / f"{digest}{extension}"
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError as cleanup_exc:
                log_event(
                    _ART_LOG,
                    "artwork.cache_cleanup_failed",
                    level="WARNING",
                    path=tmp_name,
                    error=str(cleanup_exc),
                )
            raise
        return target

    def _download(self, url: str) -> tuple[bytes, str] | None:
        """Fetch *url*; returns ``(bytes, extension)`` or ``None`` on failure."""
        request = Request(
            url,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept": "image/*,*/*;q=0.8",
            },
        )
        host = urlparse(url).hostname or ""
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise URLError(f"unexpected HTTP status {status}")
                data = response.read(self._max_bytes + 1)
        except (HTTPError, URLError, OSError, TimeoutError) as exc:
            log_event(
                _ART_LOG,
                "artwork.download_failed",
                level="WARNING",
                host=host,
                error_type=type(exc).__name__,
                error=str(exc)[:300],
            )
            return None
        if len(data) > self._max_bytes:
            log_event(
                _ART_LOG,
                "artwork.too_large",
                level="WARNING",
                host=host,
                bytes=len(data),
                limit=self._max_bytes,
            )
            return None
        extension = _sniff_extension(data)
        if not extension:
            log_event(
                _ART_LOG,
                "artwork.not_an_image",
                level="WARNING",
                host=host,
                bytes=len(data),
            )
            return None
        return data, extension


__all__ = [
    "ArtworkCache",
    "DEFAULT_CACHE_RELATIVE",
    "ENV_ARTWORK_CACHE_DIR",
    "default_artwork_cache_dir",
]
