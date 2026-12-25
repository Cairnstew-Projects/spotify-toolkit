"""Unit tests for the cached Web API library service."""

from __future__ import annotations

from spotify_playlist_manager.library import LibraryService
from spotify_playlist_manager.models import Playlist, Track


def _track(track_id: str, name: str | None = None) -> Track:
    return Track(
        id=track_id,
        name=name or f"Track {track_id}",
        artists=["Artist"],
        album="Album",
        uri=f"spotify:track:{track_id}",
        duration_ms=1000,
        image_url=f"https://img/{track_id}",
    )


def _playlist(playlist_id: str = "p1") -> Playlist:
    return Playlist(
        id=playlist_id,
        name="Favourites",
        owner="seanc",
        image_url="https://img/p1",
        track_count=2,
        tracks=[_track("t1"), _track("t2")],
    )


class FakeClient:
    def __init__(self, items=None, error: Exception | None = None) -> None:
        self.items = list(items or [])
        self.error = error
        self.calls: list[tuple] = []

    def current_user_top_tracks(self, limit=50, time_range="medium_term"):
        self.calls.append((limit, time_range))
        if self.error is not None:
            raise self.error
        return {"items": list(self.items)}


class FakeManager:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple] = []
        self.client = FakeClient()
        self.playlists_result = [Playlist(id="p1", name="Favourites")]
        self.playlist_result = _playlist()
        self.search_result = [_track("s1")]

    def _maybe_fail(self) -> None:
        if self.error is not None:
            raise self.error

    def playlists(self):
        self.calls.append(("playlists",))
        self._maybe_fail()
        return list(self.playlists_result)

    def playlist(self, ref, fetch_tracks=False):
        self.calls.append(("playlist", ref, fetch_tracks))
        self._maybe_fail()
        return self.playlist_result

    def search(self, query, limit=10):
        self.calls.append(("search", query, limit))
        self._maybe_fail()
        return list(self.search_result)


def test_playlists_cached_across_instances_and_refresh_bypasses(tmp_path):
    manager = FakeManager()
    cache_path = tmp_path / "ui-cache.json"
    service = LibraryService(manager, cache_path=cache_path, cache_ttl=3600)
    first = service.playlists()
    assert first.source == "api"
    assert [item.id for item in first.value] == ["p1"]

    hit = service.playlists()
    assert hit.source == "cache"
    assert [item.id for item in hit.value] == ["p1"]

    reopened_manager = FakeManager()
    reopened = LibraryService(
        reopened_manager, cache_path=cache_path, cache_ttl=3600
    )
    cached = reopened.playlists()
    assert cached.source == "cache"
    assert [item.id for item in cached.value] == ["p1"]
    assert reopened_manager.calls == []

    refreshed = reopened.playlists(refresh=True)
    assert refreshed.source == "api"
    assert ("playlists",) in reopened_manager.calls


def test_playlists_fall_back_to_stale_cache_on_error(tmp_path):
    cache_path = tmp_path / "ui-cache.json"
    seed = LibraryService(FakeManager(), cache_path=cache_path, cache_ttl=0)
    seed.playlists()

    failing = LibraryService(
        FakeManager(error=RuntimeError("quota cooldown")),
        cache_path=cache_path,
        cache_ttl=3600,
    )
    stale = failing.playlists(refresh=True)
    assert stale.source == "stale"
    assert stale.error_type == "RuntimeError"
    assert "quota cooldown" in stale.error
    assert [item.id for item in stale.value] == ["p1"]


def test_playlist_round_trips_tracks_and_falls_back_to_stale(tmp_path):
    cache_path = tmp_path / "ui-cache.json"
    manager = FakeManager()
    service = LibraryService(manager, cache_path=cache_path, cache_ttl=3600)
    first = service.playlist("p1")
    assert first.source == "api"
    assert [track.id for track in first.value.tracks] == ["t1", "t2"]
    assert first.value.tracks[0].image_url == "https://img/t1"

    cached = LibraryService(
        FakeManager(), cache_path=cache_path, cache_ttl=3600
    ).playlist("spotify:playlist:p1")
    assert cached.source == "cache"
    assert cached.value.name == "Favourites"
    assert [track.id for track in cached.value.tracks] == ["t1", "t2"]
    assert cached.value.track_count == 2

    stale = LibraryService(
        FakeManager(error=RuntimeError("rate limited")),
        cache_path=cache_path,
        cache_ttl=3600,
    ).playlist("p1", refresh=True)
    assert stale.source == "stale"
    assert [track.id for track in stale.value.tracks] == ["t1", "t2"]


