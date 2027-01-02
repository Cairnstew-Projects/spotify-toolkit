"""Offline tests for the JSON song-rating database."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from spotify_playlist_manager.models import Track
from spotify_playlist_manager.ratings import RatingStore, apply_ratings

TRACK = Track(
    id="4uLU6hMCjMI75M1A2tKUQC",
    name="Instant Crush",
    artists=["Daft Punk"],
    album="Random Access Memories",
    uri="spotify:track:4uLU6hMCjMI75M1A2tKUQC",
)


def test_set_and_reload_rating_uses_clean_json_schema(tmp_path: Path) -> None:
    path = tmp_path / "ratings.json"
    store = RatingStore(path)
    saved = store.set_rating(TRACK, 9)

    assert saved.rating == 9
    assert saved.rated_at
    assert saved.count == 1
    document = json.loads(path.read_text())
    assert document["version"] == 2
    entry = document["ratings"][TRACK.id]
    assert entry["name"] == "Instant Crush"
    assert entry["artists"] == ["Daft Punk"]
    assert entry["rating"] == 9
    assert entry["history"][0]["rating"] == 9
    assert "track_id" not in entry

    reloaded = RatingStore(path)
    loaded = reloaded.get(TRACK.id)
    assert loaded is not None
    assert loaded.rating == 9
    assert loaded.album == "Random Access Memories"
    assert reloaded.get_rating(TRACK.id) == 9


def test_rating_again_records_history_and_averages(tmp_path: Path) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    first = store.set_rating(TRACK, 3)
    second = store.set_rating(TRACK, 8)

    assert second.count == 2
    assert [event.rating for event in second.history] == [3, 8]
    assert second.rating == 5.5
    assert second.average == 5.5
    assert second.rated_at == first.rated_at
    assert second.updated_at >= first.updated_at

    reloaded = RatingStore(tmp_path / "ratings.json").get(TRACK.id)
    assert reloaded is not None
    assert [event.rating for event in reloaded.history] == [3, 8]
    assert reloaded.rating == 5.5


def test_rating_metadata_is_recorded_and_reloaded(tmp_path: Path) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    metadata = {
        "previous_track_id": "prev-track",
        "previous_track_ids": ["prev-track", "older-track"],
        "playback": {"device_name": "Kitchen", "progress_ms": 1234},
        "playlist": {"id": "pl1", "name": "Mix"},
        "selected_from_playlist": True,
    }
    saved = store.set_rating(TRACK, 8, metadata=metadata, source="webapp")
    event = saved.history[0]
    assert event.metadata["previous_track_ids"] == ["prev-track", "older-track"]
    assert event.metadata["playback"]["device_name"] == "Kitchen"
    assert event.metadata["source"] == "webapp"
    assert event.metadata["rated_at_epoch"] > 0

    reloaded = RatingStore(tmp_path / "ratings.json").get(TRACK.id)
    assert reloaded is not None
    assert reloaded.history[0].metadata == event.metadata


def test_track_duration_is_stored(tmp_path: Path) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    long_track = Track(
        id="x" * 22,
        name="Long",
        artists=["Artist"],
        album="Album",
        uri="spotify:track:" + "x" * 22,
        duration_ms=337000,
    )
    store.set_rating(long_track, 7)
    reloaded = RatingStore(tmp_path / "ratings.json").get(long_track.id)
    assert reloaded is not None
    assert reloaded.duration_ms == 337000


def test_v1_entry_migrates_to_history(tmp_path: Path) -> None:
    path = tmp_path / "ratings.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "ratings": {
                    TRACK.id: {
                        "name": "Instant Crush",
                        "artists": ["Daft Punk"],
                        "rating": 8,
                        "rated_at": "2026-01-01T00:00:00+00:00",
                        "updated_at": "2026-01-01T00:00:00+00:00",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    store = RatingStore(path)
    loaded = store.get(TRACK.id)
    assert loaded is not None
    assert loaded.rating == 8
    assert loaded.count == 1
    assert loaded.rated_at == "2026-01-01T00:00:00+00:00"


def test_set_rating_accepts_spotify_dict(tmp_path: Path) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    payload = {
        "type": "track",
        "id": TRACK.id,
        "name": "Instant Crush",
        "artists": [{"name": "Daft Punk"}],
        "album": {"name": "Random Access Memories"},
        "uri": TRACK.uri,
    }
    saved = store.set_rating(payload, 10)
    assert saved.name == "Instant Crush"
    assert saved.artists == ["Daft Punk"]


@pytest.mark.parametrize("bad", [0, 11, -1, True, 8.5, "ten", None])
def test_invalid_ratings_are_rejected(tmp_path: Path, bad) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    with pytest.raises(ValueError):
        store.set_rating(TRACK, bad)
    assert len(store) == 0


def test_track_without_id_is_rejected(tmp_path: Path) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    with pytest.raises(ValueError):
        store.set_rating(Track(id="", name="Unknown"), 5)


def test_remove_and_list_recent(tmp_path: Path) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    other = Track(id="secondTrack12345678901", name="Other")
    store.set_rating(TRACK, 4)
    store.set_rating(other, 7)

    assert len(store.all_ratings()) == 2
    assert store.remove(TRACK.id) is True
    assert store.remove(TRACK.id) is False
    assert store.get(TRACK.id) is None
    assert [r.track_id for r in store.all_ratings()] == [other.id]


def test_ratings_for_tracks_filters_to_playlist_members(tmp_path: Path) -> None:
    store = RatingStore(tmp_path / "ratings.json")
    a = Track(id="a" * 22, name="A")
    b = Track(id="b" * 22, name="B")
    store.set_rating(a, 8)
    store.set_rating(b, 4)

    assert [r.track_id for r in store.ratings_for_tracks([a.id])] == [a.id]
    assert store.ratings_for_tracks([]) == []
    assert {r.track_id for r in store.ratings_for_tracks([a.id, b.id])} == {
        a.id,
        b.id,
    }


def test_corrupt_file_recovers_as_empty(tmp_path: Path) -> None:
    path = tmp_path / "ratings.json"
    path.write_text("{not json", encoding="utf-8")
    store = RatingStore(path)
    assert len(store) == 0
    store.set_rating(TRACK, 6)
    assert json.loads(path.read_text())["ratings"][TRACK.id]["rating"] == 6


def test_invalid_entries_are_skipped_on_load(tmp_path: Path) -> None:
    path = tmp_path / "ratings.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "ratings": {
                    "good": {"name": "Good", "rating": 7},
                    "bad": {"name": "Bad", "rating": 99},
                    "wrong": "not a dict",
                },
            }
        ),
        encoding="utf-8",
    )
    store = RatingStore(path)
    assert [r.track_id for r in store.all_ratings()] == ["good"]


def test_default_path_uses_xdg_data_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SPM_RATINGS_DB", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store = RatingStore()
    assert store.path == (
        tmp_path / "data" / "spotify-playlist-manager" / "ratings.json"
    )


def test_env_override_and_private_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "custom" / "ratings.json"
    monkeypatch.setenv("SPM_RATINGS_DB", str(path))
    store = RatingStore()
    assert store.path == path
    store.set_rating(TRACK, 5)
    assert path.stat().st_mode & 0o777 == 0o600


def _track(track_id: str) -> Track:
    return Track(id=track_id, name=track_id, uri=f"spotify:track:{track_id}")


class TestApplyRatings:
    def test_sorts_best_to_worst_unrated_last_stable(
        self, tmp_path: Path
    ) -> None:
        store = RatingStore(tmp_path / "ratings.json")
        a, b, c, d = _track("a"), _track("b"), _track("c"), _track("d")
        store.set_rating(a, 5)
        store.set_rating(b, 9)
        store.set_rating(d, 9)

        manager = MagicMock()
        manager.tracks.return_value = [a, b, c, d]
        result = apply_ratings(manager, store, "pl1")

        assert [t.id for t in result.ordered] == ["b", "d", "a", "c"]
        assert result.rated_count == 3
        assert result.unrated_count == 1
        assert result.changed is True
        manager.replace_tracks.assert_called_once_with(
            "pl1",
            ["spotify:track:b", "spotify:track:d", "spotify:track:a", "spotify:track:c"],
        )

    def test_uses_average_rating_for_order(self, tmp_path: Path) -> None:
        store = RatingStore(tmp_path / "ratings.json")
        a, b = _track("a"), _track("b")
        store.set_rating(a, 10)
        store.set_rating(a, 4)  # average 7
        store.set_rating(b, 8)
        manager = MagicMock()
        manager.tracks.return_value = [a, b]

        result = apply_ratings(manager, store, "pl1")
        assert [t.id for t in result.ordered] == ["b", "a"]

    def test_dry_run_does_not_write(self, tmp_path: Path) -> None:
        store = RatingStore(tmp_path / "ratings.json")
        a, b = _track("a"), _track("b")
        store.set_rating(b, 10)
        manager = MagicMock()
        manager.tracks.return_value = [a, b]

        result = apply_ratings(manager, store, "pl1", dry_run=True)
        assert result.changed is True
        assert [t.id for t in result.ordered] == ["b", "a"]
        manager.replace_tracks.assert_not_called()

    def test_no_ratings_means_no_write(self, tmp_path: Path) -> None:
        store = RatingStore(tmp_path / "ratings.json")
        manager = MagicMock()
        manager.tracks.return_value = [_track("a"), _track("b")]
        result = apply_ratings(manager, store, "pl1")
        assert result.changed is False
        assert result.rated_count == 0
        manager.replace_tracks.assert_not_called()

    def test_already_ordered_means_no_write(self, tmp_path: Path) -> None:
        store = RatingStore(tmp_path / "ratings.json")
        a, b = _track("a"), _track("b")
        store.set_rating(a, 9)
        store.set_rating(b, 3)
        manager = MagicMock()
        manager.tracks.return_value = [a, b]
        result = apply_ratings(manager, store, "pl1")
        assert result.changed is False
        manager.replace_tracks.assert_not_called()


def test_store_sees_and_preserves_ratings_written_by_other_instances(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ratings.json"
    first = RatingStore(path)
    long_lived = RatingStore(path)

    first.set_rating(TRACK, 8)
    assert long_lived.get_rating(TRACK.id) == 8
    assert [entry.track_id for entry in long_lived.all_ratings()] == [TRACK.id]

    other = Track(id="secondTrack12345678901", name="Other")
    long_lived.set_rating(other, 9)
    reloaded = RatingStore(path)
    assert reloaded.get_rating(TRACK.id) == 8
    assert reloaded.get_rating(other.id) == 9


def test_store_merges_history_and_removals_across_instances(tmp_path: Path) -> None:
    path = tmp_path / "ratings.json"
    desktop = RatingStore(path)
    webapp = RatingStore(path)

    desktop.set_rating(TRACK, 3)
    desktop.set_rating(TRACK, 9)
    webapp.set_rating(TRACK, 6)

    reloaded = RatingStore(path)
    entry = reloaded.get(TRACK.id)
    assert entry is not None
    assert [event.rating for event in entry.history] == [3, 9, 6]

    other = Track(id="secondTrack12345678901", name="Other")
    desktop.set_rating(other, 7)
    assert webapp.remove(TRACK.id) is True
    final = RatingStore(path)
    assert final.get(TRACK.id) is None
    assert final.get_rating(other.id) == 7


def test_store_creates_private_parent_and_lock_file(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "ratings.json"
    RatingStore(path).set_rating(TRACK, 5)
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    assert (path.parent / "ratings.json.lock").stat().st_mode & 0o777 == 0o600
