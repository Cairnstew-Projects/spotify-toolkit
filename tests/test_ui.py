"""Unit tests for the JSON desktop-UI command surface."""

from __future__ import annotations

import json

import pytest

from spotify_playlist_manager import cli
from spotify_playlist_manager.errors import SpotifyPlaylistError
from spotify_playlist_manager.models import NowPlaying, PlaybackContext, Playlist, Track
from spotify_playlist_manager.ratings import RatingStore
from spotify_playlist_manager.shuffle import MODE_OFF, MODE_SMART, ShufflePlan
from spotify_playlist_manager.soloist import SoloistDevice, now_playing_from_soloist
from spotify_playlist_manager.ui import UIService, _track_from_payload


class PassThroughArtworkCache:
    """Pretend every artwork URL is already local (keeps tests offline)."""

    def local_url(self, url):
        return url

    def local_urls(self, urls):
        return {url: url for url in dict.fromkeys(urls)}


class MappingArtworkCache:
    def __init__(self, mapping):
        self.mapping = mapping

    def local_url(self, url):
        return self.mapping.get(url, "")

    def local_urls(self, urls):
        return {url: self.mapping.get(url, "") for url in dict.fromkeys(urls)}


class FakeManager:
    """Minimal stand-in for PlaylistManager endpoints used by UIService."""

    def __init__(self) -> None:
        self.playlists_result = [
            Playlist(
                id="p1",
                name="Favourites",
                owner="seanc",
                image_url="https://img/p1",
                track_count=2,
            )
        ]
        self.playlist_result = Playlist(
            id="p1",
            name="Favourites",
            owner="seanc",
            tracks=[
                Track(id="t1", name="One", artists=["A"], uri="spotify:track:t1"),
                Track(id="t2", name="Two", artists=["B"], uri="spotify:track:t2"),
            ],
        )
        self.search_result = [
            Track(id="t1", name="One", artists=["A"], uri="spotify:track:t1")
        ]
        self.calls: list[tuple] = []
        self.devices_result = [
            {
                "id": "dev-soloist",
                "name": "Spm-Soloist",
                "is_active": False,
                "is_restricted": False,
            }
        ]

    def playlists(self):
        return self.playlists_result

    def playlist(self, ref, fetch_tracks=False):
        self.calls.append(("playlist", ref, fetch_tracks))
        return self.playlist_result

    def search(self, query, limit=10):
        self.calls.append(("search", query, limit))
        return self.search_result

    def devices(self):
        return self.devices_result

    def play_track(self, track_ref, device_id=None):
        self.calls.append(("play_track", track_ref, device_id))

    def play_playlist_track(self, playlist_ref, track_ref, *, position=None, device_id=None):
        self.calls.append(("play_playlist_track", playlist_ref, track_ref, position, device_id))

    def play_context(self, device_id, context_uri):
        self.calls.append(("play_context", device_id, context_uri))

    def set_volume(self, device_id, volume_percent):
        self.calls.append(("set_volume", device_id, volume_percent))

    def replace_tracks(self, ref, tracks):
        self.calls.append(("replace_tracks", ref, list(tracks)))

    def tracks(self, ref):
        return self.playlist_result.tracks

    def now_playing(self):
        return NOW_PLAYING


NOW_PLAYING = NowPlaying(
    track=Track(id="t1", name="One", artists=["A"], album="Album", uri="spotify:track:t1"),
    is_playing=True,
    progress_ms=12000,
    device_name="Spm-Soloist",
    volume_percent=80,
    context=PlaybackContext(type="playlist", uri="spotify:playlist:p1"),
)


class UnreachableSoloist:
    name = "Spm-Soloist"

    def playback_state(self):
        return None

    def is_logged_in(self):
        return False

    def play(self, uri):
        raise AssertionError("must not use soloist")


class ReachableSoloist(SoloistDevice):
    def __init__(self) -> None:
        super().__init__()
        self.played: list[str | None] = []
        self.volumes: list[int] = []

    def ctl(self, *args, check=False, timeout=30.0):
        raise AssertionError("not used directly")

    def playback_state(self):
        return {"status": "playing"}

    def play(self, uri=None, *, check=True):
        self.played.append(uri)

    def set_volume(self, volume, *, check=True):
        self.volumes.append(int(volume))


