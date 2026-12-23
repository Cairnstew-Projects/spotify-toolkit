"""Tests for the local artwork cache used by MPRIS and the desktop UI."""

from __future__ import annotations

from pathlib import Path

from spotify_playlist_manager.artwork import ArtworkCache, _sniff_extension

JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg"
PNG = b"\x89PNG\r\n\x1a\n" + b"fake-png"


class FakeArtworkCache(ArtworkCache):
    def __init__(self, tmp_path: Path, payloads: dict[str, tuple[bytes, str] | None]):
        super().__init__(cache_dir=tmp_path / "art", failure_ttl=60.0)
        self.payloads = payloads
        self.downloads: list[str] = []

    def _download(self, url: str):
        self.downloads.append(url)
        return self.payloads.get(url)


def test_local_url_downloads_once_and_returns_file_uri(tmp_path: Path) -> None:
    url = "https://i.scdn.co/image/ab67616d00001e02abc"
    cache = FakeArtworkCache(tmp_path, {url: (JPEG, ".jpg")})

    first = cache.local_url(url)
    assert first.startswith("file://")
    path = Path(first.removeprefix("file://"))
    assert path.is_file()
    assert path.suffix == ".jpg"
    assert path.read_bytes() == JPEG

    second = cache.local_url(url)
    assert second == first
    assert cache.downloads == [url]


def test_local_url_preserves_local_paths_and_rejects_other_hosts(tmp_path: Path) -> None:
    cache = FakeArtworkCache(tmp_path, {})
    assert cache.local_url("/tmp/cover.jpg") == "/tmp/cover.jpg"
    assert cache.local_url("file:///tmp/cover.jpg") == "file:///tmp/cover.jpg"
    for url in (
        "",
        "http://i.scdn.co/image/abc",
        "https://example.com/image/abc",
        "https://i.scdn.co:8443/image/abc",
        "not-a-url",
    ):
        assert cache.local_url(url) == ""
    assert cache.downloads == []


def test_download_failure_is_negative_cached(tmp_path: Path) -> None:
    url = "https://i.scdn.co/image/missing"
    cache = FakeArtworkCache(tmp_path, {url: None})
    assert cache.local_url(url) == ""
    assert cache.local_url(url) == ""
    assert cache.downloads == [url]


def test_local_urls_deduplicates_and_maps_results(tmp_path: Path) -> None:
    alpha = "https://i.scdn.co/image/alpha"
    beta = "https://mosaic.scdn.co/image/beta"
    cache = FakeArtworkCache(tmp_path, {alpha: (JPEG, ".jpg"), beta: (PNG, ".png")})
    resolved = cache.local_urls([alpha, beta, alpha, "", alpha])
    assert set(resolved) == {alpha, beta}
    assert resolved[alpha].endswith(".jpg")
    assert resolved[beta].endswith(".png")
    assert sorted(cache.downloads) == sorted([alpha, beta])


def test_sniff_extension_recognises_image_formats() -> None:
    assert _sniff_extension(JPEG) == ".jpg"
    assert _sniff_extension(PNG) == ".png"
    assert _sniff_extension(b"GIF89a") == ".gif"
    assert _sniff_extension(b"RIFF0000WEBP") == ".webp"
    assert _sniff_extension(b"<html>not an image</html>") == ""
