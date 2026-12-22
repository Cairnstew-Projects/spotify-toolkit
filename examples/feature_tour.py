#!/usr/bin/env python3
"""Runnable feature tour for spotify-playlist-manager.

Default: runs completely offline against an in-memory fake Spotify client, so
it works with no credentials or network. It walks through the library:

    1. Profile and playlists
    2. Live playback from any device (track, device, context)
    3. The full playlist currently playing + current track position
    4. Playlist editing: create, search/resolve, add, dedupe, move, remove
    5. Export all playlists to JSON
    6. Watching live changes (track/context changes)
    7. Local vote store and vote-based ordering

With --live it uses your real SPOTIFY_* credentials (read-only unless you also
pass --allow-writes, which creates and deletes a scratch playlist).

Run from the repo root:

    nix develop --command python examples/feature_tour.py
    nix develop --command python examples/feature_tour.py --live
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from itertools import islice
from pathlib import Path

# Allow running straight from a source checkout without installing the package.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
EXAMPLES = Path(__file__).resolve().parent
if str(EXAMPLES) not in sys.path:
    sys.path.insert(0, str(EXAMPLES))

from spotify_playlist_manager import PlaylistManager
from spotify_playlist_manager.live import playing_playlist, watch_now_playing
from spotify_playlist_manager.votes import VoteStore, apply_votes

from fake_spotify import (
    PLAYLIST_LIKED,
    PLAYLIST_ROAD,
    TRACK_DIGITAL,
    TRACK_HBFS,
    TRACK_MIDNIGHT,
    FakeSpotify,
)


def banner(title: str) -> None:
    print(f"\n{'=' * 64}\n{title}\n{'=' * 64}")


def section_profile(mgr: PlaylistManager) -> None:
    banner("1. Profile & playlists")
    profile = mgr.me()
    print(f"Logged in as {profile.get('display_name', '?')} <{profile.get('id', '?')}>")
    for playlist in mgr.playlists():
        visibility = "public" if playlist.public else "private"
        print(f"  - {playlist.name}  [{playlist.id}]  ({visibility})")


def section_now_playing(mgr: PlaylistManager):
    banner("2. Live playback (works for playback on any active device)")
    now = mgr.now_playing()
    if now is None:
        print("Nothing is playing right now.")
        return None
    state = "▶ playing" if now.is_playing else "⏸ paused"
    print(f"{state}: {now.track}")
    print(f"  device : {now.device_name} ({now.device_type}), volume {now.volume_percent}%")
    print(f"  progress: {now.progress_ms // 1000}s, shuffle={now.shuffle}, repeat={now.repeat}")
    context = now.context
    print(f"  context : {context.type or 'none'} {context.uri or '—'}")
    if now.context_playlist_id:
        print(f"  playlist: {now.context_playlist_id}")
    print("  JSON keys:", ", ".join(sorted(now.to_dict().keys())))
    return now


def section_playing_playlist(mgr: PlaylistManager, now) -> None:
    banner("3. The full playlist that's playing (identified by context)")
    playing = playing_playlist(mgr, now) if now is not None else None
    if playing is None:
        print("Current playback context is not a playlist (album/radio/Liked Songs).")
        return
    playlist = playing.playlist
    print(f"Playing from: {playlist.name} ({playlist.id}) — {len(playlist.tracks)} tracks")
    for index, track in enumerate(playlist.tracks):
        marker = "▶" if index == playing.position else " "
        print(f"  {marker} {index + 1:>2}. {track}")
    if playing.position is not None:
        print(f"Current track is at position {playing.position + 1} in the playlist.")


def section_editing(mgr: PlaylistManager, *, live: bool, allow_writes: bool) -> None:
    banner("4. Playlist editing: create, search, resolve, add, dedupe, move, remove")
    if live and not allow_writes:
        print("(skipped in --live mode without --allow-writes)")
        return

    scratch = mgr.create_playlist(
        "SPM Feature Tour — safe to delete",
        public=False,
        description="created by examples/feature_tour.py; safe to delete",
    )
    print(f"Created scratch playlist: {scratch.name} ({scratch.id})")
    try:
        found = mgr.search("daft punk", limit=4)
        print("Search 'daft punk':", ", ".join(track.name for track in found))

        resolved = mgr.resolve(TRACK_DIGITAL)
        print(f"Resolved {TRACK_DIGITAL} -> {resolved}")

        # Add catalog tracks plus a deliberate duplicate, then dedupe.
        uris = [TRACK_HBFS, TRACK_DIGITAL, TRACK_MIDNIGHT, TRACK_HBFS]
        mgr.add_tracks(scratch.id, [f"spotify:track:{tid}" for tid in uris])
        removed = mgr.dedupe(scratch.id)
        print(f"Added 4 entries (one duplicate); dedupe removed {removed}")

        tracks = mgr.tracks(scratch.id)
        print("Order before moves:")
        for index, track in enumerate(tracks):
            print(f"  {index}. {track}")

        mgr.move_to_top(scratch.id, tracks[-1].uri)
        mgr.move_down(scratch.id, 0, amount=1)
        print("After move_to_top(last) then move_down(0):")
        for index, track in enumerate(mgr.tracks(scratch.id)):
            print(f"  {index}. {track}")

        mgr.remove_tracks(scratch.id, [f"spotify:track:{TRACK_DIGITAL}"])
        print(f"After remove_tracks: {len(mgr.tracks(scratch.id))} tracks remain")
    finally:
        mgr.delete(scratch.id)
        print("Deleted scratch playlist.")


def section_export(mgr: PlaylistManager, tmp: Path, *, live: bool) -> None:
    banner("5. Export every playlist + track to JSON")
    if live:
        print("(skipped in --live mode to avoid a large API walk; use `cli.py export`)")
        return
    from spotify_playlist_manager.export import export_playlists_to_file

    path = export_playlists_to_file(mgr, tmp / "playlists-export.json")
    document = json.loads(path.read_text())
    print(f"Wrote {path.name}: {document['playlist_count']} playlists")
    for playlist in document["playlists"]:
        print(f"  - {playlist['name']}: {len(playlist['tracks'])} tracks")


def section_watcher(mgr: PlaylistManager, fake: FakeSpotify | None) -> None:
    banner("6. Watching live changes")
    if fake is None:
        print("(skipped in --live mode — watch would block waiting for playback changes)")
        return

    # Three distinct states (with duplicates that should NOT be yielded):
    # same track duplicate, track change in same playlist, context switch.
    fake.set_playback_sequence(
        [
            fake.playback_payload(track_id=TRACK_HBFS, playlist_id=PLAYLIST_ROAD),
            fake.playback_payload(track_id=TRACK_HBFS, playlist_id=PLAYLIST_ROAD),
            fake.playback_payload(track_id=TRACK_MIDNIGHT, playlist_id=PLAYLIST_ROAD),
            fake.playback_payload(track_id=TRACK_MIDNIGHT, playlist_id=PLAYLIST_ROAD),
            fake.playback_payload(track_id=TRACK_DIGITAL, playlist_id=PLAYLIST_LIKED),
        ]
    )
    for snapshot in islice(watch_now_playing(mgr, interval=0.01), 3):
        if snapshot is None:
            print("  change: playback stopped")
        else:
            print(
                f"  change: {snapshot.track} on {snapshot.device_name} "
                f"from {snapshot.context.type or '?'} {snapshot.context.id or '—'}"
            )


def section_votes(mgr: PlaylistManager, tmp: Path, now, *, live: bool) -> None:
    banner("7. Local vote store + vote-based ordering")
    if live:
        print("(skipped in --live mode)")
        return
    if now is None:
        print("(nothing playing, nothing to vote on)")
        return

    store = VoteStore(db_path=tmp / "votes.db")
    try:
        playlist_id = now.context_playlist_id
        for _ in range(2):
            count = store.upvote(playlist_id, now.track.id, now.track)
        print(f"Upvoted {now.track} twice -> {count} votes in {playlist_id}")

        # Give another track a vote so ordering is visible.
        other = mgr.tracks(playlist_id)[0]
        store.upvote(playlist_id, other.id, other)
        print("Top voted:")
        for entry in store.top_tracks(playlist_id):
            print(f"  {entry.votes:>2}  {entry.track_name} — {entry.artist}")

        planned = apply_votes(mgr, store, playlist_id, dry_run=True)
        print("apply_votes dry-run order:", " > ".join(name for name, _artist, _v in planned))
    finally:
        store.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="use real Spotify credentials")
    parser.add_argument(
        "--allow-writes",
        action="store_true",
        help="with --live, run the playlist-editing section on a scratch playlist",
    )
    args = parser.parse_args(argv)

    fake: FakeSpotify | None = None
    if args.live:
        print("Mode: LIVE (real Spotify API)")
        mgr = PlaylistManager.from_env()
    else:
        fake = FakeSpotify()
        print("Mode: OFFLINE demo (in-memory fake Spotify)")
        mgr = PlaylistManager(fake)

    with tempfile.TemporaryDirectory(prefix="spm-tour-") as tmpdir:
        tmp = Path(tmpdir)
        section_profile(mgr)
        now = section_now_playing(mgr)
        section_playing_playlist(mgr, now)
        section_editing(mgr, live=args.live, allow_writes=args.allow_writes)
        section_export(mgr, tmp, live=args.live)
        section_watcher(mgr, fake)
        section_votes(mgr, tmp, now, live=args.live)

    banner("Done")
    print("CLI equivalents: python cli.py now --playlist | playlists | export | votes list")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