class ShuffleSoloist(ReachableSoloist):
    """Reachable Soloist with a playlist context and queue/shuffle controls."""

    def __init__(
        self,
        *,
        playlist_id: str | None = "p1",
        track_id: str = "t1",
        shuffle: bool = True,
    ) -> None:
        super().__init__()
        self.playlist_id = playlist_id
        self.track_id = track_id
        self.shuffle = shuffle
        self.shuffles: list[bool] = []
        self.queued: list[str] = []

    def playback_state(self):
        state = {
            "status": "playing",
            "item": {
                "uri": f"spotify:track:{self.track_id}",
                "entity_type": "track",
                "decorations": {
                    "identity": {"name": "One"},
                    "playback": {"duration_ms": 1000},
                },
            },
            "position": {"position_ms": 100, "speed": 1.0},
            "volume": 50,
            "options": {"shuffle": self.shuffle, "repeat": "off"},
        }
        if self.playlist_id:
            state["context"] = {
                "uri": f"spotify:playlist:{self.playlist_id}",
                "entity_type": "playlist",
            }
        return state

    def set_shuffle(self, enabled, *, check=True):
        self.shuffle = bool(enabled)
        self.shuffles.append(bool(enabled))

    def add_to_queue(self, uri, *, check=True):
        self.queued.append(uri)


def _service(tmp_path, manager=None, **kwargs):
    store = kwargs.pop("store", None) or RatingStore(path=tmp_path / "ratings.json")
    kwargs.setdefault("state_path", tmp_path / "ui-state.json")
    kwargs.setdefault("shuffle_path", tmp_path / "shuffle-plan.json")
    kwargs.setdefault("cache_path", tmp_path / "ui-cache.json")
    kwargs.setdefault("cache_ttl", 0.0)
    kwargs.setdefault("artwork_cache", PassThroughArtworkCache())
    # Keep tests independent of a real Soloist binary/daemon on the host.
    kwargs.setdefault("soloist_device", UnreachableSoloist())
    return UIService(
        manager=manager or FakeManager(),
        store=store,
        **kwargs,
    )


def test_playlists_payload_has_summary_and_no_tracks(tmp_path):
    service = _service(tmp_path)
    payload = service.playlists()
    assert payload == {
        "last_playlist_id": "",
        "playlists": [
            {
                "id": "p1",
                "name": "Favourites",
                "uri": "",
                "description": "",
                "owner": "seanc",
                "public": True,
                "snapshot_id": "",
                "image_url": "https://img/p1",
                "track_count": 2,
                "tracks": [],
            }
        ],
    }


def test_playlist_load_remembers_last_playlist_across_services(tmp_path):
    service = _service(tmp_path)
    service.playlist("p1")
    assert service.playlists()["last_playlist_id"] == "p1"

    reopened = _service(tmp_path)
    assert reopened.playlists()["last_playlist_id"] == "p1"


def test_play_playlist_remembers_last_playlist(tmp_path):
    soloist = ReachableSoloist()
    service = _service(tmp_path, soloist_device=soloist)
    service.play_playlist("p000000000000000000000")
    assert service.playlists()["last_playlist_id"] == "p000000000000000000000"


def test_play_track_with_playlist_remembers_last_playlist(tmp_path):
    soloist = ReachableSoloist()
    service = _service(tmp_path, soloist_device=soloist)
    service.play_track(
        "spotify:track:t1",
        playlist_ref="p000000000000000000000",
        position=2,
    )
    assert service.playlists()["last_playlist_id"] == "p000000000000000000000"


def test_playlist_detail_enriches_tracks_with_ratings(tmp_path):
    service = _service(tmp_path)
    service.store.set_rating(
        Track(id="t1", name="One", artists=["A"], uri="spotify:track:t1"), 8
    )
    payload = service.playlist("p1")
    assert payload["playlist"]["id"] == "p1"
    assert payload["playlist"]["track_count"] == 2
    assert [track["id"] for track in payload["tracks"]] == ["t1", "t2"]
    first, second = payload["tracks"]
    assert first["rating"] == 8.0
    assert first["rating_text"] == "8"
    assert first["rating_count"] == 1
    assert second["rating"] is None
    assert second["rating_count"] == 0
    assert second["rating_text"] == ""


