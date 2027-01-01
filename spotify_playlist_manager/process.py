"""Subprocess shutdown helpers shared by the Soloist and librespot wrappers."""

from __future__ import annotations

import subprocess
from typing import Any

TERMINATE_TIMEOUT = 5.0


def terminate_process(
    proc: Any,
    *,
    timeout: float = TERMINATE_TIMEOUT,
) -> tuple[int | None, bool]:
    """Terminate *proc*, escalate to SIGKILL if needed, and reap it.

    Returns ``(returncode, forced_kill)``.  Waiting after ``kill()`` reaps the
    child instead of leaving a zombie behind.
    """
    try:
        proc.terminate()
    except ProcessLookupError:
        proc.wait()
        return proc.returncode, False
    forced = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        forced = True
        proc.wait()
    return proc.returncode, forced


__all__ = ["TERMINATE_TIMEOUT", "terminate_process"]
