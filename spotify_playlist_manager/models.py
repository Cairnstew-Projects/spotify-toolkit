"""Typed views of the Spotify objects this wrapper deals with.

The Spotify Web API returns big nested JSON; these dataclasses expose the
fields playlist code actually uses, and ``from_spotify`` classmethods convert
raw API dicts into them. They are deliberately plain dataclasses so callers
can construct them freely in tests and offline tooling.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def _artist_names(artists: Any) -> list[str]:
    if not isinstance(artists, list):
        return []
    names: list[str] = []
    for artist in artists:
        if not isinstance(artist, dict):
            continue
        name = artist.get("name")
        if isinstance(name, str) and name:
            names.append(name)
    return names


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return value if isinstance(value, str) else str(value)


def _image_url(images: Any, *, target_width: int = 320) -> str:
    """Pick a reasonable artwork URL from a Spotify ``images`` list.

    Spotify orders images largest to smallest (typically 640/300/64).  Choose
    the entry closest to *target_width* so list thumbnails stay light without
    falling back to the 64px crop everywhere; fall back to the first URL when
    no width metadata is present.
    """
    if not isinstance(images, list):
        return ""
    candidates: list[tuple[str, int | None]] = []
    for image in images:
        if not isinstance(image, dict):
            continue
        url = image.get("url")
        if not isinstance(url, str) or not url:
            continue
        try:
            width = int(image.get("width")) if image.get("width") is not None else None
        except (TypeError, ValueError):
            width = None
        candidates.append((url, width))
    if not candidates:
        return ""
    sized = [(url, width) for url, width in candidates if width is not None]
    if not sized:
        return candidates[0][0]
    return min(sized, key=lambda item: abs(int(item[1]) - target_width))[0]


_COVER_SIZE_WIDTHS = {
    "small": 64,
    "default": 300,
    "large": 640,
    "xlarge": 1000,
}


def cover_image_url(covers: Any, *, target_width: int = 320) -> str:
    """Pick an artwork URL from Spotify Soloist's ``visual_identity.cover``.

    Soloist labels cover sizes (``small``/``default``/``large``/``xlarge``)
    instead of supplying pixel widths, so map the labels onto the same width
    scale :func:`_image_url` already chooses from.
    """
    if not isinstance(covers, list):
        return ""
    images: list[dict[str, Any]] = []
    for cover in covers:
        if not isinstance(cover, dict):
            continue
        url = cover.get("url")
        if not isinstance(url, str) or not url:
            continue
        size = cover.get("size")
        width = _COVER_SIZE_WIDTHS.get(str(size)) if size is not None else None
        images.append({"url": url, "width": width})
    return _image_url(images, target_width=target_width)


@dataclass(slots=True)
class Track:
    """A single Spotify track (or a reference to one).

    ``uri`` is the canonical ``spotify:track:<id>`` form used by all
    playlist-mutation API calls.
    """

    id: str
    name: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    uri: str = ""
    duration_ms: int = 0
    image_url: str = ""

    @staticmethod
    def _unwrap(payload: Any) -> Any:
        """Track payloads come wrapped differently by each Spotify endpoint.

        * Search/me responses are flat: ``{type: "track", ...}``.
        * "Liked songs" and older playlist endpoints wrap: ``{track: {...}}``.
        * Current playlist items wrap: ``{item: {...}}`` (with ``track`` and
          ``episode`` kept as booleans next to it — never treat those as the
          payload).
        """
        if isinstance(payload, dict):
            for key in ("item", "track"):
                candidate = payload.get(key)
                if isinstance(candidate, dict):
                    return candidate
        return payload

    @classmethod
    def from_spotify(cls, item: dict[str, Any]) -> "Track":
        payload = cls._unwrap(item)
        if not isinstance(payload, dict) or payload.get("type") != "track":
            return cls(id="", name="(unknown)", artists=[])
        album_data = payload.get("album") or {}
        return cls(
            id=_as_str(payload.get("id")),
            name=_as_str(payload.get("name")),
            artists=_artist_names(payload.get("artists")),
            album=_as_str(album_data.get("name")) if isinstance(album_data, dict) else "",
            uri=_as_str(payload.get("uri")),
            duration_ms=max(0, _safe_int(payload.get("duration_ms"))),
            image_url=_image_url(
                album_data.get("images") if isinstance(album_data, dict) else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dict that ``json.dumps`` can handle directly."""
        return {
            "id": self.id,
            "name": self.name,
            "artists": self.artists,
            "album": self.album,
            "uri": self.uri,
            "duration_ms": self.duration_ms,
            "image_url": self.image_url,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Track":
        """Build a track from the tolerant ``to_dict``/UI payload shape."""
        if not isinstance(data, dict):
            data = {}
        raw_artists = data.get("artists") or []
        if isinstance(raw_artists, str):
            artists = [raw_artists] if raw_artists else []
        elif isinstance(raw_artists, list):
            artists = [str(artist) for artist in raw_artists if artist]
        else:
            artists = []
        try:
            duration_ms = max(0, int(data.get("duration_ms") or 0))
        except (TypeError, ValueError):
            duration_ms = 0
        raw_image = data.get("image_url")
        return cls(
            id=str(data.get("id") or data.get("track_id") or ""),
            name=str(data.get("name") or ""),
            artists=artists,
            album=str(data.get("album") or ""),
            uri=str(data.get("uri") or ""),
            duration_ms=duration_ms,
            image_url=raw_image if isinstance(raw_image, str) else "",
        )

    def __str__(self) -> str:
        artists = ", ".join(self.artists)
        return f"{self.name} — {artists}" if artists else self.name


@dataclass(slots=True)
class Playlist:
    """A Spotify playlist with enough fields to render and mutate it."""

    id: str
    name: str
    uri: str = ""
    description: str = ""
    owner: str = ""
    public: bool = True
    tracks: list[Track] = field(default_factory=list)
    snapshot_id: str = ""
    image_url: str = ""
    track_count: int = 0

    @classmethod
    def from_spotify(cls, data: dict[str, Any], tracks: list[Track] | None = None) -> "Playlist":
        if not isinstance(data, dict):
            data = {}
        owner = ""
        owner_data = data.get("owner")
        if isinstance(owner_data, dict):
            owner = owner_data.get("display_name") or owner_data.get("id") or ""
        track_count = 0
        # Playlist objects historically exposed the total under `tracks.total`.
        # `/me/playlists` now returns a simplified object with an `items` object
        # ({href, total}) instead; accept both shapes.
        for count_key in ("tracks", "items"):
            raw = data.get(count_key)
            if not isinstance(raw, dict) or "total" not in raw:
                continue
            try:
                track_count = max(0, int(raw.get("total") or 0))
            except (TypeError, ValueError):
                track_count = 0
            break
        loaded_tracks = tracks if tracks is not None else []
        return cls(
            id=_as_str(data.get("id")),
            name=_as_str(data.get("name")),
            uri=_as_str(data.get("uri")),
            description=_as_str(data.get("description")),
            owner=_as_str(owner),
            public=bool(data.get("public", True)),
            tracks=loaded_tracks,
            snapshot_id=_as_str(data.get("snapshot_id")),
            image_url=_image_url(data.get("images")),
            track_count=track_count or len(loaded_tracks),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a plain dict, including any loaded ``tracks``."""
        return {
            "id": self.id,
            "name": self.name,
            "uri": self.uri,
            "description": self.description,
            "owner": self.owner,
            "public": self.public,
            "snapshot_id": self.snapshot_id,
            "image_url": self.image_url,
            "track_count": self.track_count,
            "tracks": [track.to_dict() for track in self.tracks],
        }

    @classmethod
    def from_dict(
        cls, data: Any, tracks: list[Track] | None = None
    ) -> "Playlist":
        """Reconstruct a playlist from the tolerant ``to_dict`` shape."""
        if not isinstance(data, dict):
            data = {}
        loaded_tracks = tracks
        if loaded_tracks is None:
            raw_tracks = data.get("tracks") or []
            loaded_tracks = [
                Track.from_dict(item) for item in raw_tracks if isinstance(item, dict)
            ]
        try:
            track_count = max(0, int(data.get("track_count") or 0))
        except (TypeError, ValueError):
            track_count = 0
        playlist = cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or ""),
            uri=str(data.get("uri") or ""),
            description=str(data.get("description") or ""),
            owner=str(data.get("owner") or ""),
            public=bool(data.get("public", True)),
            tracks=list(loaded_tracks),
            snapshot_id=str(data.get("snapshot_id") or ""),
            image_url=str(data.get("image_url") or ""),
            track_count=track_count,
        )
        if not playlist.track_count:
            playlist.track_count = len(playlist.tracks)
        return playlist

    def __str__(self) -> str:
        return f"{self.name} ({self.id})"


@dataclass(slots=True)
class PlaybackContext:
    """What the active device is playing *from* (playlist, album, artist…).

    Maps the Web API ``/me/player`` ``context`` object. It is the
    authoritative way to know which playlist is currently playing — no need
    to scan the user's playlists for the current track.

    ``uri`` looks like ``spotify:playlist:<id>`` / ``spotify:album:<id>``;
    ``type`` is the same kind without the ``spotify:`` prefix.
    """

    type: str = ""
    uri: str = ""

    @property
    def id(self) -> str:
        """The bare Spotify id at the end of :attr:`uri` (``""`` if none)."""
        if not self.uri:
            return ""
        parts = self.uri.split(":")
        return parts[-1] if len(parts) >= 3 else ""

    @property
    def is_playlist(self) -> bool:
        """True when playback is coming from a playlist."""
        return self.type == "playlist" or ":playlist:" in self.uri

    @classmethod
    def from_spotify(cls, data: Any) -> "PlaybackContext":
        if not isinstance(data, dict):
            return cls()
        return cls(
            type=str(data.get("type") or ""),
            uri=str(data.get("uri") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "uri": self.uri}


@dataclass(slots=True)
class NowPlaying:
    """The authenticated user's live playback snapshot.

    Maps the Web API ``/me/player`` response: the current track plus what is
    happening around it (device, progress, shuffle, repeat, context). The
    endpoint is account-wide, so this reports playback on *any* active
    device (phone, desktop app, Connect speaker), not just this machine.
    """

    track: Track
    is_playing: bool = False
    progress_ms: int = 0
    device_id: str = ""
    device_name: str = ""
    device_type: str = ""
    volume_percent: int = 0
    shuffle: bool = False
    repeat: str = "off"  # "off" | "context" | "track"
    context: PlaybackContext = field(default_factory=PlaybackContext)

    @property
    def context_playlist_id(self) -> str:
        """Playlist id from the playback context, or ``""`` if not a playlist."""
        return self.context.id if self.context.is_playlist else ""

    @classmethod
    def from_spotify(cls, data: dict[str, Any]) -> "NowPlaying":
        if not isinstance(data, dict):
            data = {}
        device = data.get("device")
        if not isinstance(device, dict):
            device = {}
        return cls(
            track=Track.from_spotify(data.get("item") or {}),
            is_playing=bool(data.get("is_playing")),
            progress_ms=max(0, _safe_int(data.get("progress_ms"))),
            device_id=_as_str(device.get("id")),
            device_name=_as_str(device.get("name")),
            device_type=_as_str(device.get("type")),
            volume_percent=max(
                0, min(100, _safe_int(device.get("volume_percent")))
            ),
            shuffle=bool(data.get("shuffle_state")),
            repeat=_as_str(data.get("repeat_state"), "off") or "off",
            context=PlaybackContext.from_spotify(data.get("context")),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "track": self.track.to_dict(),
            "is_playing": self.is_playing,
            "progress_ms": self.progress_ms,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "device_type": self.device_type,
            "volume_percent": self.volume_percent,
            "shuffle": self.shuffle,
            "repeat": self.repeat,
            "context": self.context.to_dict(),
        }

    def __str__(self) -> str:
        state = "▶" if self.is_playing else "⏸"
        return f"{state} {self.track}  [{self.progress_ms}ms]"