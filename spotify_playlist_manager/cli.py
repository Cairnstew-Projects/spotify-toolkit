"""CLI entry point for spotify-playlist-manager.

This module lives inside the package so setuptools can register it as a
console_scripts entry point (see pyproject.toml).  The original repo-root
cli.py is preserved for `python cli.py` / `python -m` usage.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from typing import TextIO

from spotify_playlist_manager import PlaylistManager
from spotify_playlist_manager.errors import SpotifyPlaylistError
from spotify_playlist_manager.logging_config import (
    RedactionFilter,
    default_log_path,
    log_event,
    setup_logging,
)
from spotify_playlist_manager import ui as ui_cli

_CLI_LOG = logging.getLogger("spotify_playlist_manager.cli")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spotify-playlist-manager",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--flow",
        choices=("user", "app", "token"),
        default="user",
        help="auth flow (default: user/PKCE)",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="enable debug logging (both console and file)",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help=(
            "path to the JSON log file "
            "(default: $XDG_STATE_HOME/spotify-playlist-manager/logs/spm.log)"
        ),
    )
    parser.add_argument(
        "--no-log-file",
        action="store_true",
        help="disable file logging entirely",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("whoami", help="print the authenticated profile")
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("playlists", help="list your playlists")
    p.set_defaults(func=cmd_playlists)

    p = sub.add_parser("create", help="create a playlist")
    p.add_argument("name")
    p.add_argument("--description", default="")
    p.add_argument("--private", action="store_true", help="make non-public")
    p.set_defaults(func=cmd_create)

    p = sub.add_parser("show", help="show one playlist and its tracks")
    p.add_argument("playlist", help="playlist URL, URI, or id")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("delete", help="delete/unfollow a playlist")
    p.add_argument("playlist")
    p.set_defaults(func=cmd_delete)

    p = sub.add_parser("search", help="search for tracks")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=10)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("add", help="add tracks to a playlist")
    p.add_argument("playlist")
    p.add_argument("tracks", nargs="+", help="track URLs, URIs, or ids")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("remove", help="remove tracks from a playlist")
    p.add_argument("playlist")
    p.add_argument("tracks", nargs="+", help="track URLs, URIs, or ids")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("export", help="dump every playlist + track to a JSON file")
    p.add_argument("output", nargs="?", default="playlists-export.json", help="output JSON path")
    p.add_argument("--metadata-only", action="store_true", help="skip fetching each playlist's tracks")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("now", help="show the currently playing track")
    p.add_argument("--watch", action="store_true", help="keep polling and print every change")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between polls when --watch")
    p.add_argument("--json", action="store_true", help="print the snapshot as JSON")
    p.add_argument(
        "--playlist",
        action="store_true",
        help="also show the full playlist currently playing (from playback context)",
    )
    p.set_defaults(func=cmd_now)

    p = sub.add_parser("move", help="move a track to a new position by index")
    p.add_argument("playlist")
    p.add_argument("from_index", type=int, help="current 0-based position")
    p.add_argument("to_index", type=int, help="target 0-based position")
    p.set_defaults(func=cmd_move)

    p = sub.add_parser("up", help="move a track up (earlier) in a playlist")
    p.add_argument("playlist")
    p.add_argument("track", help="track index, URL, URI, or id")
    p.add_argument("--amount", type=int, default=1, help="how many slots to move")
    p.set_defaults(func=cmd_move_up)

    p = sub.add_parser("down", help="move a track down (later) in a playlist")
    p.add_argument("playlist")
    p.add_argument("track", help="track index, URL, URI, or id")
    p.add_argument("--amount", type=int, default=1, help="how many slots to move")
    p.set_defaults(func=cmd_move_down)

    p = sub.add_parser(
        "stream",
        help="stream audio through a Spotify Connect device (librespot). "
        "Requires a Premium account and librespot on PATH (nix develop provides it).",
    )
    p.add_argument(
        "action",
        choices=("start", "play", "context", "pause", "resume", "next", "prev", "volume", "transfer", "devices", "stop"),
        help=(
            "start: launch the Connect device | play: play track URIs | "
            "context: play a playlist/album | pause/resume/next/prev/volume: "
            "control it | transfer: move playback here | devices: list devices | stop: kill device"
        ),
    )
    p.add_argument("target", nargs="?", default=None, help="for play: track URI(s) comma-separated, for context: playlist/album URI, for volume: 0-100")
    p.add_argument("--name", default="Spm-Connect", help="device name (default: Spm-Connect)")
    p.add_argument("--backend", default="pulseaudio", help="librespot audio backend (default: pulseaudio)")
    p.add_argument("--username", default=None, help="librespot account username (optional if cached)")
    p.add_argument("--password", default=None, help="librespot account password (optional if cached)")
    p.add_argument("--wait", type=float, default=60.0, help="seconds to wait for device registration")
    p.add_argument("--volume", type=int, default=None, help="volume 0-100 for volume action")
    p.set_defaults(func=cmd_stream)

    # -- votes -----------------------------------------------------------
    p = sub.add_parser("votes", help="vote-based playlist ordering")
    votes_sub = p.add_subparsers(dest="votes_action", required=True)

    v = votes_sub.add_parser("up", help="upvote the currently playing song")
    v.set_defaults(func=cmd_votes_up)

    v = votes_sub.add_parser("list", help="show top-voted songs")
    v.add_argument("--playlist", default="", help="filter by playlist ID")
    v.add_argument("--limit", type=int, default=20, help="max entries to show")
    v.set_defaults(func=cmd_votes_list, needs_manager=False)

    v = votes_sub.add_parser("apply", help="reorder a playlist by votes (most voted first)")
    v.add_argument("playlist", help="playlist URL, URI, or id")
    v.add_argument("--dry-run", action="store_true", help="show what would change without modifying Spotify")
    v.set_defaults(func=cmd_votes_apply)

    # -- ratings -----------------------------------------------------------
    p = sub.add_parser("ratings", help="song rating database + playlist sync")
    ratings_sub = p.add_subparsers(dest="ratings_action", required=True)

    r = ratings_sub.add_parser("list", help="show stored song ratings")
    r.add_argument("--limit", type=int, default=20, help="max entries to show")
    r.add_argument("--db", default=None, help="path to the JSON ratings database")
    r.set_defaults(func=cmd_ratings_list, needs_manager=False)

    r = ratings_sub.add_parser(
        "sync",
        help="reorder a playlist best-rated to worst (unrated tracks below)",
    )
    r.add_argument("playlist", help="playlist URL, URI, or id")
    r.add_argument("--dry-run", action="store_true", help="show plan without modifying Spotify")
    r.add_argument("--db", default=None, help="path to the JSON ratings database")
    r.set_defaults(func=cmd_ratings_sync)

    # -- soloist -----------------------------------------------------------
    p = sub.add_parser("soloist", help="Spotify Soloist headless client control")
    soloist_sub = p.add_subparsers(dest="soloist_action", required=True)

    s = soloist_sub.add_parser("setup-api-key", help="store a Soloist API key")
    s.add_argument("--data-dir", default=None)
    s.add_argument("--api-key-file", default=None, help="read key from file (default: stdin/env)")
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("status", help="show Soloist daemon/login status")
    s.add_argument("--data-dir", default=None)
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("now", help="show Soloist playback state")
    s.add_argument("--data-dir", default=None)
    s.add_argument("--json", action="store_true", help="print raw playback_state JSON")
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    for action, help_text in (
        ("pause", "pause playback"),
        ("next", "skip to next track"),
        ("prev", "skip to previous track"),
        ("activate", "make Soloist the active Connect device"),
        ("deactivate", "give up active-device status"),
    ):
        s = soloist_sub.add_parser(action, help=help_text)
        s.add_argument("--data-dir", default=None)
        s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("play", help="resume or play a Spotify URI")
    s.add_argument("uri", nargs="?", default=None)
    s.add_argument("--data-dir", default=None)
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("seek", help="seek to position in milliseconds")
    s.add_argument("position_ms", type=int)
    s.add_argument("--data-dir", default=None)
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("volume", help="set volume 0-100")
    s.add_argument("volume", type=int)
    s.add_argument("--data-dir", default=None)
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("shuffle", help="enable/disable shuffle")
    s.add_argument("state", choices=("on", "off"))
    s.add_argument("--data-dir", default=None)
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("repeat", help="set repeat mode")
    s.add_argument("mode", choices=("off", "context", "track"))
    s.add_argument("--data-dir", default=None)
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    s = soloist_sub.add_parser("add-to-queue", help="add a track URI to the queue")
    s.add_argument("uri")
    s.add_argument("--data-dir", default=None)
    s.set_defaults(func=cmd_soloist, needs_manager=False)

    # -- web app -----------------------------------------------------------
    p = sub.add_parser("web", help="run the NiceGUI song-rating web app")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--db", default=None, help="path to the JSON ratings database")
    p.add_argument(
        "--poll-interval",
        type=float,
        default=10.0,
        help="seconds between playback refreshes (0 disables polling)",
    )
    p.add_argument(
        "--idle-timeout",
        type=float,
        default=60.0,
        help="seconds without page activity before pausing Spotify polling (0 disables)",
    )
    p.add_argument("--no-browser", action="store_true", help="do not open a browser")
    p.add_argument(
        "--theme-file",
        default=None,
        help="JSON theme palette (Caelestia scheme.json or flat theme)",
    )
    p.set_defaults(func=cmd_web)

    # -- mpris -------------------------------------------------------------
    p = sub.add_parser(
        "mpris",
        help="expose playback state/control over MPRIS (Caelestia media card)",
    )
    p.add_argument(
        "--backend",
        choices=("auto", "soloist", "web"),
        default="auto",
        help="state/control backend (default: soloist when reachable, else web)",
    )
    p.add_argument("--data-dir", default=None, help="Soloist data directory")
    p.add_argument("--interval", type=float, default=1.0, help="poll interval in seconds")
    p.add_argument("--identity", default=None, help="MPRIS Identity (default: Spotify)")
    p.add_argument("--bus-name", default=None, help="MPRIS bus name")
    p.set_defaults(func=cmd_mpris, needs_manager=False)

    # -- desktop UI JSON surface ------------------------------------------
    ui_cli.add_parser(sub)

    return parser


def _invalidate_ui_library(
    mgr: PlaylistManager,
    *,
    playlist: str | None = None,
    playlists: bool = False,
) -> None:
    """Drop cached desktop library payloads after a CLI playlist edit."""
    from spotify_playlist_manager.library import LibraryService

    library = LibraryService(mgr)
    if playlists:
        library.invalidate_playlists()
    if playlist:
        library.invalidate_playlist(playlist)


def cmd_whoami(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    profile = mgr.me()
    print(f"{profile.get('display_name', profile.get('id', '?'))} <{profile.get('id')}>")


def cmd_playlists(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    for playlist in mgr.playlists():
        print(f"{playlist.name}\t{playlist.id}\t{'public' if playlist.public else 'private'}")


def cmd_create(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    playlist = mgr.create_playlist(
        args.name,
        public=not args.private,
        description=args.description,
    )
    _invalidate_ui_library(mgr, playlists=True)
    print(f"created: {playlist.name} ({playlist.id})")


def cmd_show(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    playlist = mgr.playlist(args.playlist, fetch_tracks=True)
    print(f"# {playlist.name}  [{playlist.owner}]")
    if playlist.description:
        print(playlist.description)
    for i, track in enumerate(playlist.tracks, start=1):
        print(f"{i:>3}. {track}")


def cmd_delete(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    mgr.delete(args.playlist)
    _invalidate_ui_library(mgr, playlist=args.playlist, playlists=True)
    print("deleted.")


def cmd_search(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    for i, track in enumerate(mgr.search(args.query, limit=args.limit), start=1):
        print(f"{i:>3}. {track}\t{track.uri}")


def cmd_add(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    mgr.add_tracks(args.playlist, args.tracks)
    _invalidate_ui_library(mgr, playlist=args.playlist, playlists=True)
    print(f"added {len(args.tracks)} track(s).")


def cmd_remove(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    mgr.remove_tracks(args.playlist, args.tracks)
    _invalidate_ui_library(mgr, playlist=args.playlist, playlists=True)
    print(f"removed {len(args.tracks)} track(s).")


def cmd_export(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.export import export_playlists_to_file

    path = export_playlists_to_file(mgr, args.output, include_tracks=not args.metadata_only)
    print(f"exported playlists -> {path}")


def _render_now(now, args: argparse.Namespace, playlist=None) -> str:
    """Render a now-playing snapshot (optionally with its full playlist)."""
    import json as _json

    if now is None:
        return "nothing playing"
    if args.json:
        data = now.to_dict()
        if getattr(args, "playlist", False):
            data["playlist"] = playlist.to_dict() if playlist is not None else None
        return _json.dumps(data)

    state = "▶" if now.is_playing else "⏸"
    line = f"{state} {now.track}  on {now.device_name or 'unknown device'}"
    if now.context.uri:
        line += f"  from {now.context.type or 'context'} {now.context.id}".rstrip()
    lines = [line]

    if getattr(args, "playlist", False):
        if playlist is None:
            lines.append("(playback context is not a playlist)")
        else:
            lines.append(f"# {playlist.name}  [{playlist.owner}]")
            if playlist.description:
                lines.append(playlist.description)
            for i, track in enumerate(playlist.tracks, start=1):
                marker = "▶" if track.id == now.track.id else " "
                lines.append(f"{marker}{i:>3}. {track}")
    return "\n".join(lines)


def cmd_now(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.live import current_playlist, watch_now_playing

    cached_id: str | None = None
    cached_playlist = None

    def render(now) -> str:
        nonlocal cached_id, cached_playlist
        playlist = None
        if getattr(args, "playlist", False) and now is not None:
            playlist_id = now.context_playlist_id
            if playlist_id and playlist_id == cached_id:
                playlist = cached_playlist
            else:
                playlist = current_playlist(mgr, now=now)
                cached_id, cached_playlist = playlist_id, playlist
        return _render_now(now, args, playlist)

    if args.watch:
        for snapshot in watch_now_playing(mgr, interval=args.interval):
            print(render(snapshot), flush=True)
    else:
        print(render(mgr.now_playing()))


def _print_track_at(mgr: PlaylistManager, ref: str, index: int) -> None:
    tracks = mgr.tracks(ref)
    track = tracks[index] if 0 <= index < len(tracks) else None
    if track:
        print(f"now at {index}: {track}")
    else:
        print(f"playlist has {len(tracks)} tracks; nothing at {index}")


def cmd_move(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    new_index = mgr.move_track(args.playlist, args.from_index, args.to_index)
    _invalidate_ui_library(mgr, playlist=args.playlist)
    _print_track_at(mgr, args.playlist, new_index)


def cmd_move_up(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    new_index = mgr.move_up(args.playlist, args.track, amount=args.amount)
    _invalidate_ui_library(mgr, playlist=args.playlist)
    _print_track_at(mgr, args.playlist, new_index)


def cmd_move_down(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    new_index = mgr.move_down(args.playlist, args.track, amount=args.amount)
    _invalidate_ui_library(mgr, playlist=args.playlist)
    _print_track_at(mgr, args.playlist, new_index)


def cmd_stream(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.stream import ConnectDevice

    def device_id() -> str:
        dev = mgr.find_device(args.name)
        if not dev or not dev.get("id"):
            raise SystemExit(f"device {args.name!r} not found. Start it first: spotify-playlist-manager stream start --name {args.name}")
        return dev["id"]

    if args.action == "devices":
        for dev in mgr.devices():
            active = "*" if dev.get("is_active") else " "
            print(f"{active} {dev.get('name', '?')}  {dev.get('id', '?')}")
        return

    if args.action == "start":
        device = ConnectDevice(name=args.name, backend=args.backend, username=args.username, password=args.password)
        device.start()
        dev_id = device.wait_until_device(mgr.devices, timeout=args.wait)
        if dev_id is None:
            device.stop()
            print(f"device {args.name!r} did not register within {args.wait}s. Check librespot.log")
            raise SystemExit(1)
        print(f"device {args.name!r} started: {dev_id}")
        return

    if args.action == "stop":
        dev = mgr.find_device(args.name)
        if dev:
            print(f"device {args.name!r} registered as {dev['id']}; to stop its audio, pause it (or Ctrl-C if running in a terminal).")
        else:
            print(f"no device named {args.name!r} registered.")
        return

    if args.action == "play" and not args.target:
        raise SystemExit("play requires comma-separated track URI(s) as target")
    if args.action == "context" and not args.target:
        raise SystemExit("context requires a playlist/album URI as target")

    dev_id = device_id()
    if args.action == "play":
        uris = [u.strip() for u in args.target.split(",") if u.strip()]
        if not uris:
            raise SystemExit("play requires at least one track URI")
        mgr.play_uris(dev_id, uris)
        print(f"playing on {args.name!r}: {', '.join(uris)}")
    elif args.action == "context":
        mgr.play_context(dev_id, args.target)
        print(f"playing context {args.target} on {args.name!r}")
    elif args.action == "pause":
        mgr.pause(dev_id)
        print("paused.")
    elif args.action == "resume":
        mgr.resume(dev_id)
        print("resumed.")
    elif args.action == "next":
        mgr.next_track(dev_id)
        print("next track.")
    elif args.action == "prev":
        mgr.previous_track(dev_id)
        print("previous track.")
    elif args.action == "volume":
        if args.volume is None and args.target is None:
            raise SystemExit("volume must be 0-100 (pass as target or --volume)")
        mgr.set_volume(dev_id, int(args.volume if args.volume is not None else args.target))
        print("volume set.")
    elif args.action == "transfer":
        mgr.transfer(dev_id)
        print(f"transferred playback to {args.name!r}.")


# ── votes ────────────────────────────────────────────────────────────────


def cmd_votes_up(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.live import current_playlist_id
    from spotify_playlist_manager.votes import VoteStore

    np = mgr.now_playing()
    if np is None:
        print("nothing playing.", file=sys.stderr)
        return

    store = VoteStore()

    # Identify the playlist from the playback context (fallback: scan).
    playlist_id = current_playlist_id(mgr, np, fallback_scan=True)

    new_count = store.upvote(playlist_id, np.track.id, np.track)
    print(f"♥ {np.track}  ({new_count} vote{'s' if new_count != 1 else ''})")
    if playlist_id:
        print(f"  playlist: {playlist_id}")


def cmd_votes_list(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.votes import VoteStore

    store = VoteStore()
    entries = store.top_tracks(args.playlist, limit=args.limit)

    if not entries:
        print("no votes yet.")
        return

    for i, entry in enumerate(entries, 1):
        label = f"{entry.artist} — {entry.track_name}" if entry.artist else entry.track_id
        print(f"  {i:2}. {entry.votes:>3}  {label}")


def cmd_votes_apply(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.votes import VoteStore, apply_votes

    store = VoteStore()
    results = apply_votes(mgr, store, args.playlist, dry_run=args.dry_run)

    if not results:
        print("no votes to apply.")
        return
    if not args.dry_run:
        _invalidate_ui_library(mgr, playlist=args.playlist)

    prefix = "[dry-run] " if args.dry_run else ""
    for i, (name, artist, votes) in enumerate(results, 1):
        label = f"{artist} — {name}" if artist else name
        print(f"  {prefix}{i:2}. {votes:>3}  {label}")

    if not args.dry_run:
        print(f"\nreordered {len(results)} track(s).")


# ── ratings ──────────────────────────────────────────────────────────────


def cmd_ratings_list(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.ratings import RatingStore, format_rating

    entries = RatingStore(path=args.db).all_ratings(limit=args.limit)
    if not entries:
        print("no ratings yet.")
        return
    for i, entry in enumerate(entries, 1):
        count = f" ({entry.count} ratings)" if entry.count > 1 else ""
        label = entry.label or entry.track_id
        print(f"  {i:2}. {format_rating(entry.rating):>4}/10  {label}{count}")


def cmd_ratings_sync(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.ratings import RatingStore, apply_ratings, format_rating
    from spotify_playlist_manager.library import LibraryService

    store = RatingStore(path=args.db)
    library = None if args.dry_run else LibraryService(mgr)
    result = apply_ratings(
        mgr,
        store,
        args.playlist,
        dry_run=args.dry_run,
        library=library,
    )
    prefix = "[dry-run] " if args.dry_run else ""
    if result.rated_count == 0:
        print("no rated tracks in this playlist yet.")
        return
    if not result.changed:
        print(f"{prefix}playlist is already ordered by rating.")
        return
    for i, track in enumerate(result.ordered, 1):
        rating = store.get(track.id)
        score = f"{format_rating(rating.rating):>4}" if rating else "   -"
        print(f"  {prefix}{i:3}. {score}/10  {track}")
    action = "would reorder" if args.dry_run else "reordered"
    print(
        f"{action} {result.rated_count} rated track(s) first, "
        f"{result.unrated_count} unrated below."
    )


# ── soloist ──────────────────────────────────────────────────────────────


def _read_limited_key(stream: TextIO, limit: int) -> str:
    """Read a stripped key without buffering unbounded whitespace."""
    key = ""
    pending = ""
    overflow = False
    started = False
    while True:
        chunk = stream.read(4096)
        if not chunk:
            return key
        if not started:
            chunk = chunk.lstrip()
            if not chunk:
                continue
            started = True
        body = chunk.rstrip()
        trailing = chunk[len(body):]
        if body:
            if overflow or len(key) + len(pending) + len(body) > limit:
                raise ValueError(
                    f"Soloist API key is too long (max {limit} characters)"
                )
            key += pending + body
            pending = ""
            overflow = False
        if trailing:
            if not overflow and len(key) + len(pending) + len(trailing) <= limit:
                pending += trailing
            else:
                overflow = True


def cmd_soloist(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    import json as _json
    import os
    from pathlib import Path

    from spotify_playlist_manager.soloist import (
        MAX_API_KEY_LENGTH,
        SoloistDevice,
        now_playing_from_soloist,
        setup_api_key,
    )

    action = args.soloist_action
    data_dir = args.data_dir

    if action == "setup-api-key":
        key_file = getattr(args, "api_key_file", None)
        if key_file:
            with Path(key_file).expanduser().open(encoding="utf-8") as handle:
                key = _read_limited_key(handle, MAX_API_KEY_LENGTH)
        else:
            key = os.environ.get("SOLOIST_API_KEY", "").strip()
            if not key:
                key = _read_limited_key(sys.stdin, MAX_API_KEY_LENGTH)
        if len(key) > MAX_API_KEY_LENGTH:
            raise ValueError(
                f"Soloist API key is too long (max {MAX_API_KEY_LENGTH} characters)"
            )
        setup_api_key(key, data_dir=data_dir)
        print("Soloist API key saved.")
        return

    device = SoloistDevice(data_dir=data_dir)
    if action == "status":
        print(device.status_text())
        return
    if action == "now":
        state = device.playback_state()
        if state is None:
            print("no Soloist playback state (daemon running and logged in?)")
            return
        if args.json:
            print(_json.dumps(state))
        else:
            now = now_playing_from_soloist(state, device_name=device.name)
            print(str(now) if now is not None else "idle")
        return

    if action == "play":
        device.play(args.uri)
    elif action == "pause":
        device.pause()
    elif action == "next":
        device.next_track()
    elif action == "prev":
        device.previous_track()
    elif action == "seek":
        device.seek(args.position_ms)
    elif action == "volume":
        device.set_volume(args.volume)
    elif action == "shuffle":
        device.set_shuffle(args.state == "on")
    elif action == "repeat":
        device.set_repeat(args.mode)
    elif action == "add-to-queue":
        device.add_to_queue(args.uri)
    elif action == "activate":
        device.activate()
    elif action == "deactivate":
        device.deactivate()
    else:  # pragma: no cover - argparse restricts actions
        raise SystemExit(f"unknown soloist action: {action}")
    print(f"soloist: {action} accepted")


# ── web app ──────────────────────────────────────────────────────────────


def cmd_web(mgr: PlaylistManager, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.ratings import RatingStore
    from spotify_playlist_manager.webapp import run_webapp

    run_webapp(
        mgr,
        RatingStore(path=args.db),
        host=args.host,
        port=args.port,
        poll_interval=args.poll_interval,
        idle_timeout=args.idle_timeout,
        show=not args.no_browser,
        theme_file=getattr(args, "theme_file", None),
    )


def cmd_mpris(mgr: PlaylistManager | None, args: argparse.Namespace) -> None:
    from spotify_playlist_manager.mpris import (
        DEFAULT_BUS_NAME,
        DEFAULT_IDENTITY,
        choose_mpris_backend,
        run_mpris,
    )
    from spotify_playlist_manager.artwork import ArtworkCache
    from spotify_playlist_manager.soloist import SoloistDevice
    from spotify_playlist_manager.shuffle import ShuffleCoordinator, ShufflePlanStore

    device = SoloistDevice(data_dir=args.data_dir)
    backend = choose_mpris_backend(args.backend, soloist_device=device)
    coordinator = ShuffleCoordinator(device, ShufflePlanStore())
    run_mpris(
        backend,
        identity=args.identity or DEFAULT_IDENTITY,
        bus_name=args.bus_name or DEFAULT_BUS_NAME,
        interval=args.interval,
        shuffle_coordinator=coordinator,
        artwork_cache=ArtworkCache(),
    )


def _command_action(args: argparse.Namespace) -> str | None:
    """Return the nested action for multi-level commands, if any."""
    for attr in ("ui_action", "soloist_action", "ratings_action", "votes_action"):
        value = getattr(args, attr, None)
        if value:
            return str(value)
    if getattr(args, "command", None) == "stream":
        return getattr(args, "action", None)
    return None


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)

    # -- Logging setup (precedence: CLI flag > env var > default) ----------
    log_level = "DEBUG" if args.verbose else "WARNING"
    file_level = "DEBUG" if args.verbose else "INFO"

    if args.no_log_file:
        log_file = None
    elif args.log_file is not None:
        log_file = args.log_file
    else:
        log_file = str(default_log_path())

    setup_logging(
        level=log_level,
        log_file=log_file,
        file_level=file_level,
        console=True,
    )

    action = _command_action(args)
    safe_argv = RedactionFilter.redact_argv(raw_argv)
    started = time.monotonic()
    log_event(
        _CLI_LOG,
        "cli.command_start",
        level="DEBUG",
        command=args.command,
        action=action,
        flow=args.flow,
        argv=safe_argv,
        log_file=log_file,
        verbose=args.verbose,
    )

    # -- Run the command ---------------------------------------------------
    try:
        mgr = (
            PlaylistManager.from_env(flow=args.flow)
            if getattr(args, "needs_manager", True)
            else None
        )
        if mgr is not None:
            log_event(
                _CLI_LOG,
                "cli.manager_ready",
                level="DEBUG",
                command=args.command,
                action=action,
            )
        args.func(mgr, args)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            code = exc.code
            reason = None
        elif exc.code is None:
            code = 0
            reason = None
        else:
            code = 1
            reason = str(exc.code)
        if reason is not None:
            print(reason, file=sys.stderr)
        log_event(
            _CLI_LOG,
            "cli.command_exit",
            level="INFO",
            command=args.command,
            action=action,
            exit_code=code,
            reason=reason,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        return code
    except Exception as exc:
        # Domain errors (rate-limit cooldown, missing playlist, ...) have
        # self-explanatory messages; keep the console line clean and still log
        # the structured error fields.  Unexpected exceptions keep exc_info.
        log_event(
            _CLI_LOG,
            f"error: {exc}",
            level="ERROR",
            exc_info=not isinstance(exc, SpotifyPlaylistError),
            command=args.command,
            action=action,
            error_type=type(exc).__name__,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        return 1
    log_event(
        _CLI_LOG,
        "cli.command_finish",
        command=args.command,
        action=action,
        exit_code=0,
        duration_ms=round((time.monotonic() - started) * 1000),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
