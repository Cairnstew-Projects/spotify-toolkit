"""Offline tests for theme parsing + CSS generation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from spotify_playlist_manager.theme import (
    DEFAULT_DARK,
    DEFAULT_LIGHT,
    load_palette,
    normalise_hex,
    palette_from_caelestia,
    palette_from_flat,
    resolve_theme_path,
    theme_css,
)

CAELESTIA_SAMPLE = {
    "name": "dynamic",
    "mode": "dark",
    "colours": {
        "background": "141311",
        "surface": "141311",
        "surfaceContainer": "211f1d",
        "surfaceContainerHigh": "2b2a27",
        "primary": "ffffff",
        "onPrimary": "373014",
        "onSurface": "e7e2dd",
        "onSurfaceVariant": "ccc6b8",
        "outline": "969084",
        "outlineVariant": "4a463c",
    },
}


def test_normalise_hex_accepts_and_rejects() -> None:
    assert normalise_hex("#AABBCC") == "#aabbcc"
    assert normalise_hex("aabbcc") == "#aabbcc"
    assert normalise_hex("#abc") == "#aabbcc"
    assert normalise_hex("red; }") is None
    assert normalise_hex(123) is None


def test_palette_from_caelestia_maps_scheme() -> None:
    palette = palette_from_caelestia(CAELESTIA_SAMPLE)
    assert palette is not None
    assert palette.mode == "dark"
    assert palette.background == "#141311"
    assert palette.surface == "#211f1d"
    assert palette.surface_high == "#2b2a27"
    assert palette.primary == "#ffffff"
    assert palette.on_primary == "#373014"
    assert palette.text == "#e7e2dd"
    assert palette.muted == "#ccc6b8"
    assert palette.outline == "#4a463c"


def test_palette_from_flat_uses_light_defaults() -> None:
    palette = palette_from_flat({"mode": "light", "background": "#fafafa", "primary": "abc"})
    assert palette.mode == "light"
    assert palette.background == "#fafafa"
    assert palette.primary == "#aabbcc"
    # Unset roles fall back to the light defaults.
    assert palette.surface == "#fafafa"
    assert palette.text == DEFAULT_LIGHT.text


def test_load_palette_handles_missing_invalid_and_bad(tmp_path: Path) -> None:
    assert load_palette(tmp_path / "missing.json") is None

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    assert load_palette(bad_json) is None

    scheme = tmp_path / "scheme.json"
    scheme.write_text(json.dumps(CAELESTIA_SAMPLE), encoding="utf-8")
    palette = load_palette(scheme)
    assert palette is not None and palette.surface == "#211f1d"


def test_resolve_theme_path_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    explicit = tmp_path / "explicit.json"
    spm = tmp_path / "spm.json"
    cael = tmp_path / "cael.json"
    monkeypatch.setenv("SPM_THEME_FILE", str(spm))
    monkeypatch.setenv("CAELESTIA_THEME_FILE", str(cael))
    assert resolve_theme_path(explicit) == explicit
    assert resolve_theme_path() == spm
    monkeypatch.delenv("SPM_THEME_FILE")
    assert resolve_theme_path() == cael
    monkeypatch.delenv("CAELESTIA_THEME_FILE")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert resolve_theme_path() is None
    pointer = tmp_path / "cfg" / "caelestia" / "theme" / "current.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text("{}", encoding="utf-8")
    assert resolve_theme_path() == pointer


def test_theme_css_interpolates_palette_safely() -> None:
    css = theme_css(DEFAULT_DARK)
    assert css.startswith("<style>")
    assert DEFAULT_DARK.background in css
    assert DEFAULT_DARK.primary in css
    light = theme_css(DEFAULT_LIGHT)
    assert DEFAULT_LIGHT.background in light
    # Invalid colour strings never make it into CSS.
    palette = palette_from_flat({"background": "red; body { display:none }"})
    injected = theme_css(palette)
    assert "display:none" not in injected
