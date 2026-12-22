"""In-memory stand-in for ``spotipy.Spotify`` used by the offline feature tour.

It implements just the Web API methods the library calls, against plain
Python dicts — no network, no credentials, no state outside the instance.
Useful for demos, notebooks, and tests.

    from spotify_playlist_manager import PlaylistManager
    from fake_spotify import FakeSpotify

    mgr = PlaylistManager(FakeSpotify())
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

# Real Spotify ids are 22 base62 characters; the reference validators enforce
# that for bare ids, so the fixtures use full-length ones.
TRACK_INSTANT = "4uLU6hMCjMI75M1A2tKUQC"
TRACK_HBFS = "5W3cjX2J3tjhG8zb6u0qHn"
TRACK_MIDNIGHT = "0DiWol3AO6WpXZgp0goxAV"
TRACK_DIGITAL = "1pKYYY0dkg23sQQXi0Q5zN"
TRACK_ONE_MORE = "4zu9wo2FXoBSsKjO6tRB3R"

PLAYLIST_ROAD = "37i9dQZF1DXcBWIGoYBM5M"
PLAYLIST_LIKED = "37i9dQZF1DX0XUsuxWHRQd"


def _track(
    track_id: str,
    name: str,
    artist: str,
    album: str = "Discovery",
    duration_ms: int = 180_000,
) -> dict[str, Any]:
    return {
        "type": "track",
        "id": track_id,
        "name": name,
        "artists": [{"name": artist}],
        "album": {"name": album},
        "uri": f"spotify:track:{track_id}",
        "duration_ms": duration_ms,
    }


def _track_id_from_uri(ref: str) -> str:
    return ref.split(":")[-1]


class FakeSpotify:
    """Minimal in-memory Spotify Web API client."""

    def __init__(self) -> None:
        self._counter = 0
        self._catalog: dict[str, dict[str, Any]] = {
            TRACK_INSTANT: _track(TRACK_INSTANT, "Instant Crush", "Daft Punk"),
            TRACK_HBFS: _track(TRACK_HBFS, "Harder, Better, Faster, Stronger", "Daft Punk"),
            TRACK_MIDNIGHT: _track(TRACK_MIDNIGHT, "Midnight City", "M83", "Hurry Up, We're Dreaming"),
            TRACK_DIGITAL: _track(TRACK_DIGITAL, "Digital Love", "Daft Punk"),
            TRACK_ONE_MORE: _track(TRACK_ONE_MORE, "One More Time", "Daft Punk", "Discovery"),
        }
        self._playlists: dict[str, dict[str, Any]] = {
            PLAYLIST_ROAD: {
                "id": PLAYLIST_ROAD,
                "name": "Road Trip",
                "uri": f"spotify:playlist:{PLAYLIST_ROAD}",
                "description": "Windows down, volume up.",
                "owner": {"display_name": "Demo User", "id": "demo"},
                "public": True,
                "snapshot_id": "snap-road",
                "order": [TRACK_INSTANT, TRACK_HBFS, TRACK_MIDNIGHT, TRACK_DIGITAL],
            },
            PLAYLIST_LIKED: {
                "id": PLAYLIST_LIKED,
                "name": "Liked Songs",
                "uri": f"spotify:playlist:{PLAYLIST_LIKED}",
                "description": "",
                "owner": {"display_name": "Demo User", "id": "demo"},
                "public": False,
                "snapshot_id": "snap-liked",
                "order": [TRACK_DIGITAL, TRACK_ONE_MORE],
            },
        }
        self._playback_sequence: list[dict[str, Any]] = [
            self._playback(track_id=TRACK_HBFS, playlist_id=PLAYLIST_ROAD)
        ]

    # ── Playback state ────────────────────────────────────────────────

    def playback_payload(
        self,
        *,
        device_name: str = "iPhone",
        device_type: str = "Smartphone",
        track_id: str = TRACK_HBFS,
        playlist_id: str | None = PLAYLIST_ROAD,
        is_playing: bool = True,
        progress_ms: int = 42_000,
        volume_percent: int = 65,
    ) -> dict[str, Any]:
        """Build a fake ``/me/player`` response."""
        context = (
            {"type": "playlist", "uri": f"spotify:playlist:{playlist_id}"}
            if playlist_id
            else None
        )
        return {
            "device": {
                "name": device_name,
                "type": device_type,
                "volume_percent": volume_percent,
            },
            "shuffle_state": False,
            "repeat_state": "context",
            "progress_ms": progress_ms,
            "is_playing": is_playing,
            "item": deepcopy(self._catalog[track_id]),
            "context": context,
        }

    # Compatibility helper used internally.
    def _playback(self, **kwargs: Any) -> dict[str, Any]:
        return self.playback_payload(**kwargs)

    def set_playback_sequence(self, sequence: list[dict[str, Any]]) -> None:
        """Set responses returned by successive ``current_playback()`` calls.

        The last response repeats once the sequence is exhausted.
        """
        self._playback_sequence = list(sequence)

    def current_playback(self) -> dict[str, Any] | None:
        if not self._playback_sequence:
            return None
        if len(self._playback_sequence) == 1:
            return deepcopy(self._playback_sequence[0])
        return deepcopy(self._playback_sequence.pop(0))

    def devices(self) -> dict[str, Any]:
        return {
            "devices": [
                {"id": "dev-iphone", "name": "iPhone", "type": "Smartphone", "is_active": True}
            ]
        }

    # ── Profile / playlists ─────────────────────────────────────────────

    def me(self) -> dict[str, Any]:
        return {"id": "demo", "display_name": "Demo User"}

    def _playlist_meta(self, playlist: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": playlist["id"],
            "name": playlist["name"],
            "uri": playlist["uri"],
            "description": playlist["description"],
            "owner": playlist["owner"],
            "public": playlist["public"],
            "snapshot_id": playlist["snapshot_id"],
            "tracks": {"total": len(playlist["order"])},
        }

    def current_user_playlists(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        items = [self._playlist_meta(p) for p in self._playlists.values()]
        return {"items": items[offset : offset + limit]}

    def playlist(self, playlist_id: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._playlist_meta(self._playlists[playlist_id])

    def playlist_tracks(
        self, playlist_id: str, limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        order = self._playlists[playlist_id]["order"]
        items = [
            {"item": deepcopy(self._catalog[track_id])}
            for track_id in order[offset : offset + limit]
        ]
        return {"items": items}

    def current_user_playlist_create(
        self,
        name: str,
        public: bool = True,
        collaborative: bool = False,
        description: str = "",
    ) -> dict[str, Any]:
        self._counter += 1
        playlist_id = f"demo{self._counter:018d}"  # 22 chars
        self._playlists[playlist_id] = {
            "id": playlist_id,
            "name": name,
            "uri": f"spotify:playlist:{playlist_id}",
            "description": description,
            "owner": {"display_name": "Demo User", "id": "demo"},
            "public": public,
            "snapshot_id": f"snap-{self._counter}",
            "order": [],
        }
        return self._playlist_meta(self._playlists[playlist_id])

    def current_user_unfollow_playlist(self, playlist_id: str) -> None:
        self._playlists.pop(playlist_id, None)

    def playlist_add_items(
        self, playlist_id: str, items: list[str], position: int | None = None
    ) -> None:
        ids = [_track_id_from_uri(item) for item in items]
        order = self._playlists[playlist_id]["order"]
        if position is None:
            order.extend(ids)
        else:
            order[position:position] = ids

    def playlist_remove_all_occurrences_of_items(
        self, playlist_id: str, items: list[str]
    ) -> None:
        remove = {_track_id_from_uri(item) for item in items}
        order = self._playlists[playlist_id]["order"]
        order[:] = [track_id for track_id in order if track_id not in remove]

    def playlist_replace_items(self, playlist_id: str, items: list[str]) -> None:
        self._playlists[playlist_id]["order"] = [
            _track_id_from_uri(item) for item in items
        ]

    def playlist_reorder_items(
        self,
        playlist_id: str,
        range_start: int,
        insert_before: int,
        range_length: int = 1,
        snapshot_id: str | None = None,
    ) -> None:
        order = self._playlists[playlist_id]["order"]
        moved = order[range_start : range_start + range_length]
        del order[range_start : range_start + range_length]
        # insert_before is in pre-removal coordinates; shift left when moving down.
        target = insert_before - range_length if insert_before > range_start else insert_before
        target = max(0, min(target, len(order)))
        order[target:target] = moved

    # ── Search / tracks ─────────────────────────────────────────────────

    def search(self, query: str, limit: int = 10, type: str = "track") -> dict[str, Any]:
        needle = query.lower()
        matches = [
            deepcopy(payload)
            for payload in self._catalog.values()
            if needle in payload["name"].lower()
            or any(needle in artist["name"].lower() for artist in payload["artists"])
        ]
        return {"tracks": {"items": matches[:limit]}}

    def track(self, uri: str) -> dict[str, Any]:
        return deepcopy(self._catalog[_track_id_from_uri(uri)])
