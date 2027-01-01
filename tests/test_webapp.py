"""Offline tests for the web app's data/loader helpers."""

from __future__ import annotations

from unittest.mock import MagicMock

import spotipy

from spotify_playlist_manager import PlaylistManager
from spotify_playlist_manager.errors import PlaylistNotFoundError
from spotify_playlist_manager.library import LibraryService
from spotify_playlist_manager.models import NowPlaying, PlaybackContext, Playlist, Track
from spotify_playlist_manager.rate_limit import RateLimitGuard
from spotify_playlist_manager.webapp import (
    PlaybackSnapshot,
    build_rating_metadata,
    cooldown_message,
    describe_error,
    format_duration,
    load_snapshot,
    should_pause_polling,
)


def _now(playlist_id: str = "pl123") -> NowPlaying:
    return NowPlaying(
        track=Track(
            id="t1",
            name="Song",
            artists=["Artist"],
            album="Album",
            uri="spotify:track:t1",
        ),
        is_playing=True,
        device_name="Kitchen",
        context=PlaybackContext(type="playlist", uri=f"spotify:playlist:{playlist_id}"),
    )


def _spotify_error(status: int, headers: dict | None = None) -> spotipy.SpotifyException:
    return spotipy.SpotifyException(status, -1, "error", headers=headers or {})


def test_load_snapshot_returns_now_and_playlist(tmp_path) -> None:
    playlist = Playlist(id="pl123", name="Road Trip", tracks=[_now().track])
    manager = MagicMock()
    manager.now_playing.return_value = _now()
    manager.playlist.return_value = playlist
    library = LibraryService(manager, cache_path=tmp_path / "ui-cache.json")

    snapshot = load_snapshot(manager, library=library)

    assert snapshot.now is not None
    assert snapshot.playlist is playlist
    assert snapshot.error == ""
    manager.playlist.assert_called_once_with("pl123", fetch_tracks=True)


def test_load_snapshot_handles_nothing_playing() -> None:
    manager = MagicMock()
    manager.now_playing.return_value = None
    snapshot = load_snapshot(manager)
    assert snapshot == PlaybackSnapshot()
    manager.playlist.assert_not_called()


def test_load_snapshot_reports_rate_limit_on_playback() -> None:
    manager = MagicMock()
    manager.now_playing.side_effect = _spotify_error(
        429, {"Retry-After": "12"}
    )
    snapshot = load_snapshot(manager)
    assert snapshot.now is None
    assert "rate limit" in snapshot.error.lower()
    assert "12" in snapshot.error
    manager.playlist.assert_not_called()


def test_load_snapshot_reuses_cached_playlist_for_same_context() -> None:
    playlist = Playlist(id="pl123", name="Cached", tracks=[_now().track])
    manager = MagicMock()
    manager.now_playing.return_value = _now()

    snapshot = load_snapshot(manager, cached_playlist=playlist)

    assert snapshot.playlist is playlist
    manager.playlist.assert_not_called()


def test_load_snapshot_reports_shared_guard_cooldown_without_api_call() -> None:
    class _Fake:
        calls = 0

        def current_playback(self):
            self.calls += 1
            raise AssertionError("should not call API while cooling down")

    guard = RateLimitGuard()
    guard.record_429(180, reason="QUOTA_EXCEEDED")
    fake = _Fake()
    manager = PlaylistManager(fake, rate_limit=guard)

    snapshot = load_snapshot(manager)

    assert fake.calls == 0
    assert "quota" in snapshot.error.lower()
    assert "3m" in snapshot.error


def test_should_pause_polling_on_inactivity() -> None:
    assert should_pause_polling(100.0, 60.0, now=159.0) is False
    assert should_pause_polling(100.0, 60.0, now=161.0) is True
    assert should_pause_polling(100.0, 0.0, now=9999.0) is False


