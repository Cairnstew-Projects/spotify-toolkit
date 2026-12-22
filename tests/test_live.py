"""Offline tests for the live playback module: context, playlist identity, watcher."""

from __future__ import annotations

import argparse
from itertools import islice
from unittest.mock import MagicMock

from spotify_playlist_manager import PlaylistManager
from spotify_playlist_manager.live import (
    current_playlist,
    current_playlist_id,
    find_playlist_for_track,
    watch_now_playing,
)
from spotify_playlist_manager.models import NowPlaying, PlaybackContext, Playlist, Track


def _track(track_id: str = "t1", name: str = "Song") -> Track:
    return Track(
        id=track_id,
        name=name,
        artists=["Artist"],
        album="Album",
        uri=f"spotify:track:{track_id}",
        duration_ms=180_000,
    )


def _now(context: PlaybackContext | None = None, track: Track | None = None) -> NowPlaying:
    return NowPlaying(
        track=track or _track(),
        is_playing=True,
        progress_ms=1000,
        device_name="Kitchen",
        device_type="Speaker",
        context=context or PlaybackContext(),
    )


def _playback(
    track_id: str = "t1",
    name: str = "Song",
    context: dict | None = None,
) -> dict:
    return {
        "device": {"name": "Kitchen", "type": "Speaker", "volume_percent": 80},
        "is_playing": True,
        "progress_ms": 1000,
        "item": {
            "type": "track",
            "id": track_id,
            "name": name,
            "artists": [{"name": "Artist"}],
            "uri": f"spotify:track:{track_id}",
        },
        "context": context,
    }


class _FakeClient:
    """Fake spotipy client covering playback + playlist endpoints."""

    def __init__(self, playback_responses: list[dict | None]) -> None:
        self._queue = list(playback_responses)
        self.calls = 0

    def current_playback(self):
        self.calls += 1
        if not self._queue:
            return None
        return self._queue.pop(0)

    def playlist(self, playlist_id: str):
        return {
            "id": playlist_id,
            "name": "Road Trip",
            "uri": f"spotify:playlist:{playlist_id}",
            "owner": {"display_name": "Sean"},
        }

    def playlist_tracks(self, playlist_id: str, limit: int = 100, offset: int = 0):
        if offset:
            return {"items": []}
        return {
            "items": [
                _api_track("t1", "First"),
                _api_track("t2", "Second"),
            ]
        }


def _api_track(track_id: str, name: str) -> dict:
    return {
        "type": "track",
        "id": track_id,
        "name": name,
        "artists": [{"name": "Artist"}],
        "album": {"name": "Album"},
        "uri": f"spotify:track:{track_id}",
        "duration_ms": 180_000,
    }


class TestPlaybackContextModel:
    def test_parses_playlist_context(self) -> None:
        snap = NowPlaying.from_spotify(
            _playback(context={"type": "playlist", "uri": "spotify:playlist:pl42"})
        )
        assert snap.context.type == "playlist"
        assert snap.context.uri == "spotify:playlist:pl42"
        assert snap.context.id == "pl42"
        assert snap.context.is_playlist is True
        assert snap.context_playlist_id == "pl42"

    def test_album_context_is_not_a_playlist(self) -> None:
        snap = NowPlaying.from_spotify(
            _playback(context={"type": "album", "uri": "spotify:album:al7"})
        )
        assert snap.context.type == "album"
        assert snap.context.id == "al7"
        assert snap.context.is_playlist is False
        assert snap.context_playlist_id == ""

    def test_missing_context_is_empty(self) -> None:
        snap = NowPlaying.from_spotify(_playback())
        assert snap.context == PlaybackContext()
        assert snap.context_playlist_id == ""

    def test_to_dict_includes_context(self) -> None:
        snap = NowPlaying.from_spotify(
            _playback(context={"type": "playlist", "uri": "spotify:playlist:pl42"})
        )
        data = snap.to_dict()
        assert data["context"] == {"type": "playlist", "uri": "spotify:playlist:pl42"}


