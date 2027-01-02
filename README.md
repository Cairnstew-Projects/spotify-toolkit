# Spotify Toolkit

`spotify-toolkit` is a Spotify playlist, ratings, playback and desktop
integration toolkit. It combines:

- a thin, friendly Python wrapper + CLI around the [Spotify Web API](https://developer.spotify.com/documentation/web-api)
  for playlist/track editing, search, export, ratings and votes;
- a **local-first playback bridge** for [Spotify Soloist](https://developer.spotify.com/personal/documentation/soloist/)
  and MPRIS (now-playing, queue lookahead, transport/volume/shuffle controls)
  used by Caelestia and other desktop shells;
- a JSON `ui` command surface, Caelestia dashboard-tab QML assets, smart
  shuffle modes and a NiceGUI rating web app;
- a Nix flake: package, NixOS module, Home Manager module, `spotify` client
  wrapper and Caelestia asset copy.

The repository was renamed from `spotify-playlist-manager`; the Python
distribution, console scripts (`spotify-playlist-manager`), Nix options
(`services.spotify-playlist-manager`), systemd units and XDG state/cache
directories intentionally keep the old name for compatibility.

## Documentation

- [Architecture](docs/architecture.md) — components, local-first playback vs
  cached Web API library split, state/cache paths, Nix outputs and automation.
- [Desktop client, Caelestia tab & API budget](docs/desktop-client.md) — the
  dashboard tab, MPRIS/Soloist backends, request accounting, logging and
  troubleshooting.
- [Contributing](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) — development
  checks, design rules and automation guidance.

## Why this exists

The Spotify Web API is powerful but fiddly: three auth flows, token caches,
100-track call limits, five different ways to spell a track ID, nested JSON
everywhere. On top of that, desktop shells want local playback state without
burning the personal API quota. This project gives you a tested foundation for
both: `PlaylistManager` for the API, and Soloist/MPRIS + cached `LibraryService`
reads for the desktop layer.

## Features

- **One-line authentication** — `PlaylistManager.from_env()` reads
  `SPOTIFY_*` env vars and opens your browser once; tokens are cached and
  refreshed automatically.
- **Flexible references everywhere** — pass a playlist or track as a Spotify
  URL, a `spotify:track:...` URI, or a bare ID.
- **Easy playlist operations** — create, update, rename, delete, list, show,
  clear.
- **Easy track operations** — add (with automatic 100-track chunking),
  remove, replace, reorder, and move-up/move-down/move-to-top/bottom — all by
  index or by any track reference, plus search and single-track resolution.
- **Typed models** — `Playlist`, `Track`, `NowPlaying` and `PlaybackContext`
  dataclasses with `from_spotify()` / `from_dict()` / `to_dict()` helpers.
- **Local-first playback & desktop integration** — Soloist `ctl`/WebSocket
  backend when reachable, MPRIS D-Bus bridge, Caelestia dashboard tab, local
  artwork cache and JSON `ui` commands.
- **Ratings & smart shuffle** — atomic JSON rating history/averages, playlist
  sync by rating, NiceGUI web app and rating-weighted `smart`/`smart_recs`
  shuffle plans queued through Soloist.
- **API-quota guardrails** — shared rate-limit cooldown state, fail-fast
  `RateLimitCooldownError`, stale-cache fallback and 30 min/6 h/5 min library
  response caches (`LibraryService`).
- **Batteries included** — CLI, Nix dev shell, NixOS/Home Manager modules and
  a live-verification script (`scripts/verify_moves_live.py`).

## Setup

Create a Spotify app at <https://developer.spotify.com/dashboard> and note its
Client ID and Client Secret. Under *Edit Settings* add the redirect URI you
use (the default is `http://127.0.0.1:8877/callback`).

Then:

```bash
cp .env.example .env        # fill in SPOTIFY_CLIENT_ID etc.
```

To use the packaged CLI without a local checkout:

```bash
nix run github:Cairnstew-Projects/spotify-toolkit -- --help
nix profile install github:Cairnstew-Projects/spotify-toolkit
```

### Nix (recommended here)

```bash
nix develop                # drops you into a shell with python + spotipy
```

#### direnv + VS Code notebooks

The repo includes `.envrc` (use `direnv allow` once) so entering the directory
loads the Nix dev shell automatically:

```bash
direnv allow
python -c 'import spotipy, ipykernel, jupyterlab'   # from the loaded shell
```

The dev shell includes the full notebook stack (`ipykernel`, `ipywidgets`,
`jupyterlab`, `notebook`, `nbformat`, `nbconvert`, `pandas`, `matplotlib`).
For VS Code:

- Install the recommended extensions (`.vscode/extensions.json`):
  `ms-python.python`, `ms-toolsai.jupyter`, `mkhl.direnv`.
- `.vscode/settings.json` points the Python interpreter at the stable
  `.direnv/python` link created by direnv; open `examples/feature_tour.ipynb`
  and pick that interpreter/kernel.
- Launch VS Code in the environment (`code .` from the direnv-loaded shell, or
  with the direnv extension active) so terminal and notebook both see it.

For the browser UI: `jupyter lab examples/feature_tour.ipynb`.

### Or plain pip

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
```

## Quickstart

```python
from spotify_playlist_manager import PlaylistManager

mgr = PlaylistManager.from_env()          # opens browser the first time only

print(mgr.me()["display_name"])

# Create and fill a playlist
playlist = mgr.create_playlist(
    "Morning Run",
    public=False,
    description="Tempo tracks for a run",
)
mgr.add_tracks(playlist.id, [
    "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
    "spotify:track:7ouMYWpwJ422jRcDASZB7P",
    "0qanabqE3D3LmvKoP30H9q",            # bare track id works too
])

# Move tracks around — by index or by track reference
mgr.move_up(playlist.id, 2)                       # move 3rd song one slot earlier
mgr.move_down(playlist.id, "spotify:track:7ouMYWpwJ422jRcDASZB7P")
mgr.move_track(playlist.id, 0, 4)                 # move first song to 5th
mgr.move_to_top(playlist.id, 3)
mgr.move_to_bottom(playlist.id, "spotify:track:4uLU6hMCjMI75M1A2tKUQC")

# Move a song N slots
mgr.move_up(playlist.id, 4, amount=3)

# Read it back
p = mgr.playlist(playlist.id, fetch_tracks=True)
for track in p.tracks:
    print(track)                          # "Instant Crush — Daft Punk"

# Move the first track to third position
mgr.reorder_tracks(p.id, range_start=0, insert_before=2)

# Dump every playlist + its tracks to JSON (see: export.py)
from spotify_playlist_manager.export import export_playlists_to_file
export_playlists_to_file(mgr, "playlists-export.json")

# Tidy up
mgr.remove_tracks(p.id, ["spotify:track:7ouMYWpwJ422jRcDASZB7P"])
mgr.clear(p.id)
mgr.delete(p.id)
```

### Live playback (currently playing)

Read what the authenticated user is playing right now — on **any** active
device (phone, desktop app, Connect speaker), including the device, progress,
shuffle/repeat state and the playback **context** (which playlist, album, or
artist it is playing from). Requires the `user-read-currently-playing` and
`user-read-playback-state` scopes (already in the default scope set).

```python
snapshot = mgr.now_playing()          # NowPlaying | None (None = nothing playing)
if snapshot:
    print(snapshot.track)             # "Instant Crush — Daft Punk"
    print(snapshot.device_name)       # "Kitchen" (or "iPhone", etc.)
    print(snapshot.is_playing, snapshot.progress_ms, snapshot.shuffle)
    print(snapshot.context.type)      # "playlist" | "album" | "artist" | ...
    print(snapshot.context.uri)       # "spotify:playlist:<id>"
    print(snapshot.context_playlist_id)  # bare playlist id, or ""
    snapshot.to_dict()                # JSON-ready dict
```

#### The full playlist that's playing

The playback context identifies the playing playlist authoritatively, so no
scanning of your library is needed:

```python
from spotify_playlist_manager.live import current_playlist, current_playlist_id

playlist_id = current_playlist_id(mgr)       # "" if playing from an album/radio
playlist = current_playlist(mgr)             # Playlist with every track loaded
# or simply:
playlist = mgr.current_playlist()

if playlist:
    print(playlist.name, len(playlist.tracks))
    for i, track in enumerate(playlist.tracks, 1):
        mark = "▶" if track.id == mgr.now_playing().track.id else " "
        print(f"{mark}{i:>3}. {track}")
```

CLI:

```bash
python cli.py now                 # current track + device + playing-from context
python cli.py now --playlist      # ...plus the full playlist with ▶ on the current track
python cli.py now --watch         # poll for changes (track/device/shuffle/context)
```

#### Watching live changes

Spotify has no push events, so the watcher polls:

```python
from spotify_playlist_manager.live import watch_now_playing, blocks_until_change

for now in watch_now_playing(mgr, interval=3):
    if now is None:
        print("playback stopped")
    else:
        print(now.track, "on", now.device_name, "from", now.context.type)

# Or block until the next track (useful for scripting):
next_track = blocks_until_change(mgr, timeout=300)
```

`watch_now_playing` yields only on changes — track, play/pause, device,
shuffle/repeat, and playback context (e.g. switching playlists). Rate-limit
(429) responses are retried without being mistaken for "playback stopped".
The old `spotify_playlist_manager.player` import path still works as a
compatibility shim.

### Web app (NiceGUI)

A small NiceGUI webapp rates the currently playing song from 1 to 10 and
shows the current playlist:

```bash
python -m spotify_playlist_manager.webapp
# or
spotify-playlist-manager web
# options: --host 127.0.0.1 --port 8080 --poll-interval 10 --no-browser
```

With direnv active, entering this repo auto-starts the web UI in the
background via `scripts/webui.sh` (no duplicate instances; PID/log under
`.direnv/`). Manage it manually with:

```bash
scripts/webui.sh start|stop|restart|status
```

It polls the library's live playback helpers (through the shared rate-limit
guard) and pauses Spotify polling automatically after no page interaction
(mouse/keyboard/touch) for 60 seconds (`--idle-timeout`, 0 disables), resuming
when you interact again. Clicking a track in the current playlist selects it
for rating and plays it *inside that playlist context* on the currently active
Spotify device (using `PlaylistManager.play_playlist_track()` with the playlist
`context_uri` + track offset, so the playlist stays active); you can also pick
it to rate. The UI uses a dark theme with the current playlist in a scrollable
pane to the right of the playback and rating panels. Rating
a song again appends to its history; the global rating is the average of all
submitted scores. The **Sync ratings** button reorders the current Spotify
playlist from best average rating to worst, with unrated tracks kept below
all rated tracks (ties preserve playlist order).

Each rating event also records context metadata: UTC timestamp + epoch,
previously observed song ids/tracks, the current playback snapshot (device,
progress, shuffle/repeat, playback context), playlist id/name/owner/position,
and the rating source.

Ratings are stored in a clean, human-readable JSON database at
`~/.local/share/spotify-playlist-manager/ratings.json` (override with
`SPM_RATINGS_DB` or `--db`) keyed by Spotify track id. The store reloads
external edits and serializes writes with a sibling lock file, so the
long-running web app, the Caelestia tab and CLI commands see each other's
ratings without overwriting them:

```json
{
  "version": 2,
  "ratings": {
    "4uLU6hMCjMI75M1A2tKUQC": {
      "name": "Instant Crush",
      "artists": ["Daft Punk"],
      "album": "Random Access Memories",
      "uri": "spotify:track:4uLU6hMCjMI75M1A2tKUQC",
      "duration_ms": 337000,
      "rating": 7.5,
      "history": [
        {
          "rating": 9,
          "rated_at": "2026-12-20T12:00:00+00:00",
          "metadata": {
            "source": "webapp",
            "rated_at_epoch": 1797818400.123,
            "previous_track_id": "5W3cjX2J3tjhG8zb6u0qHn",
            "previous_track_ids": ["5W3cjX2J3tjhG8zb6u0qHn"],
            "playback": {"device_name": "Kitchen", "progress_ms": 42000},
            "playlist": {"id": "...", "name": "Road Trip", "owner": "Sean"},
            "playlist_position": 2
          }
        },
        {"rating": 6, "rated_at": "2026-12-20T12:05:00+00:00", "metadata": {}}
      ],
      "rated_at": "2026-12-20T12:00:00+00:00",
      "updated_at": "2026-12-20T12:05:00+00:00"
    }
  }
}
```

The same sync is available from the CLI:

```bash
spotify-playlist-manager ratings list
spotify-playlist-manager ratings sync <playlist>            # reorder on Spotify
spotify-playlist-manager ratings sync <playlist> --dry-run  # preview order
```

### Desktop UI JSON surface (Caelestia dashboard tab)

`spotify-playlist-manager ui` is a small JSON command surface intended for
desktop shells that want to drive the manager without a web server. Each
command prints one JSON document to stdout; tracks include their current
rating (`rating`, `rating_count`, `rating_text`) and artwork URL:

The same commands are documented in [docs/desktop-client.md](docs/desktop-client.md),
including the Caelestia playlist filters, last used playlist, Spotify volume
sound bar, and the API request guardrails.

```bash
spotify-playlist-manager ui playlists
spotify-playlist-manager ui playlist <playlist>
spotify-playlist-manager ui search "instant crush" --limit 20
spotify-playlist-manager ui play <track-uri> [--playlist <playlist> --position N]
spotify-playlist-manager ui play-playlist <playlist>
spotify-playlist-manager ui volume <0-100>
spotify-playlist-manager ui shuffle [off|shuffle|smart|smart_recs]
spotify-playlist-manager ui rate 8 --track-json '{"id":"...","name":"..."}'
spotify-playlist-manager ui rate-current 9
spotify-playlist-manager ui ratings --limit 100
spotify-playlist-manager ui remove-rating <track-id>
spotify-playlist-manager ui sync <playlist> [--dry-run]
spotify-playlist-manager ui now
spotify-playlist-manager ui artwork <url> [<url> ...]
```

Playback commands prefer a reachable Soloist daemon (`--backend auto`) and
fall back to the Spotify Web API; rating commands write the same JSON database
as the web app and CLI.

`ui playlists` includes `last_playlist_id` (persisted in
`$XDG_STATE_HOME/spotify-playlist-manager/ui-state.json`; override
`SPOTIFY_UI_STATE_PATH`); loading a playlist,
starting playlist playback, or playing a track with `--playlist` updates it.
The Caelestia dashboard tab uses it to open the last used playlist by default,
and its sidebar supports filtering playlists by text/visibility plus sorting by
last used, name, or track count. The player bar includes a Spotify-specific
volume sound bar backed by `ui volume` (Soloist local when available, otherwise
the Web API with a single request per slider release). See
[docs/desktop-client.md](docs/desktop-client.md) for the full desktop guide,
logging/event reference, and request-budget details.

Artwork is cached to local files under
`$XDG_CACHE_HOME/spotify-playlist-manager/artwork` by `ui artwork` (and by the
MPRIS bridge for `mpris:artUrl`). Clients load the returned `file://` URIs
instead of remote image URLs: Qt 6.12.0 can crash in its HTTP/2 stack while
fetching remote images. `ui now` also reports the current track's cached local
`image_url`.

`ui shuffle` adds shuffle modes for playlist playback. Soloist only exposes a
binary shuffle flag and does not implement Spotify's Connect `set_options`
Smart Shuffle command, so `smart` builds a rating-weighted order of the playing
playlist and `smart_recs` mixes in recommendations from the user's top tracks
and highly rated songs (excluding tracks already in the playlist). Smart plans
live in `$XDG_STATE_HOME/spotify-playlist-manager/shuffle-plan.json` (override
`SPM_SHUFFLE_STATE_PATH`); the long running MPRIS service keeps one track
queued ahead with `soloist ctl add-to-queue` as tracks change, so the playlist
context is preserved.

Web API library reads go through `LibraryService`
(`spotify_playlist_manager/library.py`): `ui playlists` and `ui playlist` cache
their JSON responses for 30 minutes in
`$XDG_CACHE_HOME/spotify-playlist-manager/ui-cache.json` (override
`SPM_UI_CACHE_PATH`), `smart_recs` top tracks cache for 6 hours, and search
caches for 5 minutes, so reopening the Caelestia tab does not hit the Spotify
API every time. Pass `--refresh` (the tab's refresh button does) to bypass the
freshness check; if the API is rate-limited or fails, the command returns the
stale cached payload instead of hanging. `smart`/`smart_recs` shuffle and
`ui sync` reuse/update the same cache; CLI playlist edits (`add`, `remove`,
`move`, `up`, `down`, `create`, `delete`, `votes apply`), `ratings sync`,
and the web app's **Sync ratings** action invalidate or refresh the affected
cached entries so the desktop tab does not show stale data. The web app also
reads its playing-playlist view through `LibraryService`, reusing the same
cache and stale fallback across restarts. Long 429
cooldowns fail fast with the retry time rather than
blocking the UI process.

### Structured logging

Every CLI/UI command, API request, playback backend, MPRIS poll/control,
Soloist `ctl` call, rating write, web-app action and service lifecycle writes
a structured JSON line to
`$XDG_STATE_HOME/spotify-playlist-manager/logs/spm.log` (rotating, secret
redaction included). Pass `-v` for DEBUG diagnostics (poll ticks and timings);
QML errors/actions also appear in the user journal with an `[spm]` prefix. See
[Logging and reviewing activity](docs/desktop-client.md#logging-and-reviewing-activity)
for the field reference, event map and review scripts.

### Spotify Soloist (optional headless client)

Spotify Soloist is an official headless Spotify Connect player. Its binary is
**not** vendored here (Spotify asks users to download official builds and not
redistribute them; builds expire after 90 days):

```bash
# download official build from the Soloist docs, then:
export SOLOIST_BINARY=/path/to/soloist
spotify-playlist-manager soloist setup-api-key          # reads key from stdin/env
spotify-playlist-manager soloist status
spotify-playlist-manager soloist now --json
```

`soloist setup-api-key` error messages and logs redact the API key.

The Python library exposes `SoloistDevice` (start/stop daemon, discover the
local WebSocket endpoint, `soloist ctl` wrappers, and conversion of Soloist
`playback_state` to `NowPlaying`), plus `soloist_status`, `setup_api_key`, and
`now_playing_from_soloist`. Control subcommands are also available via the CLI:
`soloist play|pause|next|prev|seek|volume|shuffle|repeat|add-to-queue|activate|deactivate`.

#### NixOS module / custom client

`services.spotify-playlist-manager` can also configure Soloist and the web app
as systemd services, and install a `spotify` wrapper combining Soloist + the
playlist manager CLI + web UI:

```nix
services.spotify-playlist-manager = {
  enable = true;
  envFile = "/run/secrets/spotify.env";
  customClient.enable = true;
  soloist = {
    enable = true;
    binary = "/path/to/official/soloist";   # not vendored by Nix
    deviceName = "Kitchen speaker";
    apiKeyFile = "/run/secrets/soloist.env"; # contains SOLOIST_API_KEY=...
  };
  web.enable = true;
  web.port = 8080;
};
```

When `envFile` is unset and individual `credentials.*` options are given, the
module writes `/run/spotify-playlist-manager/.env` in a `0700` directory with
mode `0600` (under `umask 077`).

The wrapper is also exposed as the flake package `nix build .#spotify-client`.
The Soloist daemon needs the user's audio session; set `soloist.user = "seanc"`
for a system service, or leave it null for a systemd user service.

### Home Manager module + Caelestia client replacement

For desktop users (including Caelestia/Hyprland setups) the flake exposes a
Home Manager module that installs the `spotify` client replacement, runs
Soloist / the web UI / the MPRIS bridge as systemd user services, and can
follow Caelestia's dynamic Material You palette:

```nix
inputs.spotify-playlist-manager.url = "github:Cairnstew-Projects/spotify-toolkit";

imports = [ inputs.spotify-playlist-manager.homeManagerModules.default ];

services.spotify-playlist-manager = {
  enable = true;
  envFile = config.age.secrets.spotify-env.path;   # SPOTIFY_* (never in the store)

  soloist = {
    enable = true;
    binary = "/home/me/bin/soloist";               # official build, not vendored
    # apiKeyFile = config.age.secrets.soloist-env.path; # SOLOIST_API_KEY=spak_...
    deviceName = "Spm-Soloist";
  };

  web = {
    enable = true;
    host = "127.0.0.1";
    port = 8080;
    # Caelestia's stable dynamic-theme pointer (exported as CAELESTIA_THEME_FILE):
    themeFile = "/home/me/.config/caelestia/theme/current.json";
  };

  # Expose the client as an MPRIS player so Caelestia's media card/bar can
  # show and control it (using Soloist's local API when available).
  mpris = {
    enable = true;
    backend = "auto";       # soloist when reachable, else Spotify Web API
    identity = "Spotify";   # match Caelestia services.defaultPlayer
  };

  customClient = {
    enable = true;          # installs the `spotify` wrapper
    desktopEntry.enable = true;
  };
};
```

- The package ships the Caelestia dashboard-tab assets and shell patch helper
  under `$out/share/spotify-playlist-manager/caelestia/` (`Spotify.qml`,
  `spotify/*.qml`, `patch_shell.py`) so downstream configs inherit them rather
  than keeping copies.
- Playback on the Web API picks an active device, or otherwise transfers to the
  configured Soloist device / first available Connect device instead of
  failing with "no active device". If Soloist is running but not paired yet,
  connect to its device name (e.g. `Spm-Soloist`) once from a Spotify app.
- The `spotify` wrapper (`nix/spotify-client.nix`) subcommands: `spotify`
  (start web UI), `spotify open [url]`, `spotify mpris …`, `spotify cli …`,
  `spotify soloist …`. The desktop entry launches the client replacement and
  appears in Caelestia's launcher as "Spotify".
- **Theming:** `web.themeFile` (or `SPM_THEME_FILE` / `CAELESTIA_THEME_FILE`
  / the default Caelestia pointer) makes the NiceGUI page render with the
  Caelestia palette; it is re-read on each page load, so switching wallpaper
  or scheme and reloading picks up the new colours. Flat JSON themes with
  `background`/`surface`/`primary`/`text`/`mode` also work.
- **MPRIS:** `spotify-playlist-manager mpris` exposes
  `org.mpris.MediaPlayer2.spotify_playlist_manager` with playback state,
  metadata, position, shuffle/repeat/volume and transport controls. With
  `backend = "auto"` it uses Soloist's local `ctl` when reachable (no Web API
  quota), falling back to the Web API and automatically switching to Soloist
  once it becomes reachable. Set Caelestia's
  `my.programs.caelestia.ui.services.defaultPlayer = "Spotify"` (or rely on it
  being the only player) to prefer it.
- The NixOS module (`nixosModules.default`, `services.spotify-playlist-manager`)
  remains available for system-level installs; the Home Manager module is the
  recommended path for per-user desktop services.


### Rate limits & personal quotas

Spotify personal apps return `429` for both short-term rate limits (no
`reason`) and personal quota errors (`error.reason == "QUOTA_EXCEEDED"`); both
carry `Retry-After`, but quota cooldowns can be hours long. The guard records
the reason and cooldown, stops hammering during a quota block, and the web UI
shows a clear "personally quota exceeded — temporarily unavailable" message
instead of failing silently.

Every API call is paced by a `RateLimitGuard`. Managers built via
`PlaylistManager.from_env()` / `from_credentials()` share one guard state file
across processes (default
`$XDG_STATE_HOME/spotify-playlist-manager/rate-limit.json`, override with
`SPOTIFY_RATE_LIMIT_PATH`), so short-lived CLI or widget invocations cannot
each start with a fresh budget and hammer the API. A 429's `Retry-After`
cooldown is persisted there too, and Spotipy/urllib3 internal 429 retries are
disabled (5xx retries remain) so the header reaches the guard instead of
multiplying requests. The web app also caches the playing playlist while its
context id is unchanged, polling only `/me/player` each refresh.

Pass `rate_limit=RateLimitGuard(enabled=False)` to disable pacing, or
construct `RateLimitGuard(state_path=...)` directly for a custom shared file.

### Streaming audio (Spotify Connect via librespot)

**Important limitation:** the Spotify Web API is metadata-only — it can never
hand you audio bytes. Real playback ("the same way the normal app does it";
appear as a separate device) works over **Spotify Connect**. This repo wires
up **librespot** as a Connect device and then drives it through the Web API,
so your phone/desktop Spotify apps see a new device and the API can control it.

Prerequisites:
- **Spotify Premium** — required for any Connect streaming (free accounts refuse).
- `librespot` on PATH — `nix develop` provides it.
- librespot logs in with your *real account* (username/password), not the API
  app secret. It caches credentials after the first successful run.

```python
from spotify_playlist_manager import PlaylistManager
from spotify_playlist_manager.stream import ConnectDevice

mgr = PlaylistManager.from_env()

device = ConnectDevice(name="kitchen-speaker")
device.start()                          # spawn librespot; device appears in apps
device_id = device.wait_until_device(mgr.devices, timeout=60)

mgr.play_uris(device_id, ["spotify:track:4uLU6hMCjMI75M1A2tKUQC"])
mgr.play_context(device_id, "spotify:playlist:<id>")   # whole playlist/album
mgr.pause(device_id) / mgr.resume(device_id)
mgr.next_track(device_id) / mgr.previous_track(device_id)
mgr.set_volume(device_id, 70)
mgr.transfer("kitchen-speaker")         # move playback to this device
device.stop()                           # kill the librespot process
```

### Auth flows

| `flow`          | What it is                                   | Needs                     | Good for |
|-----------------|----------------------------------------------|---------------------------|----------|
| `"user"` (default) | Authorization Code with PKCE               | client id + redirect URI  | anything touching *your* playlists |
| `"app"`         | Client Credentials                           | client id + secret        | public search/read-only automation |
| `"token"`       | a raw access token in `SPOTIFY_ACCESS_TOKEN` | a pre-obtained token      | embed in existing scripts |

For the `"user"` flow, PKCE deliberately sends **no client secret** — the
client id and redirect URI are enough.

The OAuth token cache is kept owner-only (`0600`; newly created parent
directories are `0700`). An existing token file is tightened to `0600`, and a
symlink at the cache path is removed with a warning rather than followed.

## CLI

```bash
python cli.py whoami
python cli.py playlists
python cli.py create "My New Playlist" --private
python cli.py show "My New Playlist"
python cli.py search "daft punk"
python cli.py add "My New Playlist" https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC
python cli.py remove "My New Playlist" spotify:track:4uLU6hMCjMI75M1A2tKUQC
python cli.py export out.json          # every playlist + tracks as JSON
python cli.py now                      # currently playing (or "nothing playing")
python cli.py now --playlist           # ...plus the full playlist it's playing from
python cli.py now --watch --interval 3 # print every track change, forever
python cli.py now --json               # current playback as JSON
python cli.py move <playlist> <from> <to>          # move by index
python cli.py up <playlist> <track> [--amount N]   # move earlier
python cli.py down <playlist> <track> [--amount N] # move later

# Streaming (Spotify Connect via librespot; Premium account required)
python cli.py stream start --name kitchen --username <account> --password <pw>   # launch device
python cli.py stream devices                                   # list all devices
python cli.py stream play "spotify:track:...,spotify:track:..." --name kitchen
python cli.py stream context "spotify:playlist:37i..." --name kitchen
python cli.py stream pause | resume | next | prev --name kitchen
python cli.py stream volume 70 --name kitchen
python cli.py stream transfer --name kitchen   # move playback to this device
```

## Project layout

```
spotify_playlist_manager/
    auth.py      # authentication -> authenticated spotipy client
    client.py    # PlaylistManager — the high-level facade + _ApiProxy logging/guard
    models.py    # Playlist, Track, NowPlaying, PlaybackContext (from_spotify/from_dict/to_dict)
    library.py   # LibraryService — cached Web API library reads (playlists/playlist/search/top tracks)
    ui_cache.py  # atomic JSON response cache used by LibraryService
    export.py    # pull all playlists + tracks into JSON-ready structures
    live.py      # live playback watcher + playing-playlist identification
    artwork.py   # local artwork cache (file:// URIs for Qt/MPRIS/Caelestia)
    player.py    # compatibility shim re-exporting live.py helpers
    votes.py     # local SQLite vote store + vote-based playlist ordering
    ratings.py   # atomic JSON rating history/average store + playlist sync
    shuffle.py   # smart/smart_recs shuffle plans + queue-ahead coordinator
    webapp.py    # NiceGUI song-rating web app
    theme.py     # Caelestia/flat palette parsing + web CSS generation
    mpris.py     # MPRIS D-Bus bridge (Soloist / Web API backends)
    soloist.py   # Spotify Soloist daemon/ctl wrapper + state conversion
    ui.py        # JSON desktop-UI command surface
    ui_state.py  # persisted last-used-playlist UI state
    logging_config.py  # structured JSON logging with redaction
    rate_limit.py      # 429/retry pacing guard (in-memory or shared file state)
    paths.py     # shared XDG base-directory + env override resolution
    stream.py    # ConnectDevice (librespot) + Web-API playback control
    utils.py     # reference parsing + batching
    errors.py    # exception hierarchy
caelestia/       # Caelestia dashboard tab QML assets + shell patch helper
docs/            # architecture, desktop client guide, API budget and docs index
tests/           # no-network unit tests
cli.py           # small launcher -> spotify_playlist_manager.cli
examples/        # runnable feature tour + in-memory fake Spotify client
scripts/         # live verification + local web UI helper
nix/             # NixOS module, Home Manager module, package, and `spotify` wrapper
flake.nix        # Nix dev shell, packages, NixOS/Home Manager modules
.github/         # CI + opencode-ci / repo-connect workflows
prompts/         # local opencode-ci prompt overrides
pyproject.toml   # pip-installable package metadata
```

## Extending

Because `PlaylistManager` wraps a plain `spotipy.Spotify` client, everything
Spotify's API offers is reachable through `mgr.client` when you need to go
beyond the friendly surface. For desktop UI/library reads, add methods to
`LibraryService` instead of calling `PlaylistManager` directly so cache policy,
refresh and stale fallback stay consistent.

## Tests

```bash
python -m pytest                    # offline unit tests (fast, no network)
RUN_LIVE=1 python -m pytest tests/test_export_integration.py -v   # live API: export all playlists
```

## Examples

`examples/feature_tour.py` is a runnable tour of the library. It works offline
against an in-memory fake Spotify client; pass `--live` to use real
credentials (read-only unless `--allow-writes`).

```bash
nix develop --command python examples/feature_tour.py
nix develop --command python examples/feature_tour.py --live
```

## License

MIT — see [LICENSE](LICENSE).