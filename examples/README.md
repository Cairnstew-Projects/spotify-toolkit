# Examples

## Offline feature tour (no credentials needed)

```bash
nix develop --command python examples/feature_tour.py
```

Runs the whole library against `FakeSpotify` (an in-memory stand-in for
`spotipy.Spotify`): profile/playlists, live playback from another device,
playing-playlist + current position, playlist editing, export, live watcher,
and the local vote store.

## Against real Spotify

```bash
nix develop --command python examples/feature_tour.py --live
```

Read-only by default. Pass `--allow-writes` to also run the editing section,
which creates a scratch playlist and deletes it afterwards.

## Jupyter notebook

`examples/feature_tour.ipynb` is the same tour as a notebook. It runs offline
against `FakeSpotify` by default; set `LIVE = True` in the setup cell to use
real `.env` credentials.

Jupyter isn't in the Nix dev shell, but the notebook is plain nbformat 4 JSON
and works in any Jupyter environment with Python + `spotipy` + `python-dotenv`.