def test_quota_error_message_and_duration_format() -> None:
    message = describe_error(
        _spotify_error_with_reason(429, "QUOTA_EXCEEDED", {"Retry-After": "34980"})
    )
    assert "quota" in message.lower()
    assert "9h" in message
    assert format_duration(180) == "3m 00s"
    assert format_duration(45) == "45s"
    assert "temporarily unavailable" in cooldown_message("QUOTA_EXCEEDED", 10).lower()


def _spotify_error_with_reason(status: int, reason: str, headers: dict) -> Exception:
    return spotipy.SpotifyException(
        status, -1, "error", reason=reason, headers=headers
    )


def test_playlist_failure_keeps_now_playing(tmp_path) -> None:
    manager = MagicMock()
    manager.now_playing.return_value = _now()
    manager.playlist.side_effect = PlaylistNotFoundError("not found")
    library = LibraryService(manager, cache_path=tmp_path / "ui-cache.json")
    snapshot = load_snapshot(manager, library=library)
    assert snapshot.now is not None
    assert snapshot.playlist is None
    assert "not found" in snapshot.error


def test_load_snapshot_reuses_library_cache_and_stale_fallback(tmp_path) -> None:
    playlist = Playlist(id="pl123", name="Road Trip", tracks=[_now().track])
    manager = MagicMock()
    manager.now_playing.return_value = _now()
    manager.playlist.return_value = playlist
    cache_path = tmp_path / "ui-cache.json"

    seeded = load_snapshot(
        manager,
        library=LibraryService(manager, cache_path=cache_path, cache_ttl=0),
    )
    assert seeded.playlist is playlist

    fresh_manager = MagicMock()
    fresh_manager.now_playing.return_value = _now()
    cached = load_snapshot(
        fresh_manager,
        library=LibraryService(fresh_manager, cache_path=cache_path, cache_ttl=3600),
    )
    assert cached.playlist is not None
    assert [track.id for track in cached.playlist.tracks] == ["t1"]
    assert cached.error == ""
    fresh_manager.playlist.assert_not_called()

    failing_manager = MagicMock()
    failing_manager.now_playing.return_value = _now()
    failing_manager.playlist.side_effect = RuntimeError("quota cooldown")
    stale = load_snapshot(
        failing_manager,
        library=LibraryService(failing_manager, cache_path=cache_path, cache_ttl=0),
    )
    assert stale.playlist is not None
    assert stale.playlist.id == "pl123"
    assert stale.error == ""
    failing_manager.playlist.assert_called_once_with("pl123", fetch_tracks=True)


def test_load_snapshot_refresh_bypasses_library_cache(tmp_path) -> None:
    playlist = Playlist(id="pl123", name="Road Trip", tracks=[_now().track])
    updated = Playlist(id="pl123", name="Updated", tracks=[_now().track])
    manager = MagicMock()
    manager.now_playing.return_value = _now()
    manager.playlist.return_value = playlist
    library = LibraryService(
        manager, cache_path=tmp_path / "ui-cache.json", cache_ttl=3600
    )

    load_snapshot(manager, library=library)
    manager.playlist.return_value = updated
    refreshed = load_snapshot(manager, library=library, refresh=True)

    assert refreshed.playlist is updated
    assert manager.playlist.call_count == 2


def test_describe_error_walks_exception_cause() -> None:
    wrapped = PlaylistNotFoundError("not found")
    wrapped.__cause__ = _spotify_error(429, {"Retry-After": "5"})
    message = describe_error(wrapped)
    assert "rate limit" in message.lower()
    assert "5" in message


def test_describe_auth_error() -> None:
    assert "authorization" in describe_error(_spotify_error(401)).lower()