def test_search_and_rate_by_track_payload(tmp_path):
    service = _service(tmp_path)
    results = service.search("  one  ", limit=5)
    assert results["query"] == "one"
    assert results["tracks"][0]["id"] == "t1"

    track_payload = results["tracks"][0]
    first = service.rate(9, track=track_payload)
    assert first["rating"] == 9.0
    assert first["count"] == 1
    second = service.rate(7, track=track_payload)
    assert second["rating"] == 8.0
    assert second["count"] == 2

    ratings = service.ratings()
    assert ratings["total"] == 1
    entry = ratings["ratings"][0]
    assert entry["track_id"] == "t1"
    assert entry["rating"] == 8.0
    assert entry["count"] == 2
    assert entry["rating_text"] == "8"


def test_search_blank_query_does_not_hit_api(tmp_path):
    manager = FakeManager()
    service = _service(tmp_path, manager=manager)
    assert service.search("   ") == {"query": "", "tracks": []}
    assert not [call for call in manager.calls if call[0] == "search"]


def test_rate_current_uses_playing_context_metadata(tmp_path):
    manager = FakeManager()
    service = _service(tmp_path, manager=manager)
    result = service.rate(10, current=True)
    assert result["track_id"] == "t1"
    assert result["rating"] == 10.0
    entry = service.store.get("t1")
    assert entry is not None
    metadata = entry.history[-1].metadata
    assert metadata["source"] == "ui"
    assert metadata["current_playing_track_id"] == "t1"
    assert metadata["playlist"]["id"] == "p1"
    assert metadata["playback"]["is_playing"] is True


def test_rate_current_without_playback_errors(tmp_path):
    class IdleManager(FakeManager):
        def now_playing(self):
            return None

    service = _service(tmp_path, manager=IdleManager())
    try:
        service.rate(5, current=True)
    except ValueError as exc:
        assert "nothing is currently playing" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError")


def test_remove_rating(tmp_path):
    service = _service(tmp_path)
    track = Track(id="t1", name="One")
    service.store.set_rating(track, 6)
    assert service.remove_rating("t1") == {"track_id": "t1", "removed": True}
    assert service.remove_rating("t1") == {"track_id": "t1", "removed": False}


def test_play_track_uses_soloist_when_reachable(tmp_path):
    soloist = ReachableSoloist()
    service = _service(tmp_path, soloist_device=soloist)
    result = service.play_track("spotify:track:t1")
    assert result == {
        "uri": "spotify:track:t1",
        "backend": "soloist",
        "device_id": None,
    }
    assert soloist.played == ["spotify:track:t1"]


def test_play_track_falls_back_to_web_api(tmp_path):
    manager = FakeManager()
    service = _service(
        tmp_path,
        manager=manager,
        soloist_device=UnreachableSoloist(),  # type: ignore[arg-type]
    )
    result = service.play_track(
        "spotify:track:t000000000000000000000",
        playlist_ref="p000000000000000000000",
        position=2,
    )
    assert result["backend"] == "web"
    assert result["device_id"] == "dev-soloist"
    assert (
        "play_playlist_track",
        "p000000000000000000000",
        "spotify:track:t000000000000000000000",
        2,
        "dev-soloist",
    ) in manager.calls


def test_set_volume_uses_soloist_and_clamps(tmp_path):
    manager = FakeManager()
    soloist = ReachableSoloist()
    service = _service(tmp_path, manager=manager, soloist_device=soloist)
    assert service.set_volume(42) == {
        "volume": 42,
        "backend": "soloist",
        "device_id": None,
    }
    assert service.set_volume(120)["volume"] == 100
    assert service.set_volume(-5)["volume"] == 0
    assert soloist.volumes == [42, 100, 0]
    assert manager.calls == []


def test_set_volume_falls_back_to_web_api_device(tmp_path):
    manager = FakeManager()
    service = _service(
        tmp_path,
        manager=manager,
        soloist_device=UnreachableSoloist(),  # type: ignore[arg-type]
    )
    result = service.set_volume(55)
    assert result == {
        "volume": 55,
        "backend": "web",
        "device_id": "dev-soloist",
    }
    assert ("set_volume", "dev-soloist", 55) in manager.calls


