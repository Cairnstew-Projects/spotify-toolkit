# Desktop client, Caelestia tab & API budget

This document covers the desktop-facing side of `spotify-toolkit` (the
package and CLI remain named `spotify-playlist-manager` for compatibility):
the Caelestia dashboard tab, MPRIS bridge, Soloist playback, the Spotify
volume bar, and how the stack keeps Spotify Web API traffic small. See
[Architecture](architecture.md) for the component map and data-source split.

## Components at a glance

| Component | Where | Talks to |
|---|---|---|
| `spotify ui <command>` JSON surface | `spotify_playlist_manager/ui.py` | Python library, Soloist `ctl`, or Spotify Web API |
| Caelestia Spotify tab | `caelestia/Spotify.qml`, `caelestia/spotify/*.qml` | `spotify ui` via `Process` |
| MPRIS bridge | `spotify_playlist_manager/mpris.py` | Soloist `ctl` (preferred) or Web API fallback |
| `spotify` CLI wrapper | `nix/spotify-client.nix` | Sources env file, exports `SOLOIST_BINARY`, dispatches subcommands |
| systemd user services | `nix/home-manager.nix` | `spotify-soloist`, `spotify-playlist-manager-web`, `spotify-playlist-manager-mpris` |

Data flow:

```
Caelestia Spotify tab
  └─ Process: /path/to/spotify ui playlists|playlist|search|play|volume|...
       └─ UIService
            ├─ Soloist (local `soloist ctl`, no Web API quota) for playback
            └─ Spotify Web API (metadata: playlists, tracks, search)
MPRIS bridge (for media cards / panels)
  ├─ SoloistBackend (local) when Soloist is reachable
  └─ WebApiBackend (rate-limited fallback)
```

## Caelestia Spotify tab

The tab lives after **Media** and before **Performance** in the dashboard.
The shell package is patched from `caelestia/patch_shell.py`; QML assets are
installed from the upstream package under
`$out/share/spotify-playlist-manager/caelestia/`.

### Playlists sidebar

- **Text filter** (`Filter playlists...`) matches playlist name, owner, and
  description as you type. The header shows `matches/total` when a filter is
  active.
- **Visibility filter** (filter icon) offers **All playlists / Public /
  Private**.
- **Sort menu** offers **Last used first** (default), **Name (A–Z)**, and
  **Most tracks first**.
- **Last used playlist** is persisted server-side in
  `$XDG_STATE_HOME/spotify-playlist-manager/ui-state.json` and returned as
  `last_playlist_id` by `spotify ui playlists`. On open the tab selects that
  playlist automatically (falling back to the first playlist if it is gone).
  Loading a playlist, playing a playlist, or playing a track inside a playlist
  updates it.

### Track list and rating

- **Search songs...** switches the main pane to search; requests are debounced
  by 350 ms so typing does not fire one API call per keystroke.
- **Rating bar** (1–10) writes to the local JSON rating store and is available
  for the currently playing track or a track selected by clicking its rating
  chip.
- **Sort by rating** reorders the selected Spotify playlist from best to worst
  rated tracks, keeping unrated tracks below.

### Sound bar (Spotify volume)

The sound bar sits in the bottom player bar next to the transport/progress
controls. It only changes **Spotify playback volume**, not the system sink.

- Speaker icon reflects mute/low/medium/high; percentage is shown on the right.
- Dragging updates the slider visually; the command is sent once on release
  (`interactionOnMove: false`) to avoid a stream of commands/API calls.
- QML coalesces overlapping requests (`volumeProc.pending`), keeping only the
  latest value if a previous command is still in flight.
- Calls `spotify ui volume <0-100>`, which uses:
  - Soloist `ctl volume <n>` (local, no Web API request) when reachable;
  - otherwise `PUT /me/player/volume` on the selected Connect device.
- Enabled only while an MPRIS player with volume support is active.

## Playback backends and API budget

### Soloist vs Web API

`--backend auto` (default) probes Soloist first. When Soloist is reachable,
playback controls (`play`, `play-playlist`, `play`, `pause`, `next`, `prev`,
`seek`, `volume`, `shuffle`, `repeat`, `now`) are local `soloist ctl` calls.
The long-lived MPRIS bridge keeps re-probing local Soloist every 5 s (and
before controls) while it is on the Web API fallback, switching to Soloist as
soon as the daemon answers; the poll cadence drops from the Web API floor back
to the configured 1 s interval automatically.

