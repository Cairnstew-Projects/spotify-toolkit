"""Offline tests for the CLI parser, local commands, and public API exports."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

import spotify_playlist_manager as spm
from spotify_playlist_manager import cli as cli_mod
from spotify_playlist_manager.models import Track
from spotify_playlist_manager.ratings import RatingStore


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


def test_stream_play_requires_target_before_api_calls() -> None:
    parser = cli_mod._build_parser()
    args = parser.parse_args(["stream", "play"])
    manager = MagicMock()

    with pytest.raises(SystemExit, match="play requires"):
        cli_mod.cmd_stream(manager, args)
    manager.find_device.assert_not_called()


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