def test_play_playlist_context_uri(tmp_path):
    soloist = ReachableSoloist()
    service = _service(tmp_path, soloist_device=soloist)
    result = service.play_playlist("p000000000000000000000")
    assert result == {
        "playlist_id": "p000000000000000000000",
        "uri": "spotify:playlist:p000000000000000000000",
        "backend": "soloist",
        "device_id": None,
    }
    assert soloist.played == ["spotify:playlist:p000000000000000000000"]


def test_web_play_selects_active_device_before_idle(tmp_path):
    manager = FakeManager()
    manager.devices_result = [
        {"id": "idle", "name": "Phone", "is_active": False, "is_restricted": False},
        {"id": "busy", "name": "Desktop", "is_active": True, "is_restricted": False},
    ]
    service = _service(
        tmp_path,
        manager=manager,
        soloist_device=UnreachableSoloist(),  # type: ignore[arg-type]
    )
    result = service.play_playlist("p000000000000000000000")
    assert result["device_id"] == "busy"
    assert ("play_context", "busy", "spotify:playlist:p000000000000000000000") in manager.calls


def test_web_play_no_device_explains_soloist_login(tmp_path):
    manager = FakeManager()
    manager.devices_result = []
    service = _service(
        tmp_path,
        manager=manager,
        soloist_device=UnreachableSoloist(),  # type: ignore[arg-type]
    )
    try:
        service.play_playlist("p000000000000000000000")
    except Exception as exc:
        message = str(exc)
        assert "No active Spotify device found" in message
        assert "waiting for login" in message
    else:  # pragma: no cover
        raise AssertionError("expected no-device error")


def test_sync_rewrites_playlist_by_rating(tmp_path):
    manager = FakeManager()
    service = _service(tmp_path, manager=manager)
    service.store.set_rating(manager.playlist_result.tracks[1], 9)
    result = service.sync("p1")
    assert result["changed"] is True
    assert result["rated_count"] == 1
    assert result["unrated_count"] == 1
    assert ("replace_tracks", "p1", ["spotify:track:t2", "spotify:track:t1"]) in manager.calls


def test_now_localises_artwork_and_artwork_command_maps_urls(tmp_path):
    remote = "https://i.scdn.co/image/ab67616d00001e02abc"
    local = "file:///tmp/art.jpg"
    playing = NowPlaying(
        track=Track(
            id="t9",
            name="Nine",
            artists=["A"],
            uri="spotify:track:t9",
            image_url=remote,
        ),
        is_playing=True,
        progress_ms=100,
        volume_percent=50,
    )
    manager = FakeManager()
    manager.now_playing = lambda: playing
    service = _service(
        tmp_path,
        manager=manager,
        artwork_cache=MappingArtworkCache({remote: local}),
    )
    payload = service.now()
    assert payload["now"]["track"]["image_url"] == local
    assert service.artwork([remote, "https://i.scdn.co/image/missing"]) == {
        "artwork": {remote: local, "https://i.scdn.co/image/missing": ""}
    }


def test_cached_playlists_avoid_repeat_api_calls_and_fall_back_on_error(tmp_path):
    class CountingManager(FakeManager):
        def __init__(self):
            super().__init__()
            self.playlist_calls = 0

        def playlists(self):
            self.playlist_calls += 1
            return super().playlists()

    manager = CountingManager()
    service = _service(tmp_path, manager=manager, cache_ttl=3600)
    first = service.playlists()
    service.playlist("p1")
    assert manager.playlist_calls == 1
    # A reopened service (shell tab recreated) serves the disk cache.
    reopened = _service(
        tmp_path,
        manager=CountingManager(),
        cache_ttl=3600,
    )
    assert reopened.playlists()["playlists"] == first["playlists"]
    assert reopened.playlists()["last_playlist_id"] == "p1"
    # Explicit refresh bypasses the fresh cache and hits the API again.
    later = _service(tmp_path, manager=manager, cache_ttl=3600)
    assert later.playlists(refresh=True)["last_playlist_id"] == "p1"
    assert manager.playlist_calls == 2

    class FailingManager(FakeManager):
        def playlists(self):
            raise RuntimeError("quota cooldown")

    fallback = _service(tmp_path, manager=FailingManager(), cache_ttl=3600)
    assert fallback.playlists(refresh=True)["playlists"][0]["id"] == "p1"