The Web API is only used for metadata (playlists, tracks, search) and as a
playback fallback when Soloist is not reachable. Ensure Soloist is discoverable
from services:

- `SOLOIST_BINARY=/path/to/soloist` is exported by the Home Manager/default
  `spotify` wrapper and set on the MPRIS systemd service by the module.
- `SOLOIST_DATA_DIR` points at the daemon data directory.
- Without these, short-lived services can fail to find `soloist` on `PATH` and
  fall back to the Web API for every poll.

### Request accounting (typical use)

| Action | Soloist available | Web API fallback |
|---|---|---|
| Open tab / playlist list | 1 × `GET /me/playlists` (paginated 50/page) | same |
| Load a playlist of N tracks | 1 × `GET /playlists/{id}` + `ceil(N/100)` × `GET /playlists/{id}/tracks` | same |
| Search (per debounced query) | 1 × `GET /search` | same |
| Play/pause/next/prev/seek | 0 Web API calls (local `soloist ctl`) | one `PUT /me/player/*` |
| Sound bar release | 0 Web API calls | one `PUT /me/player/volume` (+ device lookup if needed) |
| MPRIS bridge refresh (1 s) | 0 Web API calls; local `soloist ctl now --json` | see guard below |

### Guardrails that prevent request spam

- **MPRIS Web API fallback cadence**: a local Soloist can be polled every
  second cheaply, but `GET /me/player` at 1 Hz is ~86,000 requests/day. The
  bridge clamps `WebApiBackend` polling to **10 s while playing/paused** and
  **60 s while stopped** (`WEB_API_POLL_INTERVAL_FLOOR` /
  `WEB_API_IDLE_POLL_INTERVAL` in `mpris.py`). The first probe is quick so
  external playback shows promptly; local Soloist polling keeps the configured
  interval. The `auto` wrapper still wakes every 5 s while stopped to re-probe
  Soloist locally, but caches the stopped Web API result so `/me/player` itself
  stays on the 60 s cadence.
- **Shared rate-limit guard**: every manager created via
  `PlaylistManager.from_env()` / `from_credentials()` shares
  `$XDG_STATE_HOME/spotify-playlist-manager/rate-limit.json`
  (`SPOTIFY_RATE_LIMIT_PATH` override), pacing requests to Spotify's documented
  180 requests / 30 s window and persisting `Retry-After`/quota cooldowns
  across processes. Spotipy/urllib3 internal 429 retries are disabled so the
  header reaches the guard instead of multiplying requests.
- **Search debounce**: Caelestia waits 350 ms before issuing `ui search`, and
  cancels/supersedes in-flight search output so stale results are dropped.
- **Volume slider throttling**: single command per slider release plus
  in-flight coalescing in `Backend.qml`; Soloist volume is local.
- **Playlist pagination**: uses Spotify's maximum 100-track page size; a
  500-track playlist costs 1 + 5 requests, not 500.
- **State caching in the web app** (when enabled): reuses the playing
  playlist cache while its context id is unchanged and pauses polling when the
  page is idle; the desktop tab does not run the web server (`web.enable =
  false`).

## Logging and reviewing activity

Every moving part writes structured JSON lines to
`$XDG_STATE_HOME/spotify-playlist-manager/logs/spm.log` (default
`~/.local/state/spotify-playlist-manager/logs/spm.log`). The file is created
`0600` in a `0700` directory and rotates at 10 MB with 5 backups. Secrets
(Spotify tokens, client secrets, Soloist API keys, librespot passwords) are
masked by the redaction filter before any handler sees them.

### CLI and log levels

- `spotify-playlist-manager ...` writes **INFO** to the file by default and
  only warnings/errors to stderr.
- `spotify-playlist-manager -v ...` sets both console and file to **DEBUG**
  (includes poll ticks and full ctl/API timings).
- `--log-file PATH` overrides the file; `--no-log-file` disables file logging
  entirely.
- Long-running services (`spotify-playlist-manager-mpris`,
  `spotify-playlist-manager-web`, `spotify-soloist`) and direct
  `python -m spotify_playlist_manager.webapp` launches share the same log file.
  QML actions/errors go to the systemd user journal with an `[spm]` prefix.

### Structured JSON fields

Every line is one JSON object:

```json
{"timestamp":"2026-12-23T01:38:47.513Z","level":"INFO","logger":"spotify_playlist_manager.mpris","component":"mpris","pid":610448,"event":"mpris.state_changed","backend":"SoloistBackend","changed":["PlaybackStatus","Metadata"],"playback_status":"Playing","previous_playback_status":"Paused","track_id":"/com/spotify/track/t4uLU6hMCjMI75M1A2tKUQC","volume":0.97,"loop_status":"Playlist","shuffle":true,"duration_ms":337000}
```

