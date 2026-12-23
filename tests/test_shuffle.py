"""Offline tests for the smart-shuffle plan and coordinator."""

from __future__ import annotations

import random
import time
from pathlib import Path

import pytest

from spotify_playlist_manager.models import NowPlaying, PlaybackContext, Track
from spotify_playlist_manager.ratings import Rating, RatingEvent
from spotify_playlist_manager.shuffle import (
    MODE_OFF,
    MODE_SHUFFLE,
    MODE_SMART,
    MODE_SMART_RECS,
    ShuffleCoordinator,
    ShufflePlan,
    ShufflePlanStore,
    build_smart_order,
    collect_recommendations,
    normalize_mode,
    rating_weight,
    weighted_shuffle,
)


def _track(track_id: str, name: str = "") -> Track:
    return Track(
        id=track_id,
        name=name or track_id,
        uri=f"spotify:track:{track_id}",
    )


def _now(
    track_id: str,
    *,
    playlist_id: str = "pl1",
    shuffle: bool = True,
) -> NowPlaying:
    return NowPlaying(
        track=_track(track_id),
        is_playing=True,
        shuffle=shuffle,
        context=PlaybackContext(
            type="playlist",
            uri=f"spotify:playlist:{playlist_id}",
        ),
    )


def test_normalize_mode_accepts_aliases() -> None:
    assert normalize_mode("off") == MODE_OFF
    assert normalize_mode("on") == MODE_SHUFFLE
    assert normalize_mode("normal") == MODE_SHUFFLE
    assert normalize_mode("smart") == MODE_SMART
    assert normalize_mode("smart+") == MODE_SMART_RECS
    assert normalize_mode("smart recommendations") == MODE_SMART_RECS
    with pytest.raises(ValueError):
        normalize_mode("bogus")


def test_rating_weight_prefers_higher_ratings() -> None:
    assert rating_weight(None) == 1.0
    assert rating_weight(10) > rating_weight(7) > rating_weight(1)
    assert rating_weight(0) < rating_weight(None)
    assert rating_weight("bad") == 1.0


def test_weighted_shuffle_is_a_permutation_using_supplied_rng() -> None:
    tracks = [_track(f"t{i}") for i in range(6)]
    tracks.append(_track("t0"))  # duplicate list entries stay distinct
    ratings = {"t0": 10.0, "t1": 1.0}
    order = weighted_shuffle(tracks, ratings, rng=random.Random(42))
    assert sorted(t.id for t in order) == sorted(t.id for t in tracks)
    assert len(order) == len(tracks)


def test_build_smart_order_excludes_current_and_mixes_recommendations() -> None:
    tracks = [_track(f"t{i}") for i in range(1, 18)]  # 17 playlist tracks
    recs = [
        _track("t1"),  # already in playlist -> dropped
        _track("r1"),
        _track("r2"),
    ]
    order = build_smart_order(
        tracks,
        {"t2": 10.0, "t3": 1.0},
        current_track_id="t1",
        recommendations=recs,
        rec_every=4,
        rng=random.Random(7),
    )
    ids = [entry["id"] for entry in order]
    assert "t1" not in ids
    assert set(ids) == {f"t{i}" for i in range(2, 18)} | {"r1", "r2"}
    assert [e["id"] for e in order if e["recommended"]] == ["r1", "r2"]
    # Recommendations appear after playlist entries, not all lumped at the end.
    rec_positions = [i for i, e in enumerate(order) if e["recommended"]]
    assert rec_positions[0] == 4
    assert rec_positions[1] == 9


def test_build_smart_order_adds_one_recommendation_for_short_playlists() -> None:
    order = build_smart_order(
        [_track("t1"), _track("t2")],
        {},
        current_track_id="t1",
        recommendations=[_track("r1")],
        rec_every=8,
        rng=random.Random(1),
    )
    assert [entry["id"] for entry in order] == ["t2", "r1"]
    assert order[1]["recommended"] is True


def test_plan_round_trip_and_store(tmp_path: Path) -> None:
    store = ShufflePlanStore(path=tmp_path / "shuffle-plan.json")
    plan = ShufflePlan(
        mode=MODE_SMART,
        playlist_id="pl1",
        order=[{"id": "t1", "uri": "spotify:track:t1", "name": "One", "recommended": False}],
        cursor=1,
        queued=["t1"],
        current_id="t0",
    )
    store.write(plan)
    loaded = store.read()
    assert loaded.mode == MODE_SMART
    assert loaded.playlist_id == "pl1"
    assert loaded.order == plan.order
    assert loaded.cursor == 1
    assert loaded.queued == ["t1"]
    assert loaded.current_id == "t0"
    assert loaded.updated_at
    assert loaded.remaining == 1

    # Corrupt data should degrade to an empty off plan, not raise.
    store.path.write_text("{not json", encoding="utf-8")
    assert store.read().mode == MODE_OFF


class FakeSoloist:
    def __init__(self) -> None:
        self.added: list[str] = []
        self.fail_next = False

    def add_to_queue(self, uri: str) -> None:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("boom")
        self.added.append(uri)


