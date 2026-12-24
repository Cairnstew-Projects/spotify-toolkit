# AGENTS.md — spotify-toolkit

Guidance for agents working in this repository. Read this before editing.

## What this project is

`spotify-toolkit` is the Spotify playlist, ratings, playback and desktop
integration toolkit. It contains:

- a Python library + CLI around the Spotify Web API (`PlaylistManager`,
  playlist/track editing, search, export, ratings, votes, librespot streaming);
- a local-first playback bridge for **Spotify Soloist** and **MPRIS** (used by
  Caelestia/Hyprland media widgets);
- a JSON `ui` command surface plus Caelestia dashboard-tab QML assets;
- a NiceGUI rating web app and smart shuffle modes;
- Nix flake outputs: package, NixOS module, Home Manager module, `spotify`
  client wrapper and Caelestia asset copy.

The repository was renamed from `spotify-playlist-manager`; the Python
distribution, console script (`spotify-playlist-manager`), Nix module options
(`services.spotify-playlist-manager`), systemd unit names and XDG state/cache
directories intentionally keep the old name for compatibility.

## Commands

```bash
nix develop --command python -m pytest -q                     # offline unit suite (fast)
nix develop --command python -m compileall -q spotify_playlist_manager
nix build .# --no-link                              # package build
nix run .# -- --help                                # CLI smoke
nix shell nixpkgs#actionlint --command actionlint   # workflow lint
```

With direnv active, `.direnv/python -m pytest -q` is equivalent to the Nix dev
shell. Live tests need credentials and `RUN_LIVE=1`; do not run them for normal
changes.

## Invariants

1. **Local playback first.** Soloist's local `ctl`/WebSocket API is the source
   for now-playing, queue lookahead, playback controls, volume and shuffle
   state (`soloist.py`, `mpris.SoloistBackend`). The Web API fallback exists
   only when Soloist is unreachable; keep it explicit, throttled and logged.
2. **Web API library reads go through `LibraryService`.** `playlists`,
   `playlist`, `search` and `top_tracks` are read via
   `spotify_playlist_manager/library.py`, which owns the `UICache` TTLs
   (`playlists`/`playlist` 30 min, `top_tracks` 6 h, `search` 5 min), stale
   fallback on failure/429, and refresh bypass. Do not add direct
   `manager.playlists()`/`manager.playlist()`/`manager.search()` calls to UI hot
   paths; update or invalidate cache entries after mutations (`ui sync`).
3. **UI JSON surface is stable.** `ui.py` commands each print one JSON document
   to stdout; domain errors go to stderr through `cli.py` without noisy
   exception suffixes. Caelestia QML reads backend errors from the stderr
   `StdioCollector` after stream finish (falling back to `onExited`).
4. **Artwork stays local.** Qt 6.12's HTTP/2 client crashes on remote Spotify
   images. MPRIS and all Caelestia `Image` sources must use `file://` URIs
   returned by `ArtworkCache` / `Backend.artFor()`.
5. **Rate limits fail fast.** `RateLimitGuard` shares cooldown state across
   processes and raises `RateLimitCooldownError` after `max_wait` seconds (5 s
   default) instead of sleeping through a multi-hour `QUOTA_EXCEEDED` window.
   Do not re-enable spotipy's internal 429 retries.
6. **Offline tests stay offline.** Tests use fake managers, fake Soloist
   devices and synthetic caches. No network, credentials or real Spotify data
   in the unit suite.
7. **Package name compatibility.** Keep `spotify-playlist-manager` as the
   distribution/console-script name, Nix option prefix and state directory
   unless a coordinated migration is explicitly planned; the repo name is
   `spotify-toolkit`.

## Documentation

- `README.md` — user-facing library/CLI/desktop/Nix guide.
- `docs/architecture.md` — component map, data-source split, state/cache files.
- `docs/desktop-client.md` — Caelestia tab, MPRIS/Soloist, logging, API budget
  and troubleshooting.
- `docs/README.md` — documentation index.

## Automation

- `.github/workflows/ci.yml` — workflow lint, offline pytest via `nix develop`,
  package build and CLI smoke; `ci` is the single required status check.
- `.github/workflows/opencode-ci.yml` — opencode-ci defaults caller (issue
  triage/fix, PR review/fix, push gate, manual dispatch).
- `.github/workflows/opencode-scheduled.yml` — explicit daily schedule
  (`schedule-group: day`, `mode: apply`) for feature/harden/docs/slop.
- `.github/workflows/opencode-failure-review.yml` — failed-run sweep, daily
  safety net and bounded repairs.
- `.github/workflows/upstream-receive.yml`,
  `release-digest.yml`, `upstream-setup.yml` — repo-connect receivers and
  onboarding.
- `.opencode-ci.json` — gate/upstream/failure configuration; `prompts/` holds
  local prompt overrides (`feature.md`).
- `.github/`, `.opencode-ci.json`, `prompts/` are protected automation paths:
  edit them deliberately, never weaken checks.