- `timestamp` UTC, `level`, `logger`, `component` (short filter label), `pid`
  (helps correlate short-lived `ui` commands), `event` and event-specific
  fields.
- Errors include an `exception` object with `type`, `message` and `traceback`.
- API calls keep their familiar event text: `"GET me/player"`, `"PUT ..."`,
  with `http_method`, `endpoint`, `status`, `http_status`, `latency_ms`.
- High-frequency ticks (`mpris.poll`, `mpris.refresh`, `webapp.refresh`,
  `soloist.ctl` for `now`/`status`, `rate_limit.wait`) are **DEBUG** so the
  default INFO file stays readable.

### Event map by component

| Component | Representative events |
|---|---|
| `cli` | `cli.command_start`, `cli.command_finish`, `cli.command_exit`, error event `error: ...` |
| `ui` | `ui.command_start` / `ui.command_finish` (`action`, `ui_args`, `result`, `duration_ms`), `ui.playlist_loaded`, `ui.search`, `ui.play_track`, `ui.play_playlist`, `ui.volume_set`, `ui.rating_saved`, `ui.rating_removed`, `ui.sync`, `ui.backend_resolved` |
| `mpris` | `mpris.backend_selected`, `mpris.backend_switched` (runtime auto Web → Soloist upgrade), `mpris.soloist_probe`, `mpris.bridge_starting`, `mpris.dbus_connected`, `mpris.name_acquired` / `mpris.name_released`, `mpris.state_changed`, `mpris.control`, `mpris.control_failed`, `mpris.refresh_failed` / `mpris.refresh_recovered`, `mpris.bridge_stopped` |
| `soloist` | `soloist.start` / `soloist.started`, `soloist.ready`, `soloist.exited`, `soloist.stop`, `soloist.ctl` (controls at INFO; `now`/`status` at DEBUG), `soloist.ctl_failed`, `soloist.setup_api_key` |
| `api` / `user` | every Web API call (`GET ...`) and user mutation/playback control (`playback.*`, `playlist.*`, `tracks.*`) |
| `ui_state` | `ui_state.loaded`, `ui_state.last_playlist_set`, `ui_state.saved`, load/save warnings |
| `auth` / `rate_limit` | `auth.init`, `auth.pkce_init` (cache path + existence), `auth.credentials_init`, `auth.token_used`, `auth.cache_symlink_removed` / `auth.cache_permissions_failed` (warnings), `rate_limit.rate_limited` / `rate_limit.quota_exceeded`, `rate_limit.wait` (DEBUG) |
| `ratings` / `votes` / `export` | `rating.set`, `rating.removed`, `rating.playlist_sync`, `votes.upvote`, `votes.apply`, `export.start` / `export.fetched` / `export.written` |
| `playback` | live watcher changes (`playback.started`, `playback.track_changed`, `playback.paused`, `playback.resumed`, `playback.quota_exceeded`) |
| `webapp` | `webapp.start` / `webapp.stop`, `webapp.page_load`, `webapp.refresh`, `webapp.idle` / `webapp.resumed`, `webapp.play_requested`, `webapp.rating_saved`, `webapp.sync_done` |
| `stream` / `theme` | `stream.start`, `stream.device_registered`, `stream.stop`, `stream.exited`; `theme.loaded`, `theme.invalid_json` |

### Reviewing logs on the host

Follow live activity and service/QML output in one place:

```bash
# All structured events as they happen
tail -f ~/.local/state/spotify-playlist-manager/logs/spm.log

# Pretty-print recent events (optional jq; swap jq for python3 -m json.tool)
tail -n 200 ~/.local/state/spotify-playlist-manager/logs/spm.log \
  | jq -c '{timestamp, level, component, event, action, backend, result, error}'

# Focus on one component or event prefix
grep '"component": "mpris"' ~/.local/state/spotify-playlist-manager/logs/spm.log | tail -n 50
grep '"event": "ui.command_finish"' ~/.local/state/spotify-playlist-manager/logs/spm.log | tail -n 20

# Systemd services + Caelestia QML [spm] lines
journalctl --user -u spotify-soloist \
  -u spotify-playlist-manager-mpris \
  -u spotify-playlist-manager-web \
  -u caelestia -f
```