def test_build_rating_metadata_captures_playback_and_previous_songs() -> None:
    current = _now().track
    previous = Track(id="old", name="Old Song", artists=["Old Artist"])
    playlist = Playlist(
        id="pl123",
        name="Road Trip",
        owner="Sean",
        tracks=[previous, current],
    )
    snapshot = PlaybackSnapshot(now=_now(), playlist=playlist)

    metadata = build_rating_metadata(
        snapshot,
        track_history=[previous, current],
    )

    assert metadata["source"] == "webapp"
    assert metadata["previous_track_id"] == "old"
    assert metadata["previous_track_ids"] == ["old"]
    assert metadata["previous_tracks"][0]["name"] == "Old Song"
    assert metadata["observed_recent_track_ids"] == ["t1", "old"]
    assert metadata["current_playing_track_id"] == "t1"
    assert metadata["playback"]["device_name"] == "Kitchen"
    assert metadata["playlist"]["id"] == "pl123"
    assert metadata["playlist_position"] == 1


def test_build_rating_metadata_for_selected_playlist_track() -> None:
    current = _now().track
    selected = Track(id="picked", name="Picked", artists=["Artist"])
    playlist = Playlist(id="pl123", name="Mix", tracks=[current, selected])
    snapshot = PlaybackSnapshot(now=_now(), playlist=playlist)

    metadata = build_rating_metadata(
        snapshot,
        track_history=[current],
        selected_track=selected,
        manual_selection=True,
    )

    assert metadata["selected_from_playlist"] is True
    assert metadata["playlist_position"] == 1
    assert metadata["current_playing_track_id"] == "t1"


def test_sync_playlist_ratings_updates_cached_desktop_playlist(
    monkeypatch, tmp_path
) -> None:
    from spotify_playlist_manager.ratings import RatingStore
    from spotify_playlist_manager.ui_cache import UICache
    from spotify_playlist_manager.webapp import sync_playlist_ratings

    cache_path = tmp_path / "ui-cache.json"
    monkeypatch.setenv("SPM_UI_CACHE_PATH", str(cache_path))
    a = Track(id="a" * 22, name="A", uri="spotify:track:" + "a" * 22)
    b = Track(id="b" * 22, name="B", uri="spotify:track:" + "b" * 22)
    UICache(cache_path).store(
        "playlist:pl123",
        {
            "playlist": {"id": "pl123", "name": "Mix", "track_count": 2},
            "tracks": [a.to_dict(), b.to_dict()],
        },
    )
    store = RatingStore(tmp_path / "ratings.json")
    store.set_rating(b, 9)
    manager = MagicMock()
    manager.tracks.return_value = [a, b]

    result = sync_playlist_ratings(manager, store, "pl123")

    assert result.changed is True
    manager.replace_tracks.assert_called_once_with("pl123", [b.uri, a.uri])
    cached = UICache(cache_path).lookup("playlist:pl123")[0]
    assert [track["id"] for track in cached["tracks"]] == [b.id, a.id]


def test_main_wires_cli_arguments(monkeypatch, tmp_path) -> None:
    from spotify_playlist_manager import webapp

    fake_manager = MagicMock()
    called = {}
    logging_calls = []
    monkeypatch.setattr(
        webapp.PlaylistManager, "from_env", classmethod(lambda cls: fake_manager)
    )
    monkeypatch.setattr(
        webapp, "setup_logging", lambda **kwargs: logging_calls.append(kwargs)
    )

    def fake_run(manager, store, **kwargs):
        called["manager"] = manager
        called["store"] = store
        called["kwargs"] = kwargs

    monkeypatch.setattr(webapp, "run_webapp", fake_run)
    db = tmp_path / "ratings.json"

    assert (
        webapp.main(
            [
                "--host", "0.0.0.0",
                "--port", "9000",
                "--db", str(db),
                "--idle-timeout", "45",
                "--no-browser",
            ]
        )
        == 0
    )
    assert called["manager"] is fake_manager
    assert called["store"].path == db
    assert called["kwargs"]["host"] == "0.0.0.0"
    assert called["kwargs"]["port"] == 9000
    assert called["kwargs"]["idle_timeout"] == 45.0
    assert called["kwargs"]["show"] is False
    assert logging_calls == [
        {
            "level": "WARNING",
            "log_file": str(webapp.default_log_path()),
            "file_level": "INFO",
            "console": True,
        }
    ]