def test_top_tracks_cached_sliced_and_refreshable(tmp_path):
    cache_path = tmp_path / "ui-cache.json"
    items = [
        {"id": "top1", "type": "track", "name": "Top 1", "uri": "spotify:track:top1"},
        {"id": "top2", "type": "track", "name": "Top 2", "uri": "spotify:track:top2"},
        {"id": "top3", "type": "track", "name": "Top 3", "uri": "spotify:track:top3"},
    ]
    manager = FakeManager()
    manager.client = FakeClient(items)
    service = LibraryService(
        manager,
        cache_path=cache_path,
        top_tracks_ttl=3600,
    )
    first = service.top_tracks(limit=2)
    assert first.source == "api"
    assert [track.id for track in first.value] == ["top1", "top2"]
    assert manager.client.calls == [(50, "medium_term")]

    cached = service.top_tracks(limit=3)
    assert cached.source == "cache"
    assert [track.id for track in cached.value] == ["top1", "top2", "top3"]
    assert manager.client.calls == [(50, "medium_term")]

    reopened_manager = FakeManager()
    reopened = LibraryService(
        reopened_manager,
        cache_path=cache_path,
        top_tracks_ttl=3600,
    )
    assert reopened.top_tracks(limit=1).source == "cache"
    assert reopened_manager.client.calls == []

    refreshed = reopened.top_tracks(limit=1, refresh=True)
    assert refreshed.source == "api"
    assert reopened_manager.client.calls == [(50, "medium_term")]


def test_top_tracks_falls_back_to_stale_and_raises_without_cache(tmp_path):
    cache_path = tmp_path / "ui-cache.json"
    items = [
        {"id": "top1", "type": "track", "name": "Top 1", "uri": "spotify:track:top1"},
    ]
    seed_manager = FakeManager()
    seed_manager.client = FakeClient(items)
    LibraryService(
        seed_manager, cache_path=cache_path, top_tracks_ttl=0
    ).top_tracks(limit=5)

    failing = FakeManager()
    failing.client = FakeClient(error=RuntimeError("quota cooldown"))
    stale = LibraryService(
        failing, cache_path=cache_path, top_tracks_ttl=3600
    ).top_tracks(limit=5, refresh=True)
    assert stale.source == "stale"
    assert [track.id for track in stale.value] == ["top1"]

    empty_manager = FakeManager()
    empty_manager.client = FakeClient(error=RuntimeError("quota cooldown"))
    empty = LibraryService(
        empty_manager,
        cache_path=tmp_path / "empty-cache.json",
        top_tracks_ttl=60,
    )
    try:
        empty.top_tracks(limit=5)
    except RuntimeError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected top_tracks failure without cache")


def test_search_cache_is_optional_and_blank_queries_do_not_hit_api(tmp_path):
    manager = FakeManager()
    service = LibraryService(
        manager,
        cache_path=tmp_path / "ui-cache.json",
        search_ttl=300,
    )
    first = service.search("instant crush", limit=5)
    assert first.source == "api"
    assert [track.id for track in first.value] == ["s1"]
    second = service.search("instant crush", limit=5)
    assert second.source == "cache"
    assert [track.id for track in second.value] == ["s1"]
    refreshed = service.search("instant crush", limit=5, refresh=True)
    assert refreshed.source == "api"
    assert [call for call in manager.calls if call[0] == "search"] == [
        ("search", "instant crush", 5),
        ("search", "instant crush", 5),
    ]
    blank = service.search("   ", limit=5)
    assert blank.value == []
    assert len([call for call in manager.calls if call[0] == "search"]) == 2

    uncached_manager = FakeManager()
    uncached = LibraryService(
        uncached_manager,
        cache_path=tmp_path / "no-search-cache.json",
        search_ttl=0,
    )
    uncached.search("a", limit=5)
    uncached.search("a", limit=5)
    assert len([call for call in uncached_manager.calls if call[0] == "search"]) == 2


def test_update_and_invalidate_playlist_cache(tmp_path):
    cache_path = tmp_path / "ui-cache.json"
    service = LibraryService(
        FakeManager(), cache_path=cache_path, cache_ttl=3600
    )
    service.playlist("p1")

    updated = service.update_playlist_tracks(
        "p1", [_track("t2"), _track("t1")]
    )
    assert updated is True
    cached = service.playlist("p1")
    assert cached.source == "cache"
    assert [track.id for track in cached.value.tracks] == ["t2", "t1"]
    assert cached.value.name == "Favourites"
    assert cached.value.track_count == 2

    assert service.invalidate_playlist("p1") is True
    assert service.invalidate_playlist("p1") is False
    assert service.cache.lookup("playlist:p1")[0] is None


def test_invalidate_playlists_drops_only_the_list_cache(tmp_path):
    cache_path = tmp_path / "ui-cache.json"
    service = LibraryService(
        FakeManager(), cache_path=cache_path, cache_ttl=3600
    )
    service.playlists()
    service.playlist("p1")
    assert service.invalidate_playlists() is True
    assert service.invalidate_playlists() is False
    assert service.cache.lookup("playlists")[0] is None
    assert service.cache.lookup("playlist:p1")[0] is not None
    assert service.playlists().source == "api"
