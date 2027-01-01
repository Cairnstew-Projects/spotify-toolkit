"""Offline tests for the CLI parser, local commands, and public API exports."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

import spotify_playlist_manager as spm
from spotify_playlist_manager import cli as cli_mod
from spotify_playlist_manager.models import Track
from spotify_playlist_manager.ratings import RatingStore
from spotify_playlist_manager.ui_cache import UICache


def test_public_exports_exist() -> None:
    for name in spm.__all__:
        assert hasattr(spm, name), f"missing exported symbol: {name}"


def test_parser_builds_all_subcommands() -> None:
    parser = cli_mod._build_parser()
    invocations = [
        ["whoami"],
        ["playlists"],
        ["create", "Mix"],
        ["show", "pl"],
        ["delete", "pl"],
        ["search", "daft punk"],
        ["add", "pl", "track"],
        ["remove", "pl", "track"],
        ["export", "out.json"],
        ["now", "--json"],
        ["move", "pl", "0", "1"],
        ["up", "pl", "0"],
        ["down", "pl", "0"],
        ["stream", "devices"],
        ["votes", "up"],
        ["votes", "list"],
        ["votes", "apply", "pl"],
        ["ratings", "list"],
        ["ratings", "sync", "pl"],
        ["soloist", "status"],
        ["soloist", "now", "--json"],
        ["soloist", "play", "spotify:track:4uLU6hMCjMI75M1A2tKUQC"],
        ["soloist", "volume", "50"],
        ["soloist", "setup-api-key"],
        ["web", "--no-browser"],
        ["web", "--no-browser", "--theme-file", "/tmp/theme.json"],
        ["mpris", "--backend", "auto"],
    ]
    for argv in invocations:
        args = parser.parse_args(argv)
        assert callable(args.func)


def test_main_ratings_list_needs_no_spotify_auth(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "ratings.json"
    track = Track(
        id="4uLU6hMCjMI75M1A2tKUQC",
        name="Instant Crush",
        artists=["Daft Punk"],
        uri="spotify:track:4uLU6hMCjMI75M1A2tKUQC",
    )
    RatingStore(path).set_rating(track, 8)

    def explode(cls, **kwargs):
        raise AssertionError("ratings list must not initialize Spotify auth")

    monkeypatch.setattr(cli_mod.PlaylistManager, "from_env", classmethod(explode))

    assert (
        cli_mod.main(
            ["--no-log-file", "ratings", "list", "--db", str(path)]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Instant Crush" in out
    assert "8/10" in out


def test_main_ratings_sync_dry_run_wires_manager_and_db(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "ratings.json"
    a = Track(id="t000000000000000000000", name="Low", uri="spotify:track:t000000000000000000000")
    b = Track(id="t000000000000000000001", name="High", uri="spotify:track:t000000000000000000001")
    store = RatingStore(path)
    store.set_rating(a, 3)
    store.set_rating(b, 9)

    manager = MagicMock()
    manager.tracks.return_value = [a, b]
    monkeypatch.setattr(
        cli_mod.PlaylistManager, "from_env", classmethod(lambda cls, **kw: manager)
    )

    code = cli_mod.main(
        [
            "--no-log-file",
            "ratings",
            "sync",
            "pl123",
            "--db",
            str(path),
            "--dry-run",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "High" in out
    assert "would reorder" in out
    manager.replace_tracks.assert_not_called()


def _track(track_id: str) -> Track:
    return Track(
        id=track_id,
        name=track_id,
        uri=f"spotify:track:{track_id}",
    )


def _seed_playlist_cache(path: Path, tracks: list[Track]) -> None:
    UICache(path).store(
        "playlist:pl123",
        {
            "playlist": {
                "id": "pl123",
                "name": "Mix",
                "track_count": len(tracks),
            },
            "tracks": [track.to_dict() for track in tracks],
        },
    )


def test_main_ratings_sync_updates_cached_ui_playlist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ratings_path = tmp_path / "ratings.json"
    cache_path = tmp_path / "ui-cache.json"
    monkeypatch.setenv("SPM_UI_CACHE_PATH", str(cache_path))
    a = Track(id="t000000000000000000000", name="Low", uri="spotify:track:t000000000000000000000")
    b = Track(id="t000000000000000000001", name="High", uri="spotify:track:t000000000000000000001")
    store = RatingStore(ratings_path)
    store.set_rating(a, 3)
    store.set_rating(b, 9)
    _seed_playlist_cache(cache_path, [a, b])

    manager = MagicMock()
    manager.tracks.return_value = [a, b]
    monkeypatch.setattr(
        cli_mod.PlaylistManager, "from_env", classmethod(lambda cls, **kw: manager)
    )
    code = cli_mod.main(
        [
            "--no-log-file",
            "ratings",
            "sync",
            "pl123",
            "--db",
            str(ratings_path),
        ]
    )
    assert code == 0
    manager.replace_tracks.assert_called_once()
    cached = UICache(cache_path).lookup("playlist:pl123")[0]
    assert [track["id"] for track in cached["tracks"]] == [b.id, a.id]


def test_main_add_invalidates_ui_playlist_and_list_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cache_path = tmp_path / "ui-cache.json"
    monkeypatch.setenv("SPM_UI_CACHE_PATH", str(cache_path))
    cache = UICache(cache_path)
    cache.store("playlists", {"playlists": []})
    _seed_playlist_cache(cache_path, [_track("t1")])

    manager = MagicMock()
    monkeypatch.setattr(
        cli_mod.PlaylistManager, "from_env", classmethod(lambda cls, **kw: manager)
    )
    code = cli_mod.main(
        [
            "--no-log-file",
            "add",
            "pl123",
            "spotify:track:t000000000000000000001",
        ]
    )
    assert code == 0
    manager.add_tracks.assert_called_once()
    assert cache.lookup("playlists")[0] is None
    assert cache.lookup("playlist:pl123")[0] is None


def test_main_move_invalidates_only_playlist_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cache_path = tmp_path / "ui-cache.json"
    monkeypatch.setenv("SPM_UI_CACHE_PATH", str(cache_path))
    cache = UICache(cache_path)
    cache.store("playlists", {"playlists": []})
    _seed_playlist_cache(cache_path, [_track("t1"), _track("t2")])

    manager = MagicMock()
    manager.move_track.return_value = 1
    manager.tracks.return_value = [_track("t1"), _track("t2")]
    monkeypatch.setattr(
        cli_mod.PlaylistManager, "from_env", classmethod(lambda cls, **kw: manager)
    )
    code = cli_mod.main(["--no-log-file", "move", "pl123", "0", "1"])
    assert code == 0
    manager.move_track.assert_called_once_with("pl123", 0, 1)
    assert cache.lookup("playlists")[0] is not None
    assert cache.lookup("playlist:pl123")[0] is None


def test_stream_play_requires_target_before_api_calls() -> None:
    parser = cli_mod._build_parser()
    args = parser.parse_args(["stream", "play"])
    manager = MagicMock()

    with pytest.raises(SystemExit, match="play requires"):
        cli_mod.cmd_stream(manager, args)
    manager.find_device.assert_not_called()


def test_main_soloist_setup_api_key_rejects_oversized_stdin(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import io
    import sys

    monkeypatch.setattr(sys, "stdin", io.StringIO("x" * 5000))
    code = cli_mod.main(
        [
            "--no-log-file",
            "soloist",
            "setup-api-key",
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    assert code == 1
    assert "too long" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()

    monkeypatch.setattr(sys, "stdin", io.StringIO("\n\n" + "x" * 5000))
    code = cli_mod.main(
        [
            "--no-log-file",
            "soloist",
            "setup-api-key",
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    assert code == 1
    assert "too long" in capsys.readouterr().err
    assert not (tmp_path / "data").exists()


def test_main_returns_error_on_exception(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_mod.PlaylistManager,
        "from_env",
        classmethod(lambda cls, **kw: (_ for _ in ()).throw(RuntimeError("boom"))),
    )
    assert cli_mod.main(["--no-log-file", "whoami"]) == 1
    assert "boom" in capsys.readouterr().err
