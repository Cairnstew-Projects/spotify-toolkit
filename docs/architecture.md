# Architecture

`spotify-toolkit` is a Python library + CLI around the Spotify Web API with a
local-first playback and desktop layer. The repository was formerly
`spotify-playlist-manager`; the installed package, console scripts, Nix
options, systemd units and XDG state directories intentionally keep that name
for compatibility.

## Data-source split

The quota-sensitive boundary is explicit:

```text
                    ┌──────────────────────── Playback (local, no Web API) ───────────────────────┐
Caelestia / MPRIS ◀─┤ Soloist ctl + WS  ─▶  SoloistDevice / SoloistBackend / AutoBackend           │
`ui now` / control  │                      (now, context, queue, volume, shuffle, transport)      │
                    └──────────────────────────────────────────────────────────────────────────────┘

                    ┌──────────────────────── Library (cached Web API) ────────────────────────────┐
Caelestia tab   ───▶│ UIService ─▶ LibraryService ─▶ UICache (disk, TTL + stale fallback)         │
CLI / webapp        │                    └──▶ PlaylistManager ─▶ _ApiProxy ─▶ RateLimitGuard       │
                    └──────────────────────────────────────────────────────────────────────────────┘
```

- **Playback:** when Soloist is reachable, `ui now`, `ui play`, `ui
  play-playlist`, `ui volume`, `ui shuffle`, and the MPRIS bridge read/control
  it locally (`soloist.py`, `mpris.py`). The Web API `/me/player` fallback is
  throttled (10 s active / 60 s idle in MPRIS; explicit backend `web` only when
  requested or Soloist is unreachable).
