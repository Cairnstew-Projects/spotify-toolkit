# Contributing

## Development setup

```bash
nix develop                 # Python + Spotify deps, pytest, librespot, notebook stack
# or
direnv allow                # auto-loads the dev shell in this checkout
```

Plain Python works too:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env         # fill SPOTIFY_CLIENT_ID / redirect URI for live use
```

## Checks

```bash
nix develop --command python -m pytest -q
nix develop --command python -m compileall -q spotify_playlist_manager
nix build .# --no-link
nix shell nixpkgs#actionlint --command actionlint
```

The unit suite is offline and deterministic; keep it that way (use fake
managers, fake Soloist devices and temporary caches). Tests marked `live` or
`integration` need real credentials and `RUN_LIVE=1` — do not add them to CI.

## Design rules

Read `AGENTS.md` and `docs/architecture.md` before changing playback, caching or
the UI JSON surface. In short:

- Playback reads/controls stay on Soloist's local API when reachable; Web API
  playback fallback stays explicit and throttled.
- Web API library reads go through `LibraryService` (`library.py`) so cache
  policy, refresh and stale fallback are shared.
- Artwork passed to Qt/Caelestia is always a cached `file://` URI.
- `spotify-playlist-manager` remains the package/CLI/option/state name for
  compatibility; the repository is `spotify-toolkit`.

## Pull requests

- Keep changes focused and include tests for behaviour changes.
- Update the matching doc when a command, flag, cache or UI JSON field changes:
  `README.md`, `docs/architecture.md`, `docs/desktop-client.md`.
- Do not edit `.github/`, `.opencode-ci.json`, or `prompts/` unless the change
  is deliberately about CI/automation; opencode-ci treats them as protected.
- CI (`ci.yml`) and opencode-ci checks run `pytest -q`; the `ci` job is the
  required status check on `master`.

## Release / integration

NixOS configs consume this repository as a flake input
(`github:Cairnstew-Projects/spotify-toolkit`). After pushing an upstream change,
update the dependent config's lockfile and rebuild the package. The flake
exposes `packages.<system>.default`, `packages.<system>.spotify-client`,
`nixosModules.default`, `homeManagerModules.default` and the Caelestia assets
under `share/spotify-playlist-manager/caelestia/`.
