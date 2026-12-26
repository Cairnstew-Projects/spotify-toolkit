"""Offline tests for newly-added library convenience features."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import spotipy

from spotify_playlist_manager import PlaylistManager
from spotify_playlist_manager.errors import PlaylistNotFoundError
from spotify_playlist_manager.live import PlayingPlaylist, playing_playlist
from spotify_playlist_manager.models import NowPlaying, PlaybackContext, Playlist, Track

PLAYLIST_ID = "aaaaaaaaaaaaaaaaaaaaaa"
TRACK_A = "t000000000000000000000"
TRACK_B = "t000000000000000000001"


def _track(track_id: str, name: str = "Song") -> Track:
    return Track(
        id=track_id,
        name=name,
        artists=["Artist"],
        album="Album",
        uri=f"spotify:track:{track_id}",
        duration_ms=180_000,
    )


class _FakeClient:
    def __init__(self, track_ids: list[str]) -> None:
        self._track_ids = list(track_ids)
        self.replaced: list[list[str]] = []

    def playlist_tracks(self, playlist_id, limit=100, offset=0):
        return {
            "items": [
                {"item": {"type": "track", "id": tid, "name": tid, "uri": f"spotify:track:{tid}"}}
                for tid in self._track_ids[offset : offset + limit]
            ]
        }

    def playlist_replace_items(self, playlist_id, uris):
        self.replaced.append(list(uris))
        self._track_ids = [uri.rsplit(":", 1)[-1] for uri in uris]


class TestDedupe:
    def test_removes_duplicates_keeping_first(self) -> None:
        fake = _FakeClient([TRACK_A, TRACK_B, TRACK_A, TRACK_B, TRACK_A])
        mgr = PlaylistManager(fake)  # type: ignore[arg-type]

        removed = mgr.dedupe(PLAYLIST_ID)

        assert removed == 3
        assert fake.replaced == [[f"spotify:track:{TRACK_A}", f"spotify:track:{TRACK_B}"]]
        assert [t.id for t in mgr.tracks(PLAYLIST_ID)] == [TRACK_A, TRACK_B]

    def test_no_write_when_already_unique(self) -> None:
        fake = _FakeClient([TRACK_A, TRACK_B])
        mgr = PlaylistManager(fake)  # type: ignore[arg-type]

        assert mgr.dedupe(PLAYLIST_ID) == 0
        assert fake.replaced == []


class _ReplaceFakeClient:
    def __init__(self) -> None:
        self.replaced: list[list[str]] = []
        self.added: list[list[str]] = []

    def playlist_replace_items(self, playlist_id, uris):
        self.replaced.append(list(uris))

    def playlist_add_items(self, playlist_id, uris, position=None):
        self.added.append(list(uris))


class TestReplaceTracks:
    def test_chunks_more_than_100_tracks(self) -> None:
        ids = [f"t{i:021d}" for i in range(150)]
        fake = _ReplaceFakeClient()
        mgr = PlaylistManager(fake)  # type: ignore[arg-type]

        mgr.replace_tracks(PLAYLIST_ID, ids)

        assert len(fake.replaced) == 1
        assert len(fake.replaced[0]) == 100
        assert len(fake.added) == 1
        assert len(fake.added[0]) == 50

    def test_clear_uses_empty_replace(self) -> None:
        fake = _ReplaceFakeClient()
        mgr = PlaylistManager(fake)  # type: ignore[arg-type]

        mgr.replace_tracks(PLAYLIST_ID, [])

        assert fake.replaced == [[]]
        assert fake.added == []


class TestPlayingPlaylist:
    def test_returns_playlist_and_current_position(self) -> None:
        mgr = MagicMock()
        tracks = [_track(TRACK_A, "One"), _track(TRACK_B, "Two")]
        mgr.playlist.return_value = Playlist(id=PLAYLIST_ID, name="Mix", tracks=tracks)
        now = NowPlaying(
            track=tracks[1],
            context=PlaybackContext(type="playlist", uri=f"spotify:playlist:{PLAYLIST_ID}"),
        )

        result = playing_playlist(mgr, now)

        assert isinstance(result, PlayingPlaylist)
        assert result.playlist.name == "Mix"
        assert result.track_id == TRACK_B
        assert result.position == 1
        assert result.current_track is tracks[1]

    def test_position_none_when_track_not_in_playlist(self) -> None:
        mgr = MagicMock()
        mgr.playlist.return_value = Playlist(id=PLAYLIST_ID, name="Mix", tracks=[_track(TRACK_A)])
        now = NowPlaying(
            track=_track(TRACK_B),
            context=PlaybackContext(type="playlist", uri=f"spotify:playlist:{PLAYLIST_ID}"),
        )

        result = playing_playlist(mgr, now)

        assert result is not None
        assert result.position is None
        assert result.current_track is None

    def test_none_when_context_is_not_playlist(self) -> None:
        mgr = MagicMock()
        now = NowPlaying(
            track=_track(TRACK_A),
            context=PlaybackContext(type="album", uri="spotify:album:al1"),
        )
        assert playing_playlist(mgr, now) is None
        mgr.playlist.assert_not_called()

    def test_manager_convenience_method(self) -> None:
        mgr = MagicMock()
        mgr.now_playing.return_value = None
        # Exercise PlaylistManager.playing_playlist wiring without a real API.
        fake_client = MagicMock()
        fake_client.current_playback.return_value = None
        real_mgr = PlaylistManager(fake_client)
        assert real_mgr.playing_playlist() is None


class TestPlaylistErrors:
    def test_only_404_maps_to_playlist_not_found(self) -> None:
        class NotFoundClient:
            def playlist(self, playlist_id):
                raise spotipy.SpotifyException(404, -1, "missing")

        class FlakyClient:
            def playlist(self, playlist_id):
                raise spotipy.SpotifyException(503, -1, "unavailable")

        with pytest.raises(PlaylistNotFoundError):
            PlaylistManager(NotFoundClient()).playlist(PLAYLIST_ID)  # type: ignore[arg-type]
        with pytest.raises(spotipy.SpotifyException):
            PlaylistManager(FlakyClient()).playlist(PLAYLIST_ID)  # type: ignore[arg-type]