- **Library:** `LibraryService` (`spotify_playlist_manager/library.py`) is the
  single read seam for `playlists`, `playlist`, `search`, and `top_tracks`
  (including the web app's playing-playlist view). It wraps `UICache`
  (`ui_cache.py`) and:
  - serves fresh cache within the TTL (`playlists`/`playlist` 30 min,
    `top_tracks` 6 h, `search` 5 min);
  - fetches from the Web API on miss/expiry or `--refresh`;
  - falls back to a stale cached payload on fetch failure, including
    `RateLimitCooldownError`;
  - updates/invalidates cached playlist entries after mutations (`ui sync`,
    `ratings sync`, the web app's **Sync ratings** action, CLI playlist edits).
- **Local stores (no network):** ratings JSON, UI state, shuffle plan, artwork
  cache, rate-limit state and structured logs.

## Components

| Module | Responsibility |
|---|---|
| `auth.py` | PKCE user flow, client-credentials flow, raw token flow; private owner-only token cache. |
| `client.py` | `PlaylistManager` facade: playlists/tracks, create/update/rename/delete, add/remove/replace/reorder, search, playback, devices. `_ApiProxy` logs every API call and applies `RateLimitGuard`. |
| `models.py` | `Track`, `Playlist`, `NowPlaying`, `PlaybackContext` dataclasses (`from_spotify`, `from_dict`, `to_dict`) with tolerant parsing of malformed payloads. |
| `errors.py` | Domain exception hierarchy, including `RateLimitCooldownError`. |
| `paths.py` | Shared XDG base-directory and env override resolution (`xdg_dir`, `configured_path`). |
| `rate_limit.py` | Shared sliding-window pacing, 429 `Retry-After` backoff/cooldown, fail-fast max wait; disables spotipy internal 429 retries. |
| `library.py` | Cached Web API library reads + refresh/stale fallback; the only seam UI should use for playlists/search/top tracks. |
| `ui_cache.py` | Atomic JSON cache store with file locking; keys are UI/library payloads. |
| `ui.py` | `UIService` and the `spotify-playlist-manager ui` JSON command surface. |
| `ui_state.py` | Persisted `last_playlist_id` for the dashboard tab. |
| `shuffle.py` | Smart shuffle plans (`smart`, `smart_recs`), recommendation collection, queue-ahead coordinator. |
| `soloist.py` | Spotify Soloist daemon lifecycle, `ctl` wrappers, WebSocket discovery, `NowPlaying` conversion. |
| `mpris.py` | MPRIS D-Bus bridge with `SoloistBackend`, `WebApiBackend`, and auto-switching backend. |
| `live.py` / `player.py` | Playback watchers, current-playlist lookup; `player.py` is a compatibility shim. |
| `ratings.py` | Atomic JSON rating history/averages with cross-process reload/locking, `apply_ratings` playlist sort. |
| `votes.py` | Local SQLite vote store and vote-based playlist ordering. |
| `artwork.py` | Local artwork cache (`file://` URIs) for MPRIS/UI/Caelestia. |
| `theme.py` | Caelestia/flat palette parsing and web CSS generation. |
| `webapp.py` | NiceGUI rating/current-playlist app. |
| `stream.py` | `ConnectDevice` librespot process + Web API playback helpers. |
| `export.py` | Playlist + track JSON export. |
| `logging_config.py` | Structured JSON logging, redaction, console formatting. |
| `cli.py` | CLI entry point and `spotify` wrapper subcommands. |
| `caelestia/` | Dashboard-tab QML (`Spotify.qml`, `spotify/*.qml`) and `patch_shell.py`. |
| `nix/` | Package derivation, NixOS/Home Manager modules, `spotify` wrapper, Soloist prestart. |

## UI JSON surface

`spotify-playlist-manager ui <command>` prints one JSON document to stdout;
logs go to `spm.log` and domain errors to stderr. Commands used by the
Caelestia tab:

- `playlists [--refresh]`, `playlist <ref> [--refresh]`, `search <q> [--refresh]`
- `play [track] [--playlist <ref> --position N]`, `play-playlist <ref>`,
  `volume <0-100>`, `now`, `shuffle [off|shuffle|smart|smart_recs]`
- `rate`, `rate-current`, `ratings`, `remove-rating`, `sync <ref> [--dry-run]`
- `artwork <url>...` (resolves to cached local files)

The QML backend (`caelestia/spotify/Backend.qml`) batches artwork requests,
reads errors from the stderr collector after stream finish, and the refresh
button passes `--refresh` through to library reads and `sync`/`shuffle`
refresh behaviour.

## State, cache and log files

All default under XDG directories; override with environment variables where
noted:

| Path | Purpose |
|---|---|
| `$XDG_CACHE_HOME/spotify-playlist-manager/token` | Spotipy OAuth token cache (`SPOTIFY_CACHE_PATH` overrides; owner-only `0600`) |
| `$XDG_DATA_HOME/spotify-playlist-manager/ratings.json` | Rating history/averages (`SPM_RATINGS_DB`, `--db`) |
| `$XDG_DATA_HOME/spotify-playlist-manager/votes.db` | SQLite vote store |
| `$XDG_STATE_HOME/spotify-playlist-manager/ui-state.json` | Last used playlist (`SPOTIFY_UI_STATE_PATH`) |
| `$XDG_STATE_HOME/spotify-playlist-manager/shuffle-plan.json` | Smart shuffle plan (`SPM_SHUFFLE_STATE_PATH`) |
| `$XDG_STATE_HOME/spotify-playlist-manager/rate-limit.json` | Shared pacing/cooldown state (`SPOTIFY_RATE_LIMIT_PATH`) |
| `$XDG_STATE_HOME/spotify-playlist-manager/logs/spm.log` | Rotating structured JSON log |
| `$XDG_CACHE_HOME/spotify-playlist-manager/ui-cache.json` | Library/UI response cache (`SPM_UI_CACHE_PATH`) |
| `$XDG_CACHE_HOME/spotify-playlist-manager/artwork/` | Local artwork files (`SPM_ARTWORK_CACHE_DIR`) |

XDG-based paths resolve through `paths.py`: an explicit override variable
wins, then the matching XDG variable, then the `~` fallback; empty values are
ignored and `~` is expanded. The OAuth token cache is created or tightened to
`0600` (new parent directories are `0700`); a symlink at the token path is
removed and logged (`auth.cache_symlink_removed`) rather than followed.

## Nix outputs

- `packages.<system>.default` / `spotify-playlist-manager`: Python app + CLI,
  with Caelestia assets installed under
  `$out/share/spotify-playlist-manager/caelestia/` and librespot on PATH for
  `stream`.
- `packages.<system>.spotify-client`: `spotify` wrapper (Soloist + CLI + web UI
  + MPRIS).
- `nixosModules.default`: `services.spotify-playlist-manager` system service
  options.
- `homeManagerModules.default`: per-user systemd services (`soloist`, `web`,
  `mpris`), `customClient`, theming and Caelestia tab integration.
- `devShells.<system>.default`: Python + spotipy + pytest + notebook stack +
  librespot.

## Testing and automation

- `tests/` is offline and deterministic: fake `PlaylistManager`/Soloist/cache
  fixtures, no credentials or network. `tests/test_library.py` covers library
  cache TTL/refresh/stale fallback and cache maintenance; `tests/test_ui.py`
  covers the JSON surface and smart shuffle cache reuse; `tests/test_paths.py`
  covers XDG/override resolution and `tests/test_auth.py` covers token cache
  permissions.
- `scripts/webui.sh` manages a local NiceGUI instance; `scripts/verify_moves_live.py`
  is an explicit live helper; `examples/feature_tour.py` runs offline against
  `fake_spotify.py`.
- CI (`.github/workflows/ci.yml`) runs actionlint, offline pytest via
  `nix develop`, `nix build .#`, and the CLI smoke test; `ci` is the required
  status check. opencode-ci workflows implement event/manual review, the
  explicit daily schedule, failure review and repo-connect receivers — see
  `AGENTS.md` for the automation overview.
