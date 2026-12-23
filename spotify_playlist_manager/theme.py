"""Theme loading + CSS generation for the NiceGUI web app.

The web app ships a dark theme by default.  When a theme file is available it
can follow a desktop palette instead — specifically Caelestia's dynamic
Material You scheme (``$XDG_STATE_HOME/caelestia/scheme.json`` or the stable
pointer ``$CAELESTIA_THEME_FILE``), or a small flat JSON theme.

Resolution order:
1. explicit ``theme_file`` argument,
2. ``$SPM_THEME_FILE``,
3. ``$CAELESTIA_THEME_FILE``,
4. ``$XDG_CONFIG_HOME/caelestia/theme/current.json`` (Caelestia pointer),
5. ``$XDG_STATE_HOME/caelestia/scheme.json``.

The module only accepts ``#rrggbb`` / ``#rgb`` colour strings (normalised) so
values are safe to interpolate into CSS.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .logging_config import log_event

_THEME_LOG = logging.getLogger("spotify_playlist_manager.theme")

ENV_THEME_FILE = "SPM_THEME_FILE"
ENV_CAELESTIA_THEME_FILE = "CAELESTIA_THEME_FILE"

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def normalise_hex(value: object) -> str | None:
    """Return ``#rrggbb`` for a valid hex colour, else None."""
    if not isinstance(value, str):
        return None
    match = _HEX_RE.match(value.strip())
    if not match:
        return None
    digits = match.group(1).lower()
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits}"


@dataclass(frozen=True, slots=True)
class Palette:
    """Colours the web app needs, with a dark default."""

    mode: str = "dark"
    background: str = "#020617"
    surface: str = "#0f172a"
    surface_high: str = "#1e293b"
    primary: str = "#fbbf24"
    on_primary: str = "#0f172a"
    text: str = "#e2e8f0"
    muted: str = "#94a3b8"
    outline: str = "#334155"


DEFAULT_DARK = Palette()
DEFAULT_LIGHT = Palette(
    mode="light",
    background="#f8fafc",
    surface="#ffffff",
    surface_high="#f1f5f9",
    primary="#b45309",
    on_primary="#ffffff",
    text="#0f172a",
    muted="#475569",
    outline="#cbd5e1",
)


def _pick(colours: dict[str, object], *keys: str) -> str | None:
    for key in keys:
        colour = normalise_hex(colours.get(key))
        if colour:
            return colour
    return None


def _defaults_for(mode: str) -> Palette:
    return DEFAULT_LIGHT if mode == "light" else DEFAULT_DARK


def palette_from_caelestia(data: dict[str, object]) -> Palette | None:
    """Parse Caelestia ``scheme.json`` (``{mode, colours: {...}}``)."""
    colours = data.get("colours")
    if not isinstance(colours, dict):
        return None
    mode = "light" if str(data.get("mode") or "").lower() == "light" else "dark"
    base = _defaults_for(mode)

    background = _pick(colours, "background", "base") or base.background
    surface = _pick(colours, "surfaceContainer", "surface", "surfaceContainerLow") or background
    surface_high = _pick(colours, "surfaceContainerHigh", "surfaceContainerHighest") or surface
    primary = _pick(colours, "primary") or base.primary
    on_primary = _pick(colours, "onPrimary") or base.on_primary
    text = _pick(colours, "onSurface", "onBackground", "text") or base.text
    muted = _pick(colours, "onSurfaceVariant", "subtext1", "subtext0") or base.muted
    outline = _pick(colours, "outlineVariant", "outline") or base.outline

    return Palette(
        mode=mode,
        background=background,
        surface=surface,
        surface_high=surface_high,
        primary=primary,
        on_primary=on_primary,
        text=text,
        muted=muted,
        outline=outline,
    )


def palette_from_flat(data: dict[str, object]) -> Palette:
    """Parse a flat JSON theme (keys ``background``, ``primary``, …)."""
    mode = "light" if str(data.get("mode") or "").lower() == "light" else "dark"
    base = _defaults_for(mode)
    colours = data.get("colours")
    source: dict[str, object] = colours if isinstance(colours, dict) else data

    background = _pick(source, "background", "bg") or base.background
    surface = _pick(source, "surface", "surfaceContainer") or background
    surface_high = _pick(source, "surface_high", "surfaceHigh", "surfaceContainerHigh") or surface

    return Palette(
        mode=mode,
        background=background,
        surface=surface,
        surface_high=surface_high,
        primary=_pick(source, "primary", "accent") or base.primary,
        on_primary=_pick(source, "on_primary", "onPrimary", "on-primary") or base.on_primary,
        text=_pick(source, "text", "foreground", "fg", "onSurface") or base.text,
        muted=_pick(source, "muted", "mutedText", "onSurfaceVariant") or base.muted,
        outline=_pick(source, "outline", "border", "outlineVariant") or base.outline,
    )


def palette_from_dict(data: object) -> Palette | None:
    """Parse either a Caelestia scheme or a flat theme dict."""
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("colours"), dict) and "mode" in data:
        palette = palette_from_caelestia(data)
        if palette is not None:
            return palette
    return palette_from_flat(data)


