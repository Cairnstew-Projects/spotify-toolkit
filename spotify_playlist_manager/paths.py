"""Shared XDG base-directory and environment override resolution."""

from __future__ import annotations

import os
from pathlib import Path


def xdg_dir(env_name: str, fallback: tuple[str, ...]) -> Path:
    """Return an XDG base directory, falling back to ``$HOME/<fallback>``."""
    value = os.environ.get(env_name, "").strip()
    if value:
        return Path(value).expanduser()
    return Path.home().joinpath(*fallback)


def configured_path(
    override_env: str,
    xdg_env: str,
    relative: str | os.PathLike[str],
    fallback: tuple[str, ...],
) -> Path:
    """Resolve an explicit env override or an XDG-relative default path."""
    override = os.environ.get(override_env, "").strip()
    if override:
        return Path(override).expanduser()
    return xdg_dir(xdg_env, fallback) / relative


__all__ = ["configured_path", "xdg_dir"]
