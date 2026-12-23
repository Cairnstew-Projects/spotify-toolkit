#!/usr/bin/env python3
"""Patch an installed Caelestia shell tree with the Spotify dashboard tab.

Usage: patch_shell.py <shell-modules-dashboard-dir> <backend-command>

The shell's dashboard tab list and config schema are compiled/fixed; adding a
tab therefore means inserting a Component + tab entry into Content.qml and
copying in the QML components (done by the Nix postInstall before this runs).
The backend wrapper command is injected into Backend.qml.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MEDIA_TAB = """            {
                component: mediaComponent,
                iconName: "queue_music",
                text: Tr.tr("Media"),
                enabled: Config.dashboard.showMedia
            },"""

SPOTIFY_TAB = """

            {
                component: spotifyComponent,
                iconName: "music_note",
                text: Tr.tr("Spotify"),
                enabled: true
            },"""

MEDIA_COMPONENT = """            Component {
                id: mediaComponent

                Media {
                    screenState: root.screenState
                }
            }"""

SPOTIFY_COMPONENT = """

            Component {
                id: spotifyComponent

                Spotify {}
            }"""


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: patch_shell.py <dashboard-dir> <backend-command>", file=sys.stderr)
        return 2
    dashboard = Path(argv[1])
    command = argv[2]

    backend_path = dashboard / "spotify" / "Backend.qml"
    backend_text = backend_path.read_text(encoding="utf-8")
    if '"@SPOTIFY_UI@"' not in backend_text:
        print(
            f"spotify tab: @SPOTIFY_UI@ placeholder missing from {backend_path}",
            file=sys.stderr,
        )
        return 1
    backend_path.write_text(
        backend_text.replace('"@SPOTIFY_UI@"', json.dumps(command)),
        encoding="utf-8",
    )

    content_path = dashboard / "Content.qml"
    content = content_path.read_text(encoding="utf-8")

    if "component: spotifyComponent" not in content:
        if MEDIA_TAB not in content:
            print(
                f"spotify tab: Media tab block not found in {content_path}",
                file=sys.stderr,
            )
            return 1
        content = content.replace(MEDIA_TAB, MEDIA_TAB + SPOTIFY_TAB, 1)

    if "id: spotifyComponent" not in content:
        if MEDIA_COMPONENT not in content:
            print(
                f"spotify tab: mediaComponent block not found in {content_path}",
                file=sys.stderr,
            )
            return 1
        content = content.replace(MEDIA_COMPONENT, MEDIA_COMPONENT + SPOTIFY_COMPONENT, 1)

    content_path.write_text(content, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
