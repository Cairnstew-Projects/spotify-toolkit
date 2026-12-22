#!/usr/bin/env python3
"""Repo-root launcher for ``python cli.py ...`` usage.

All CLI logic lives in :mod:`spotify_playlist_manager.cli` (the same entry
point installed as the ``spotify-playlist-manager`` console script). Keeping
this a thin wrapper means the two can never drift apart.
"""

from __future__ import annotations

from spotify_playlist_manager.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