class TestCurrentPlaylistId:
    def test_context_identifies_playlist_without_scanning(self) -> None:
        mgr = MagicMock()
        now = _now(PlaybackContext(type="playlist", uri="spotify:playlist:pl_ctx"))
        assert current_playlist_id(mgr, now) == "pl_ctx"
        mgr.playlists.assert_not_called()
        mgr.now_playing.assert_not_called()

    def test_explicit_playlist_wins_and_is_normalized(self) -> None:
        mgr = MagicMock()
        now = _now(PlaybackContext(type="playlist", uri="spotify:playlist:pl_ctx"))
        assert current_playlist_id(mgr, now, playlist="spotify:playlist:plEXPLICIT123") == "plEXPLICIT123"
        assert current_playlist_id(mgr, now, playlist="pl_explicit") == "pl_explicit"

    def test_no_context_returns_empty_without_scanning_by_default(self) -> None:
        mgr = MagicMock()
        now = _now(PlaybackContext(type="album", uri="spotify:album:al7"))
        assert current_playlist_id(mgr, now) == ""
        mgr.playlists.assert_not_called()

    def test_fallback_scan_when_requested(self) -> None:
        mgr = MagicMock()
        mgr.playlists.return_value = [MagicMock(id="pl_a")]
        mgr.tracks.return_value = [_track("pl_track")]
        now = _now(PlaybackContext(type="album", uri="spotify:album:al7"), _track("pl_track"))
        assert current_playlist_id(mgr, now, fallback_scan=True) == "pl_a"
        mgr.playlists.assert_called_once()

    def test_nothing_playing_returns_empty(self) -> None:
        mgr = MagicMock()
        mgr.now_playing.return_value = None
        assert current_playlist_id(mgr) == ""
        assert current_playlist(mgr) is None

    def test_find_playlist_for_track_scan_utility(self) -> None:
        mgr = MagicMock()
        mgr.playlists.return_value = [MagicMock(id="pl_a"), MagicMock(id="pl_b")]
        mgr.tracks.side_effect = [[_track("x")], [_track("target")]]
        assert find_playlist_for_track(mgr, "target") == "pl_b"


class TestCurrentPlaylist:
    def test_fetches_full_playlist_from_context(self) -> None:
        mgr = MagicMock()
        full = Playlist(id="pl42", name="Road Trip", tracks=[_track("t1"), _track("t2")])
        mgr.playlist.return_value = full
        now = _now(PlaybackContext(type="playlist", uri="spotify:playlist:pl42"))

        result = current_playlist(mgr, now)

        assert result is full
        mgr.playlist.assert_called_once_with("pl42", fetch_tracks=True)

    def test_returns_none_for_non_playlist_context(self) -> None:
        mgr = MagicMock()
        now = _now(PlaybackContext(type="album", uri="spotify:album:al7"))
        assert current_playlist(mgr, now) is None
        mgr.playlist.assert_not_called()

    def test_manager_convenience_method_uses_fake_client(self) -> None:
        pl_id = "pl" + "0" * 20  # bare Spotify ids are 22 base62 chars
        response = _playback(context={"type": "playlist", "uri": f"spotify:playlist:{pl_id}"})
        client = _FakeClient([response, response])
        mgr = PlaylistManager(client)  # type: ignore[arg-type]

        assert mgr.current_playlist_id() == pl_id
        playlist = mgr.current_playlist()
        assert playlist is not None
        assert playlist.id == pl_id
        assert playlist.name == "Road Trip"
        assert [t.id for t in playlist.tracks] == ["t1", "t2"]


class TestWatchContext:
    def test_context_change_is_emitted_as_a_change(self) -> None:
        responses = [
            _playback(context={"type": "playlist", "uri": "spotify:playlist:pl_a"}),
            _playback(context={"type": "playlist", "uri": "spotify:playlist:pl_b"}),
        ]
        mgr = PlaylistManager(_FakeClient(responses))  # type: ignore[arg-type]

        seen = [
            snap.context_playlist_id
            for snap in islice(watch_now_playing(mgr, interval=0.01), 2)
        ]
        assert seen == ["pl_a", "pl_b"]


class TestNowCli:
    def _args(self, **kwargs) -> argparse.Namespace:
        defaults = {"watch": False, "interval": 5.0, "json": False, "playlist": False}
        defaults.update(kwargs)
        return argparse.Namespace(**defaults)

    def test_now_playlist_prints_playlist_with_marker(self, capsys) -> None:
        from spotify_playlist_manager.cli import cmd_now

        mgr = MagicMock()
        now = _now(
            PlaybackContext(type="playlist", uri="spotify:playlist:pl42"),
            _track("t2", "Second"),
        )
        mgr.now_playing.return_value = now
        mgr.playlist.return_value = Playlist(
            id="pl42",
            name="Road Trip",
            owner="Sean",
            tracks=[_track("t1", "First"), _track("t2", "Second")],
        )

        cmd_now(mgr, self._args(playlist=True))
        out = capsys.readouterr().out
        assert "# Road Trip" in out
        assert "▶  2. Second" in out
        assert "  1. First" in out

    def test_now_playlist_json_includes_playlist(self, capsys) -> None:
        import json

        from spotify_playlist_manager.cli import cmd_now

        mgr = MagicMock()
        now = _now(PlaybackContext(type="playlist", uri="spotify:playlist:pl42"))
        mgr.now_playing.return_value = now
        mgr.playlist.return_value = Playlist(
            id="pl42", name="Road Trip", tracks=[_track("t1")]
        )

        cmd_now(mgr, self._args(playlist=True, json=True))
        data = json.loads(capsys.readouterr().out)
        assert data["context"]["type"] == "playlist"
        assert data["playlist"]["name"] == "Road Trip"
