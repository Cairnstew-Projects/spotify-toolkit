# Desktop client, Caelestia tab & API budget

This document covers the desktop-facing side of `spotify-playlist-manager`:
the Caelestia dashboard tab, MPRIS bridge, Soloist playback, the Spotify
volume bar, and how the stack keeps Spotify Web API traffic small.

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
  interval.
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

### Inspecting request counts

API calls are logged to `$XDG_STATE_HOME/spotify-playlist-manager/logs/spm.log`
as JSON events (`GET ...`, `PUT ...`, `event`, `latency_ms`, `status`). For
example, to count the last 2000 API events:

```bash
python3 - <<'PY'
import collections, json, os
from pathlib import Path
log = Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser() / \
      "spotify-playlist-manager/logs/spm.log"
counts = collections.Counter()
for line in log.read_text(errors="replace").splitlines()[-2000:]:
    try:
        event = json.loads(line).get("event", "")
    except ValueError:
        continue
    if event.split(" ", 1)[0] in {"GET", "PUT", "POST", "DELETE"}:
        counts[event] += 1
for event, count in counts.most_common(10):
    print(f"{count:5d}  {event}")
PY
```

## JSON `ui` command surface

Run through the wrapper (`spotify ui ...`) or directly
(`spotify-playlist-manager ui ...`). Every command prints one JSON document.

```bash
spotify ui playlists                 # playlists + last_playlist_id
spotify ui playlist <ref>            # playlist summary + tracks (with ratings)
spotify ui search "query" --limit 40 # track search
spotify ui play <track> [--playlist <ref> --position N]
spotify ui play-playlist <ref>
spotify ui volume <0-100>            # Spotify playback volume
spotify ui rate 8 --track-json '{...}'
spotify ui rate-current 9
spotify ui ratings --limit 100
spotify ui remove-rating <track-id>
spotify ui sync <playlist> [--dry-run]
spotify ui now
```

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

### State and cache files

| Path | Purpose |
|---|---|
| `${XDG_CACHE_HOME}/spotify-playlist-manager/token` | Spotipy OAuth token cache |
| `${XDG_DATA_HOME}/spotify-playlist-manager/ratings.json` | Rating history/averages (override `SPM_RATINGS_DB`) |
| `${XDG_STATE_HOME}/spotify-playlist-manager/ui-state.json` | Last used playlist (`last_playlist_id`) |
| `${XDG_STATE_HOME}/spotify-playlist-manager/rate-limit.json` | Shared pacing/429 cooldown state |
| `${XDG_STATE_HOME}/spotify-playlist-manager/logs/spm.log` | Structured API/event logs |
| `${XDG_DATA_HOME}/soloist` | Soloist device identity, session, WS port files |
| `${XDG_CACHE_HOME}/soloist` | Soloist track cache |

## Troubleshooting

- **Track plays then pauses at `0:00`**: run Soloist with `-v`; look for
  `PipeWire client.conf not found` / `libpipewire-0.3.so.0` and
  `playback_error_audio_driver`. The service must inherit
  `PIPEWIRE_CONFIG_DIR` and `LD_LIBRARY_PATH` from the module (fixed upstream
  in `d6ddc98`).
- **`Spm-Soloist` is not shown by the phone app**: the daemon binds a random
  TCP pairing port each launch; allow it through the firewall (dynamic rule
  service in the NixOS config) and pair once from a Spotify app on the same
  LAN. Pairing credentials then persist across restarts.
- **MPRIS uses Web API instead of Soloist**: check the MPRIS service
  environment contains `SOLOIST_BINARY`, and the log has
  `MPRIS backend: soloist (...)` rather than `MPRIS backend: Spotify Web API`.
- **High API request counts**: inspect `spm.log` as shown above; typical
  desktop use should show playlist/search metadata calls and almost no
  `/me/player` calls while Soloist is active.
- **Volume slider disabled**: it needs an active MPRIS player with volume
  support; start playing a track first.

## Development

- Offline tests: `PYTHONPATH=. nix develop --command pytest -q`.
- Build package (including inherited Caelestia assets):
  `nix build .#default`.
- QML assets are copied from `caelestia/` by `nix/default.nix`; downstream
  configs consume them via the package output rather than vendoring copies.