def test_cached_playlist_refreshes_ratings_and_falls_back_on_error(tmp_path):
    service = _service(tmp_path, cache_ttl=3600)
    initial = service.playlist("p1")
    assert initial["tracks"][0]["rating"] is None
    service.store.set_rating(
        Track(id="t1", name="One", artists=["A"], uri="spotify:track:t1"), 9
    )

    class FailingManager(FakeManager):
        def playlist(self, ref, fetch_tracks=False):
            raise RuntimeError("quota cooldown")

    reopened = _service(
        tmp_path,
        manager=FailingManager(),
        cache_ttl=3600,
    )
    cached = reopened.playlist("p1")
    assert cached["tracks"][0]["id"] == "t1"
    assert cached["tracks"][0]["rating"] == 9.0
    assert cached["tracks"][1]["rating"] is None


def test_now_includes_track_rating(tmp_path):
    manager = FakeManager()
    service = _service(tmp_path, manager=manager)
    service.store.set_rating(NOW_PLAYING.track, 7)
    payload = service.now()
    assert payload["playing"] is True
    assert payload["now"]["track"]["id"] == "t1"
    assert payload["now"]["track"]["rating"] == 7.0


def test_shuffle_status_and_basic_modes(tmp_path):
    soloist = ShuffleSoloist(shuffle=False)
    service = _service(tmp_path, soloist_device=soloist)
    status = service.shuffle()
    assert status == {
        "mode": "off",
        "playlist_id": "p1",
        "available": True,
        "shuffle": False,
    }
    enabled = service.shuffle("shuffle")
    assert enabled["mode"] == "shuffle"
    assert enabled["shuffle"] is True
    assert soloist.shuffles == [True]
    disabled = service.shuffle("off")
    assert disabled["mode"] == "off"
    assert soloist.shuffles == [True, False]


def test_smart_shuffle_builds_plan_and_queues_next_track(tmp_path):
    soloist = ShuffleSoloist(shuffle=False)
    service = _service(tmp_path, soloist_device=soloist)
    service.store.set_rating(Track(id="t2", name="Two"), 10)
    payload = service.shuffle("smart")
    assert payload["mode"] == MODE_SMART
    assert payload["playlist_id"] == "p1"
    assert payload["order_count"] == 1
    assert payload["remaining"] == 1
    plan = service.shuffle_store.read()
    assert plan.mode == MODE_SMART
    assert [entry["id"] for entry in plan.order] == ["t2"]
    assert soloist.queued == ["spotify:track:t2"]
    assert plan.queued == ["t2"]
    assert plan.cursor == 1


def test_smart_shuffle_with_recommendations_adds_rated_outsider(tmp_path):
    soloist = ShuffleSoloist(shuffle=True)
    service = _service(tmp_path, soloist_device=soloist)
    service.store.set_rating(
        Track(id="t9", name="Rated Outside", uri="spotify:track:t9"), 9
    )
    payload = service.shuffle("smart_recs")
    assert payload["mode"] == "smart_recs"
    assert payload["recommendation_count"] == 1
    plan = service.shuffle_store.read()
    assert [entry["id"] for entry in plan.order] == ["t2", "t9"]
    assert plan.order[1]["recommended"] is True


def test_smart_shuffle_requires_playing_playlist(tmp_path):
    soloist = ShuffleSoloist(playlist_id=None)
    service = _service(tmp_path, soloist_device=soloist)
    with pytest.raises(SpotifyPlaylistError, match="playlist"):
        service.shuffle("smart")


def test_play_playlist_drops_smart_plan(tmp_path):
    soloist = ShuffleSoloist(shuffle=True)
    service = _service(tmp_path, soloist_device=soloist)
    service.shuffle_store.write(
        ShufflePlan(
            mode=MODE_SMART,
            playlist_id="p1",
            order=[
                {
                    "id": "tx",
                    "uri": "spotify:track:tx",
                    "name": "X",
                    "recommended": False,
                }
            ],
        )
    )
    service.play_playlist("p000000000000000000000")
    assert service.shuffle_store.read().mode == MODE_OFF


