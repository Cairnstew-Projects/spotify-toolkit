---
name: feature
description: Recommend a small spotify-toolkit improvement, then implement the best verifiable candidate
agent: build
---
## Task

Recommend improvements for spotify-toolkit, then implement the single best
small, safe, and verifiable candidate.

- Scope: {{default "the whole project" .scope}}
- Mode: {{default "plan" .mode}}

In `plan` mode, make no edits: return the ranked recommendations and the
selected candidate with a plan. In `apply` mode, implement only the selected
candidate and keep the change as small as the feature allows.

## Survey

Establish the facts from `README.md`, `AGENTS.md`, `docs/architecture.md`,
`docs/desktop-client.md`, `pyproject.toml`, `flake.nix`, `nix/`, and the test
suite under `tests/`:

1. How do the Web API wrapper, ratings, UI cache, Soloist/MPRIS playback
   bridge, Caelestia QML assets, and Nix modules fit together?
2. What gaps would a desktop user or CLI user notice (UI JSON commands, cache
   invalidation, rate-limit handling, logging, artwork, Soloist ctl behaviour,
   documentation, Nix packaging)?
3. Do not propose features that need a new network service, paid API, or an
   unapproved dependency/product decision. Playback reads should stay on
   Soloist's local API when reachable; Web API library reads belong behind
   `LibraryService`.

## Recommend

Return three to five ranked candidates under `## Recommendations`. For each:

- one sentence of user value;
- the smallest implementation surface;
- how the offline test suite proves it;
- the risk, or why to defer.

Pick exactly one under `## Selected`:

- it must be implementable with the existing Python + Nix toolchain;
- it must be bounded: one CLI/UI behaviour fix, one cache/library refinement,
  one QML/metadata fix, or one documentation/metadata fix;
- it must preserve the local-first playback rule, UI JSON compatibility, and
  `spotify-playlist-manager` package/CLI names.

## Implement

In `apply` mode:

- Implement only the selected candidate.
- Keep documentation, `docs/`, and tests aligned when behaviour changes.
- Do not add a dependency unless the candidate requires one; justify it.
- Run `nix develop --command pytest -q` and `python -m compileall -q
  spotify_playlist_manager`. Run `nix build .# --no-link` if the change touches
  Nix outputs or packaging.

## Constraints

- Do not change behaviour unrelated to the selected candidate.
- Do not invent CLI flags, UI JSON fields, flake outputs, or dates.
- Do not edit `.github/`, `.opencode-ci.json`, or `prompts/`.
- Do not read or write secrets, credentials, or real Spotify API data.
- Stop and report if the candidate needs a product decision.

## Output

Return, in this order:

1. `## Recommendations` — ranked candidates with value, surface, proof, risk.
2. `## Selected` — the chosen candidate and why.
3. `## Changes` — files changed and why, or `none` in `plan` mode.
4. `## Verification` — each command run and its result.
5. `## Follow-ups` — deferred candidates and open questions.