Summary script for the last N log lines (component/level/event counts, recent
errors, and API request totals):

```bash
python3 - <<'PY'
import collections, json, os
from pathlib import Path

log = Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser() / \
      "spotify-playlist-manager/logs/spm.log"
lines = log.read_text(errors="replace").splitlines()[-2000:]
docs = []
for line in lines:
    try:
        docs.append(json.loads(line))
    except ValueError:
        continue

by_component = collections.Counter(d.get("component", "?") for d in docs)
by_level = collections.Counter(d.get("level", "?") for d in docs)
by_event = collections.Counter(d.get("event", "?") for d in docs)
api = collections.Counter(
    d["event"] for d in docs
    if str(d.get("event", "")).split(" ", 1)[0] in {"GET", "PUT", "POST", "DELETE"}
)
print("components:", by_component.most_common())
print("levels:", by_level.most_common())
print("top events:", by_event.most_common(15))
print("api calls:", api.most_common(15))
for d in docs[-20:]:
    if d.get("level") in {"WARNING", "ERROR"}:
        print(d.get("timestamp"), d.get("component"), d.get("event"), d.get("error", ""))
PY
```

To capture verbose logs for a single command or a short reproduction:

```bash
# one-shot CLI/UI command
spotify -v ui volume 50

# restart a service with debug logging in the file (or run manually)
systemctl --user restart spotify-playlist-manager-mpris
# default file level is INFO; for DEBUG diagnostics run in the foreground:
spotify-playlist-manager -v mpris --backend auto
```

## JSON `ui` command surface

Run through the wrapper (`spotify ui ...`) or directly
(`spotify-playlist-manager ui ...`). Every command prints one JSON document.

```bash
spotify ui playlists [--refresh]      # cached playlist list + last_playlist_id
spotify ui playlist <ref> [--refresh] # cached playlist summary + tracks (with ratings)
spotify ui search "query" --limit 40 # track search
spotify ui play <track> [--playlist <ref> --position N]
spotify ui play-playlist <ref>
spotify ui volume <0-100>            # Spotify playback volume
spotify ui shuffle [off|shuffle|smart|smart_recs]  # query or set shuffle mode
spotify ui rate 8 --track-json '{...}'
spotify ui rate-current 9
spotify ui ratings --limit 100
spotify ui remove-rating <track-id>
spotify ui sync <playlist> [--dry-run]
spotify ui now
spotify ui artwork <url> [<url> ...]  # cache artwork and return file:// URIs
```

### Shuffle modes

`spotify ui shuffle` (no argument) returns the current mode plus whether a
playlist is playing. `ui shuffle off|shuffle` uses Soloist's binary shuffle
flag. `smart` and `smart_recs` require a playing playlist and Soloist:

- `smart` orders the playlist by a rating-weighted shuffle (higher-rated songs
  are more likely to come sooner, every song plays once per cycle) and excludes
  the current track.
- `smart_recs` also mixes in recommendations from the user's Spotify top tracks
  and locally rated songs (rating >= 8) that are not already in the playlist.

Smart plans are stored in
`$XDG_STATE_HOME/spotify-playlist-manager/shuffle-plan.json`. The MPRIS bridge
(the always-running playback daemon) calls the coordinator on each poll and
keeps one track ahead in Soloist's manual queue via `soloist ctl add-to-queue`.
The playlist remains the playing context, so current playback is not restarted;
switching playlists or turning shuffle off deactivates the plan. Soloist's
local API cannot toggle Spotify's native Smart Shuffle
(`context_enhancement = RECOMMENDATION`, sent only by official Spotify clients),
so these smart modes are local behaviours rather than Spotify's own rec engine.
The Caelestia player bar exposes them through its shuffle button menu.

### Artwork cache

`spotify ui artwork <url> ...` downloads Spotify artwork into
`$XDG_CACHE_HOME/spotify-playlist-manager/artwork` (override
`SPM_ARTWORK_CACHE_DIR`) and returns a `{url: file://...}` map; only
`https://*.scdn.co` and `https://*.spotifycdn.com` URLs are accepted. The MPRIS
bridge resolves `mpris:artUrl` the same way and omits it when a download fails,
so Caelestia/Quickshell never fetches artwork over Qt's network stack. This is
a workaround for Qt 6.12.0 crashing in `QHttp2ProtocolHandler` while parsing
HTTP/2 image responses; `ui now` likewise returns the current track's local
`image_url`. The Caelestia Spotify tab sends all image URLs through
`backend.artFor(...)`, which batches `ui artwork` calls and only binds local
`file://` sources to QML `Image` elements.