def test_track_from_payload_accepts_ui_shape():
    track = _track_from_payload(
        {
            "id": "abc",
            "name": "Song",
            "artists": ["A", "B"],
            "album": "LP",
            "uri": "spotify:track:abc",
            "duration_ms": 1234,
            "image_url": "https://img/abc",
            "rating": 8,
            "rating_count": 1,
        }
    )
    assert track == Track(
        id="abc",
        name="Song",
        artists=["A", "B"],
        album="LP",
        uri="spotify:track:abc",
        duration_ms=1234,
        image_url="https://img/abc",
    )


def test_cli_ui_rate_and_ratings_json(tmp_path, capsys):
    db = tmp_path / "ratings.json"
    track = {
        "id": "t1",
        "name": "One",
        "artists": ["A"],
        "album": "Album",
        "uri": "spotify:track:t1",
        "duration_ms": 1000,
    }
    code = cli.main(
        [
            "--no-log-file",
            "ui",
            "--db",
            str(db),
            "rate",
            "8",
            "--track-json",
            json.dumps(track),
        ]
    )
    assert code == 0
    rated = json.loads(capsys.readouterr().out)
    assert rated["rating"] == 8.0
    assert rated["track"]["id"] == "t1"

    code = cli.main(["--no-log-file", "ui", "--db", str(db), "ratings"])
    assert code == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["total"] == 1
    assert listed["ratings"][0]["track_id"] == "t1"


def test_cli_ui_rate_requires_track(capsys):
    code = cli.main(["--no-log-file", "ui", "rate", "8"])
    assert code == 1
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert "--track-json" in captured.err


class TopTracksManager(FakeManager):
    def __init__(self) -> None:
        super().__init__()
        self.playlist_calls = 0
        self.top_track_calls = 0
        self.fail_playlists = False
        outer = self

        class _Client:
            def current_user_top_tracks(self, limit=50, time_range="medium_term"):
                outer.top_track_calls += 1
                return {
                    "items": [
                        {
                            "id": "t9",
                            "type": "track",
                            "name": "Top Nine",
                            "uri": "spotify:track:t9",
                        }
                    ]
                }

        self.client = _Client()

    def playlist(self, ref, fetch_tracks=False):
        self.playlist_calls += 1
        if self.fail_playlists:
            raise RuntimeError("must read cached playlist")
        return super().playlist(ref, fetch_tracks)


def test_smart_shuffle_uses_cached_playlist_and_top_tracks(tmp_path):
    manager = TopTracksManager()
    soloist = ShuffleSoloist(shuffle=False)
    service = _service(
        tmp_path,
        manager=manager,
        soloist_device=soloist,
        cache_ttl=3600,
        top_tracks_ttl=3600,
    )
    seeded = service.playlist("p1")
    assert [track["id"] for track in seeded["tracks"]] == ["t1", "t2"]
    assert manager.playlist_calls == 1

    manager.fail_playlists = True
    first = service.shuffle("smart_recs")
    assert first["mode"] == "smart_recs"
    assert first["recommendation_count"] == 1
    assert manager.playlist_calls == 1
    assert manager.top_track_calls == 1

    second = service.shuffle("smart_recs")
    assert second["mode"] == "smart_recs"
    assert manager.playlist_calls == 1
    assert manager.top_track_calls == 1


def test_sync_updates_cached_playlist_order(tmp_path):
    class CountingManager(FakeManager):
        def __init__(self) -> None:
            super().__init__()
            self.playlist_calls = 0

        def playlist(self, ref, fetch_tracks=False):
            self.playlist_calls += 1
            return super().playlist(ref, fetch_tracks)

    manager = CountingManager()
    service = _service(tmp_path, manager=manager, cache_ttl=3600)
    first = service.playlist("p1")
    assert [track["id"] for track in first["tracks"]] == ["t1", "t2"]
    assert manager.playlist_calls == 1

    service.store.set_rating(
        Track(id="t2", name="Two", artists=["B"], uri="spotify:track:t2"), 9
    )
    result = service.sync("p1")
    assert result["changed"] is True

    cached = service.playlist("p1")
    assert [track["id"] for track in cached["tracks"]] == ["t2", "t1"]
    assert cached["tracks"][0]["rating"] == 9.0
    assert manager.playlist_calls == 1