def load_palette(path: str | os.PathLike[str]) -> Palette | None:
    """Read a theme file; return None when missing or unreadable/invalid."""
    try:
        raw = Path(path).expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        log_event(
            _THEME_LOG,
            "theme.unreadable",
            level="DEBUG",
            path=str(path),
            error=str(exc),
        )
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        log_event(
            _THEME_LOG,
            "theme.invalid_json",
            level="WARNING",
            path=str(path),
        )
        return None
    palette = palette_from_dict(data)
    if palette is None:
        log_event(
            _THEME_LOG,
            "theme.no_palette",
            level="WARNING",
            path=str(path),
        )
    else:
        log_event(
            _THEME_LOG,
            "theme.loaded",
            level="DEBUG",
            path=str(path),
            mode=palette.mode,
            primary=palette.primary,
        )
    return palette


def _xdg_config_home() -> Path:
    value = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if value:
        return Path(value).expanduser()
    return Path.home() / ".config"


def _xdg_state_home() -> Path:
    value = os.environ.get("XDG_STATE_HOME", "").strip()
    if value:
        return Path(value).expanduser()
    return Path.home() / ".local" / "state"


def resolve_theme_path(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """Pick the theme file to read, honouring explicit > env > Caelestia pointer."""
    if explicit:
        return Path(explicit).expanduser()

    for env_name in (ENV_THEME_FILE, ENV_CAELESTIA_THEME_FILE):
        value = os.environ.get(env_name, "").strip()
        if value:
            return Path(value).expanduser()

    candidates = [
        _xdg_config_home() / "caelestia" / "theme" / "current.json",
        _xdg_state_home() / "caelestia" / "scheme.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_palette(explicit: str | os.PathLike[str] | None = None) -> Palette:
    """Return the resolved palette, or the default dark palette."""
    path = resolve_theme_path(explicit)
    if path is None:
        log_event(
            _THEME_LOG,
            "theme.default",
            level="DEBUG",
            reason="no theme file found",
        )
        return DEFAULT_DARK
    palette = load_palette(path)
    if palette is None:
        log_event(
            _THEME_LOG,
            "theme.default",
            level="DEBUG",
            reason="theme file unusable",
            path=str(path),
        )
        return DEFAULT_DARK
    return palette


def theme_css(palette: Palette | None = None) -> str:
    """Build the ``<style>`` block for the web app from a palette."""
    p = palette or DEFAULT_DARK
    return f"""<style>
  :root {{
    --spm-background: {p.background};
    --spm-surface: {p.surface};
    --spm-surface-high: {p.surface_high};
    --spm-primary: {p.primary};
    --spm-on-primary: {p.on_primary};
    --spm-text: {p.text};
    --spm-muted: {p.muted};
    --spm-outline: {p.outline};
  }}
  body {{
    background: var(--spm-background) !important;
    color: var(--spm-text) !important;
  }}
  .nicegui-content {{
    background: radial-gradient(circle at top, var(--spm-surface) 0%, var(--spm-background) 60%) !important;
    color: var(--spm-text) !important;
  }}
  .q-card {{
    background: color-mix(in srgb, var(--spm-surface) 86%, transparent) !important;
    color: var(--spm-text) !important;
  }}
  .q-card .text-slate-100, .q-card .text-slate-200,
  .nicegui-content .text-slate-100, .nicegui-content .text-slate-200 {{
    color: var(--spm-text) !important;
  }}
  .q-card .text-slate-300, .q-card .text-slate-400, .q-card .text-slate-500,
  .nicegui-content .text-slate-300, .nicegui-content .text-slate-400,
  .nicegui-content .text-slate-500 {{
    color: var(--spm-muted) !important;
  }}
  .bg-slate-900\\/80 {{
    background: color-mix(in srgb, var(--spm-surface) 86%, transparent) !important;
  }}
  .border-slate-700\\/70 {{
    border-color: color-mix(in srgb, var(--spm-outline) 70%, transparent) !important;
  }}
  .bg-amber-4 {{
    background: var(--spm-primary) !important;
    color: var(--spm-on-primary) !important;
  }}
  ::-webkit-scrollbar {{ width: 9px; height: 9px; }}
  ::-webkit-scrollbar-track {{ background: transparent; }}
  ::-webkit-scrollbar-thumb {{
    background: var(--spm-outline);
    border-radius: 999px;
    border: 2px solid var(--spm-background);
  }}
  ::-webkit-scrollbar-thumb:hover {{ background: var(--spm-muted); }}
</style>
"""


__all__ = [
    "ENV_THEME_FILE",
    "ENV_CAELESTIA_THEME_FILE",
    "Palette",
    "DEFAULT_DARK",
    "DEFAULT_LIGHT",
    "normalise_hex",
    "palette_from_caelestia",
    "palette_from_flat",
    "palette_from_dict",
    "load_palette",
    "resolve_theme_path",
    "resolve_palette",
    "theme_css",
]