### Data sources and caching

Playback and now-playing data come from Soloist's local API when it is
reachable (`mpris.SoloistBackend`, `ui now`, controls, volume, current
playlist context, queue lookahead); those reads never spend Spotify Web API
quota. The Web API is used only for library reads and playlist mutations, and
all library reads go through `LibraryService`
(`spotify_playlist_manager/library.py`):

- `ui playlists` and `ui playlist <ref>` cache payloads for 30 minutes by
  default in `$XDG_CACHE_HOME/spotify-playlist-manager/ui-cache.json`
  (override `SPM_UI_CACHE_PATH`, entries capped at 64).
- `top_tracks` (used by `smart_recs` shuffle) is cached for 6 hours.
- `search` is cached for 5 minutes (`--refresh` bypasses; cache key includes
  query and limit).
- A failed fetch (including a 429 `RateLimitCooldownError`) falls back to the
  stale cached payload; ratings are re-applied from `ratings.json` on cache
  hits. `ui sync`, `ratings sync`, and the web app's **Sync ratings** action
  update the cached playlist track order after a successful rewrite; CLI
  playlist mutations (`add`, `remove`, `move`, `up`, `down`, `create`,
  `delete`, `votes apply`) invalidate the affected cached entries instead of
  leaving stale data.
- Smart shuffle reads the playing playlist and top tracks through the same
  cache, so applying a smart mode does not re-fetch the playlist or top tracks
  each time.
- The web app's playing-playlist view also reads through `LibraryService`
  (reusing the 30-minute cache and stale fallback), while still keeping the
  current playlist in page state for as long as its context id is unchanged.

The tab's refresh buttons pass `--refresh` to bypass the freshness check for
the current playlist or search results. The web app's **Sync ratings** button
also updates the cached playlist order after a successful rewrite. The
shared rate-limit guard also fails fast with `RateLimitCooldownError` when the
wait exceeds 5 seconds (for example Spotify's multi-hour `QUOTA_EXCEEDED`
window), so the UI shows the retry delay instead of hanging on “Loading
playlists...”.

## NixOS / Home Manager integration

```nix
services.spotify-playlist-manager = {
  enable = true;
  envFile = config.age.secrets.spotify-env.path; # SPOTIFY_CLIENT_ID/SECRET/REDIRECT_URI
  web.enable = false;                            # desktop tab calls the JSON CLI directly

  soloist = {
    enable = true;
    binary = "/home/me/.local/bin/soloist";       # official build, not vendored
    apiKeyFile = config.age.secrets.soloist-api-key.path; # SOLOIST_API_KEY=spak_...
    deviceName = "Spm-Soloist";
  };

  mpris = {
    enable = true;
    backend = "auto";   # Soloist local when reachable; Web API fallback is clamped
    identity = "Spotify";
  };

  customClient = {
    enable = true;      # `spotify` wrapper exports SOLOIST_BINARY/SOLOIST_DATA_DIR
    desktopEntry.enable = true;
  };
};
```

The module sets `SOLOIST_BINARY`/`SOLOIST_DATA_DIR` for the MPRIS service and
`spotify` wrapper, and passes `PIPEWIRE_CONFIG_DIR` + `LD_LIBRARY_PATH` to the
Soloist service so its bundled audio driver can open PipeWire on NixOS.

When `envFile` is unset and individual `credentials.*` options are supplied,
the module writes `/run/spotify-playlist-manager/.env` in a `0700` directory
with mode `0600` (under `umask 077`).

### State and cache files

| Path | Purpose |
|---|---|
| `${XDG_CACHE_HOME}/spotify-playlist-manager/token` | Spotipy OAuth token cache (owner-only `0600`; override `SPOTIFY_CACHE_PATH`) |
| `${XDG_DATA_HOME}/spotify-playlist-manager/ratings.json` | Rating history/averages (override `SPM_RATINGS_DB`) |
| `${XDG_STATE_HOME}/spotify-playlist-manager/ui-state.json` | Last used playlist (`last_playlist_id`; override `SPOTIFY_UI_STATE_PATH`) |
| `${XDG_STATE_HOME}/spotify-playlist-manager/shuffle-plan.json` | Smart shuffle plan (override `SPM_SHUFFLE_STATE_PATH`) |
| `${XDG_CACHE_HOME}/spotify-playlist-manager/ui-cache.json` | Cached `ui playlists` / `ui playlist` responses (override `SPM_UI_CACHE_PATH`) |
| `${XDG_STATE_HOME}/spotify-playlist-manager/rate-limit.json` | Shared pacing/429 cooldown state (override `SPOTIFY_RATE_LIMIT_PATH`) |
| `${XDG_STATE_HOME}/spotify-playlist-manager/logs/spm.log` | Structured API/event logs |
| `${XDG_CACHE_HOME}/spotify-playlist-manager/artwork` | Cached album/playlist artwork files (override `SPM_ARTWORK_CACHE_DIR`) |
| `${XDG_DATA_HOME}/soloist` | Soloist device identity, session, WS port files (override `SOLOIST_DATA_DIR`) |
| `${XDG_CACHE_HOME}/soloist` | Soloist track cache (override `SOLOIST_CACHE_DIR`) |