def test_coordinator_keeps_one_track_queued_ahead(tmp_path: Path) -> None:
    store = ShufflePlanStore(path=tmp_path / "plan.json")
    device = FakeSoloist()
    plan = ShufflePlan(
        mode=MODE_SMART,
        playlist_id="pl1",
        order=[
            {"id": "t1", "uri": "spotify:track:t1", "name": "1", "recommended": False},
            {"id": "t2", "uri": "spotify:track:t2", "name": "2", "recommended": False},
            {"id": "t3", "uri": "spotify:track:t3", "name": "3", "recommended": False},
        ],
        current_id="t0",
    )
    store.write(plan)
    coordinator = ShuffleCoordinator(device, store)

    coordinator.tick(_now("t0"))
    assert device.added == ["spotify:track:t1"]
    saved = store.read()
    assert saved.cursor == 1
    assert saved.queued == ["t1"]

    # Same track again: lookahead is already filled, no duplicate enqueue.
    coordinator.tick(_now("t0"))
    assert device.added == ["spotify:track:t1"]

    # Next queued track starts playing -> pop it and enqueue the following one.
    coordinator.tick(_now("t1"))
    assert device.added == ["spotify:track:t1", "spotify:track:t2"]
    saved = store.read()
    assert saved.cursor == 2
    assert saved.queued == ["t2"]

    # Playlist context change deactivates the plan.
    coordinator.tick(_now("t1", playlist_id="pl2"))
    assert store.read().mode == MODE_OFF
    assert store.read().order == []


def test_coordinator_deactivates_when_shuffle_is_disabled(tmp_path: Path) -> None:
    store = ShufflePlanStore(path=tmp_path / "plan.json")
    store.write(
        ShufflePlan(
            mode=MODE_SMART,
            playlist_id="pl1",
            order=[{"id": "t1", "uri": "spotify:track:t1", "name": "1", "recommended": False}],
            current_id="t0",
        )
    )
    device = FakeSoloist()
    ShuffleCoordinator(device, store).tick(_now("t0", shuffle=False))
    assert device.added == []
    assert store.read().mode == MODE_OFF


def test_coordinator_ignores_stale_shuffle_flag_during_grace(tmp_path: Path) -> None:
    store = ShufflePlanStore(path=tmp_path / "plan.json")
    store.write(
        ShufflePlan(
            mode=MODE_SMART,
            playlist_id="pl1",
            order=[{"id": "t1", "uri": "spotify:track:t1", "name": "1", "recommended": False}],
            current_id="t0",
            created_at=time.time(),
        )
    )
    device = FakeSoloist()
    ShuffleCoordinator(device, store).tick(_now("t0", shuffle=False))
    assert device.added == ["spotify:track:t1"]
    assert store.read().mode == MODE_SMART


def test_coordinator_waits_after_enqueue_failure(tmp_path: Path) -> None:
    store = ShufflePlanStore(path=tmp_path / "plan.json")
    store.write(
        ShufflePlan(
            mode=MODE_SMART,
            playlist_id="pl1",
            order=[{"id": "t1", "uri": "spotify:track:t1", "name": "1", "recommended": False}],
            current_id="t0",
        )
    )
    device = FakeSoloist()
    device.fail_next = True
    coordinator = ShuffleCoordinator(device, store)
    coordinator.tick(_now("t0"))
    saved = store.read()
    assert saved.cursor == 0
    assert saved.queued == []
    # Next tick retries successfully.
    coordinator.tick(_now("t0"))
    assert device.added == ["spotify:track:t1"]
    assert store.read().cursor == 1


class FakeClient:
    def __init__(self, items=None, error: Exception | None = None) -> None:
        self.items = items or []
        self.error = error

    def current_user_top_tracks(self, limit=50, time_range="medium_term"):
        if self.error is not None:
            raise self.error
        return {"items": self.items}


class FakeManager:
    def __init__(self, client: FakeClient) -> None:
        self.client = client


class FakeRatingStore:
    def __init__(self, entries: list[Rating]) -> None:
        self.entries = entries

    def all_ratings(self, limit=None):
        return self.entries[:limit] if limit is not None else list(self.entries)


def _rating(track_id: str, score: float) -> Rating:
    return Rating(
        track_id=track_id,
        name=f"Rated {track_id}",
        artists=["Artist"],
        uri=f"spotify:track:{track_id}",
        history=[RatingEvent(rating=int(score), rated_at="2026-12-20T00:00:00+00:00")],
    )


def test_collect_recommendations_mixes_top_tracks_and_high_ratings() -> None:
    top_items = [
        {"id": "top1", "type": "track", "name": "Top 1", "uri": "spotify:track:top1"},
        {"id": "inplaylist", "type": "track", "name": "In Playlist", "uri": "spotify:track:inplaylist"},
    ]
    store = FakeRatingStore(
        [
            _rating("high", 9),
            _rating("low", 5),
            _rating("top1", 10),  # already recommended as a top track
        ]
    )
    manager = FakeManager(FakeClient(top_items))
    recs = collect_recommendations(
        manager, store, exclude_ids={"inplaylist"}, limit=5
    )
    assert [t.id for t in recs] == ["top1", "high"]
    assert recs[0].uri == "spotify:track:top1"


def test_collect_recommendations_falls_back_when_top_tracks_fail() -> None:
    store = FakeRatingStore([_rating("high", 9), _rating("low", 4)])
    manager = FakeManager(FakeClient(error=RuntimeError("api down")))
    recs = collect_recommendations(manager, store, exclude_ids=set(), limit=5)
    assert [t.id for t in recs] == ["high"]
