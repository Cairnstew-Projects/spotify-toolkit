"""Offline tests for OAuth token cache path resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from spotify_playlist_manager import auth


def test_default_cache_path_uses_xdg_cache_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(auth.ENV_CACHE_PATH, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert auth.default_cache_path() == (
        tmp_path / "cache" / "spotify-playlist-manager" / "token"
    )


def test_default_cache_path_falls_back_to_home_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(auth.ENV_CACHE_PATH, raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert auth.default_cache_path() == (
        tmp_path / "home" / ".cache" / "spotify-playlist-manager" / "token"
    )


def test_default_cache_path_honours_explicit_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    override = tmp_path / "custom" / "token.json"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv(auth.ENV_CACHE_PATH, str(override))
    assert auth.default_cache_path() == override


def test_user_auth_passes_resolved_cache_path_to_cache_handler(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, object] = {}
    cache_dir = tmp_path / "cache"

    class FakeCacheHandler:
        def __init__(self, cache_path: str) -> None:
            captured["handler_path"] = cache_path

    class FakePKCE:
        def __init__(self, **kwargs: object) -> None:
            captured["pkce"] = kwargs

    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "client-id")
    monkeypatch.delenv(auth.ENV_CACHE_PATH, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_dir))
    monkeypatch.setattr(auth, "CacheFileHandler", FakeCacheHandler)
    monkeypatch.setattr(auth.spotipy, "SpotifyPKCE", FakePKCE)
    monkeypatch.setattr(auth, "_spotify_client", lambda **kwargs: object())

    auth.client_from_env(flow="user")

    expected = str(cache_dir / "spotify-playlist-manager" / "token")
    assert captured["handler_path"] == expected
    assert captured["pkce"]["cache_handler"] is not None
    token_dir = cache_dir / "spotify-playlist-manager"
    assert token_dir.is_dir()
    assert token_dir.stat().st_mode & 0o777 == 0o700
    token_file = token_dir / "token"
    assert token_file.is_file()
    assert token_file.stat().st_mode & 0o777 == 0o600
    assert token_file.read_text(encoding="utf-8") == "null"


def test_cache_handler_tightens_existing_token_permissions(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("{}", encoding="utf-8")
    token.chmod(0o644)

    auth._cache_handler(token)

    assert token.stat().st_mode & 0o777 == 0o600


def test_cache_handler_does_not_follow_symlinked_token(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_text("keep", encoding="utf-8")
    target.chmod(0o644)
    token = tmp_path / "token"
    token.symlink_to(target)

    handler = auth._cache_handler(token)

    assert target.stat().st_mode & 0o777 == 0o644
    assert target.read_text(encoding="utf-8") == "keep"
    assert not token.is_symlink()
    assert token.stat().st_mode & 0o777 == 0o600
    assert handler.get_cached_token() is None


def test_cache_handler_leaves_existing_parent_mode_unchanged(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)

    auth._cache_handler(shared / "token")

    assert shared.stat().st_mode & 0o777 == 0o755


def test_credentials_auth_defaults_to_xdg_and_honours_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: list[str] = []

    class FakeCacheHandler:
        def __init__(self, cache_path: str) -> None:
            captured.append(cache_path)

    class FakePKCE:
        def __init__(self, **kwargs: object) -> None:
            pass

    monkeypatch.delenv(auth.ENV_CACHE_PATH, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(auth, "CacheFileHandler", FakeCacheHandler)
    monkeypatch.setattr(auth.spotipy, "SpotifyPKCE", FakePKCE)
    monkeypatch.setattr(auth, "_spotify_client", lambda **kwargs: object())

    auth.client_from_credentials("client-id", "secret")
    explicit = tmp_path / "explicit-token"
    auth.client_from_credentials("client-id", "secret", cache_path=explicit)

    assert captured == [
        str(tmp_path / "cache" / "spotify-playlist-manager" / "token"),
        str(explicit),
    ]