The OAuth token cache is created/tightened to `0600` (new parent directories
are `0700`); a symlink at the cache path is removed and logged as
`auth.cache_symlink_removed` rather than followed.

## Troubleshooting

- **Track plays then pauses at `0:00`**: run Soloist with `-v`; look for
  `PipeWire client.conf not found` / `libpipewire-0.3.so.0` and
  `playback_error_audio_driver`. The service must inherit
  `PIPEWIRE_CONFIG_DIR` and `LD_LIBRARY_PATH` from the module (fixed upstream
  in `d6ddc98`).
- **Soloist logs `login failed: make sure the API key is valid` on boot**:
  the user service can start before DNS/network is ready, and Soloist only
  attempts login once. The module's `spotify-soloist-prestart` waits up to 60 s
  for `accounts.spotify.com` to resolve (and retries via systemd if it fails)
  before starting Soloist; restart `spotify-soloist` after updating from an
  older generation that lacked the prestart wait. The MPRIS auto backend
  switches to Soloist on its next probe once login succeeds.
- **`Spm-Soloist` is not shown by the phone app**: the daemon binds a random
  TCP pairing port each launch; allow it through the firewall (dynamic rule
  service in the NixOS config) and pair once from a Spotify app on the same
  LAN. Pairing credentials then persist across restarts.
- **MPRIS uses Web API instead of Soloist**: check the MPRIS service
  environment contains `SOLOIST_BINARY`, and `spm.log` has
  `"event": "mpris.backend_selected", "backend": "soloist"` (or run
  `journalctl --user -u spotify-playlist-manager-mpris -f`) rather than
  `"backend": "web"`. With `backend = "auto"` a startup probe that loses the
  race with Soloist logs `"backend": "web"` once and then switches at runtime
  with `mpris.backend_switched` (local probes every ~5 s) instead of staying on
  `/me/player`; use `-v` for `mpris.soloist_probe` details if it never switches.
- **Stuck on “Loading playlists...” / UI hangs for hours**: old builds blocked
  inside `RateLimitGuard.acquire` for the full `Retry-After` (a `QUOTA_EXCEEDED`
  window can be hours). The guard now raises `RateLimitCooldownError` after
  5 seconds and cached responses are served instead; check
  `spm.log` for `rate_limit.fail_fast` / `ui.playlists_cache_fallback` and wait
  for the reported retry time or use cached data. Delete
  `~/.cache/spotify-playlist-manager/ui-cache.json` only if the cache is corrupt.
- **High API request counts**: inspect `spm.log` as shown above; typical
  desktop use should show playlist/search metadata calls and almost no
  `/me/player` calls while Soloist is active. Reopening the tab should log
  `ui.playlists_cache_hit`, not an API request; the sidebar refresh button
  forces one via `--refresh`.
- **Volume slider disabled**: it needs an active MPRIS player with volume
  support; start playing a track first.
- **Quickshell/Caelestia crashes in `QHttp2ProtocolHandler` / `QNetworkAccessManager`**:
  Qt 6.12.0 segfaults on some remote HTTP/2 image responses. Check MPRIS
  `mpris:artUrl` is a `file://` path from the artwork cache and that the
  Spotify tab shows cached art; `ui artwork` only allows Spotify CDN hosts and
  returns `""` on failures (no remote fallback). Old remote links in logs are
  expected until a track/UI refresh.

## Development

- Offline tests: `nix develop --command python -m pytest -q`.
- Build package (including inherited Caelestia assets):
  `nix build .#default`.
- QML assets are copied from `caelestia/` by `nix/default.nix`; downstream
  configs consume them via the package output rather than vendoring copies.
