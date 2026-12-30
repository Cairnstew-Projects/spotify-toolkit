"""Spotify API rate-limit guard.

The Spotify Web API rate-limits user-scoped routes on a sliding window (the
documented boundary is roughly 180 requests per 30 seconds for
``user-read-*`` / ``user-modify-*`` scopes).  When the limit is exceeded the
API answers ``429 Too Many Requests`` with a ``Retry-After`` header; spotipy
retries internally a few times (its ``retries`` / ``status_retries``
parameters, backoff courtesy of urllib3), then raises
:class:`~spotipy.exceptions.SpotifyException` with ``http_status == 429``.

The problem this module solves is a long-running *polling* consumer — e.g. a
status widget or the live watcher polling ``/v1/me/player`` every few seconds,
and when a 429 happens the consumer:

* wastes the whole ``Retry-After`` duration inside spotipy's retry logic
  (printing "Your application has reached a rate/request limit..."),
* then still raises, so the consumer gets no output,
* and multiple stuck polling instances pile up because the old process hangs
  on retries while the next poll spawns another one.

The rate limit is enforced per Spotify *application*, not per Python process,
so short-lived commands sharing the same account must share the budget too.
A widget that spawns a fresh ``spotify-playlist-manager`` process every few
seconds would otherwise start with an empty window and an empty cooldown on
every invocation and keep hitting the API.  The guard therefore supports a
JSON-backed state file shared across processes (with an advisory file lock
around every read-modify-write), while still offering an in-memory mode for
tests and isolated callers.

:class:`RateLimitGuard` sits in front of every API call and applies two cheap
preventive measures instead:

1. **Pacing** — a sliding window of request timestamps; ``acquire()`` blocks
   until a slot is available (Spotify's own documented shape: N requests per
   W seconds, default 180 / 30).
2. **Backoff** — ``record_429(retry_after)`` remembers ``Retry-After`` from a
   429 response (falling back to exponential backoff when the header is
   absent) and holds ``acquire()`` until the cooldown expires, so the next
   call — and every caller after it, including new processes — waits instead
   of hammering again.

The guard is thread-safe (thread lock plus, in shared mode, ``fcntl.flock``
across processes) and can be disabled entirely (``enabled=False``) or tuned to
a more conservative rate.  Use :meth:`RateLimitGuard.from_env` (or pass
``state_path=...``) to enable the shared state file.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, TypeVar

from .errors import RateLimitCooldownError
from .logging_config import log_event
from .store_io import atomic_write_text, file_lock

try:  # POSIX advisory locking (Linux/macOS); no-op fallback elsewhere.
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX platforms only
    _fcntl = None
fcntl = _fcntl

_RATE_LIMIT_LOG = logging.getLogger("spotify_playlist_manager.rate_limit")

_T = TypeVar("_T")

ENV_RATE_LIMIT_PATH = "SPOTIFY_RATE_LIMIT_PATH"
DEFAULT_STATE_FILENAME = "rate-limit.json"

# Spotify's documented rate-limit shape for user-scoped routes: N requests per
# rolling W-second window.  The window shape mirrors what the API actually
# enforces (the docs phrase it as "180 requests per 30 seconds", not as a
# single per-second number).
DEFAULT_REQUESTS_PER_WINDOW = 180
DEFAULT_WINDOW_SECONDS = 30.0

# Fallback backoff schedule used when a 429 response carries no usable
# Retry-After header: 1s, 2s, 4s, … capped at 60s.
DEFAULT_BASE_BACKOFF = 1.0
DEFAULT_MAX_BACKOFF = 60.0
# Short-lived CLI/UI commands must not sleep through a multi-hour quota
# cooldown.  Waits up to this many seconds still block (short rate limits and
# sliding-window pacing); longer cooldowns raise RateLimitCooldownError.
DEFAULT_MAX_BLOCKING_WAIT = 5.0

_RETRY_AFTER_HEADERS = ("Retry-After", "retry-after")


def retry_after_seconds(headers: Mapping[str, str] | None) -> float | None:
    """Extract the ``Retry-After`` header from response headers as seconds.

    Returns ``None`` when the header is absent or unparseable, so callers can
    fall back to exponential backoff.  Handles the two formats RFC 7231
    allows: a non-negative integer/float number of seconds (what Spotify
    sends) and an HTTP-date.
    """
    if not headers:
        return None
    raw = None
    for key in _RETRY_AFTER_HEADERS:
        raw = headers.get(key)
        if raw is not None:
            break
    if raw is None:
        return None
    raw = str(raw).strip()
    if not raw:
        return None

    try:
        return float(raw)
    except ValueError:
        pass

    # HTTP-date form (RFC 7231 §7.1.3) — rare from Spotify, but valid.
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        from datetime import timezone

        parsed = parsed.replace(tzinfo=timezone.utc)
    elapsed = (parsed - _now_utc()).total_seconds()
    return max(elapsed, 0.0)


def _now_utc():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def disable_429_retries(client: Any) -> None:
    """Stop urllib3/spotipy from retrying HTTP 429s internally.

    urllib3 retries ``429`` whenever a ``Retry-After`` header is present (even
    if 429 is absent from ``status_forcelist``), which sleeps through the
    cooldown and hides the response headers from our guard.  Clear both knobs
    on every session adapter so the 429 reaches ``_ApiProxy`` immediately.
    """
    session = getattr(client, "_session", None)
    adapters = getattr(session, "adapters", None)
    if not isinstance(adapters, dict):
        return
    for adapter in adapters.values():
        retry = getattr(adapter, "max_retries", None)
        if retry is None:
            continue
        if hasattr(retry, "respect_retry_after_header"):
            try:
                retry.respect_retry_after_header = False
            except (AttributeError, TypeError) as exc:
                log_event(
                    _RATE_LIMIT_LOG,
                    "rate_limit.disable_retry_after_failed",
                    level="WARNING",
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
        if hasattr(retry, "status_forcelist"):
            try:
                retry.status_forcelist = tuple(
                    status for status in (retry.status_forcelist or ())
                    if status != 429
                )
            except (AttributeError, TypeError) as exc:
                log_event(
                    _RATE_LIMIT_LOG,
                    "rate_limit.disable_status_retries_failed",
                    level="WARNING",
                    error_type=type(exc).__name__,
                    error=str(exc),
                )


def default_state_path() -> Path:
    """Return the shared rate-limit state file path.

    ``SPOTIFY_RATE_LIMIT_PATH`` overrides the location.  Otherwise the file
    lives under ``$XDG_STATE_HOME/spotify-playlist-manager/`` (falling back to
    ``~/.local/state``), alongside the CLI logs but outside the repo so every
    process for this user shares one budget regardless of its working
    directory.
    """
    override = os.environ.get(ENV_RATE_LIMIT_PATH, "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_STATE_HOME", "").strip()
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".local", "state")
    return Path(base) / "spotify-playlist-manager" / DEFAULT_STATE_FILENAME


def _finite_float(value: Any) -> float | None:
    """Coerce *value* to a finite float, or None if it is invalid."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


@dataclass
class _RateLimitState:
    """Mutable rate-limit snapshot loaded from a store transaction."""

    timestamps: deque[float] = field(default_factory=deque)
    cooldown_until: float = 0.0
    retry_after: float = 0.0
    consecutive_429s: int = 0
    reason: str = ""

    def prune(self, now: float, window_seconds: float) -> None:
        while self.timestamps and now - self.timestamps[0] >= window_seconds:
            self.timestamps.popleft()

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "timestamps": list(self.timestamps),
            "cooldown_until": self.cooldown_until,
            "retry_after": self.retry_after,
            "consecutive_429s": self.consecutive_429s,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "_RateLimitState":
        raw_timestamps = data.get("timestamps", [])
        timestamps = (
            deque(
                ts
                for ts in (_finite_float(item) for item in raw_timestamps)
                if ts is not None
            )
            if isinstance(raw_timestamps, list)
            else deque()
        )
        try:
            consecutive = max(0, int(data.get("consecutive_429s", 0)))
        except (TypeError, ValueError):
            consecutive = 0
        return cls(
            timestamps=timestamps,
            cooldown_until=_finite_float(data.get("cooldown_until")) or 0.0,
            retry_after=_finite_float(data.get("retry_after")) or 0.0,
            consecutive_429s=consecutive,
            reason=str(data.get("reason") or ""),
        )


class _RateLimitStore(Protocol):
    """Atomic read-modify-write storage for :class:`_RateLimitState`."""

    def transaction(self, fn: Callable[[_RateLimitState], _T]) -> _T: ...


class _InMemoryStore:
    """Process-local state protected by a thread lock."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state = _RateLimitState()

    def transaction(self, fn: Callable[[_RateLimitState], _T]) -> _T:
        with self._lock:
            return fn(self.state)


class _FileStore:
    """Cross-process state file guarded by an advisory lock.

    The lock lives in a sibling ``.lock`` file so the state file itself can
    be replaced atomically (write temp + ``os.replace``) without changing the
    inode other processes are synchronising on.  If the filesystem is not
    usable, the store degrades to a process-local state instead of breaking
    API calls.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.lock_path = Path(f"{self.path}.lock")
        self._thread_lock = threading.Lock()
        self._fallback = _InMemoryStore()

    def transaction(self, fn: Callable[[_RateLimitState], _T]) -> _T:
        with self._thread_lock:
            if fcntl is None:
                return self._fallback.transaction(fn)
            try:
                return self._transaction_locked(fn)
            except OSError as exc:
                log_event(
                    _RATE_LIMIT_LOG,
                    "rate_limit.state_io_error",
                    path=str(self.path),
                    error=str(exc),
                )
                return self._fallback.transaction(fn)

    def _transaction_locked(self, fn: Callable[[_RateLimitState], _T]) -> _T:
        parent = self.path.parent
        if not parent.exists():
            parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(parent, 0o700)
            except OSError as exc:
                log_event(
                    _RATE_LIMIT_LOG,
                    "rate_limit.state_chmod_failed",
                    level="DEBUG",
                    path=str(parent),
                    error=str(exc),
                )
        with file_lock(self.lock_path):
            state = self._load()
            result = fn(state)
            try:
                self._save(state)
            except OSError as exc:
                log_event(
                    _RATE_LIMIT_LOG,
                    "rate_limit.state_write_error",
                    path=str(self.path),
                    error=str(exc),
                )
            return result

    def _load(self) -> _RateLimitState:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _RateLimitState()
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            log_event(
                _RATE_LIMIT_LOG, "rate_limit.state_corrupt", path=str(self.path)
            )
            return _RateLimitState()
        if not isinstance(data, dict):
            return _RateLimitState()
        return _RateLimitState.from_dict(data)

    def _save(self, state: _RateLimitState) -> None:
        payload = json.dumps(
            state.to_dict(), sort_keys=True, separators=(",", ":")
        )
        atomic_write_text(self.path, payload)


class RateLimitGuard:
    """Pace Spotify API calls and back off after a 429.

    Parameters
    ----------
    enabled:
        Master switch.  When False, :meth:`acquire` and :meth:`record_429`
        are no-ops (useful for tests and callers that want to disable
        pacing).  Enabled by default.
    requests_per_window:
        How many calls are allowed per rolling ``window_seconds``.  Defaults
        to Spotify's documented 180 requests per 30 seconds for user scopes.
    window_seconds:
        Length of the rolling window, in seconds.
    base_backoff:
        First backoff (seconds) used when a 429 has no ``Retry-After``
        header.  Doubles on every consecutive 429.
    max_backoff:
        Cap on the exponential backoff.
    max_wait:
        Longest wait :meth:`acquire` will sleep through before raising
        :class:`RateLimitCooldownError`.  ``None`` restores blocking
        indefinitely.  Defaults to 5 seconds so a multi-hour
        ``QUOTA_EXCEEDED`` cooldown fails fast instead of hanging a CLI/UI.
    state_path:
        Optional path to a JSON state file shared across processes.  When
        None (default), state is kept in memory for this guard/process only.
        Use :meth:`from_env` to get a shared guard at the default location.
    """

    def __init__(
        self,
        enabled: bool = True,
        requests_per_window: int = DEFAULT_REQUESTS_PER_WINDOW,
        window_seconds: float = DEFAULT_WINDOW_SECONDS,
        base_backoff: float = DEFAULT_BASE_BACKOFF,
        max_backoff: float = DEFAULT_MAX_BACKOFF,
        max_wait: float | None = DEFAULT_MAX_BLOCKING_WAIT,
        state_path: str | os.PathLike[str] | None = None,
    ) -> None:
        self._enabled = bool(enabled)
        self._requests_per_window = max(1, int(requests_per_window))
        self._window_seconds = max(0.1, float(window_seconds))
        self._base_backoff = max(0.0, float(base_backoff))
        self._max_backoff = max(self._base_backoff, float(max_backoff))
        self._max_wait = (
            None if max_wait is None else max(0.0, float(max_wait))
        )
        self._state_path = (
            Path(state_path).expanduser() if state_path is not None else None
        )

        if self._state_path is not None:
            self._store: _RateLimitStore = _FileStore(self._state_path)
            # Kept for backwards-compatible introspection; shared state lives
            # in the file and is loaded per transaction.
            self._timestamps: deque[float] = deque()
        else:
            memory = _InMemoryStore()
            self._store = memory
            self._timestamps = memory.state.timestamps
        log_event(
            _RATE_LIMIT_LOG,
            "rate_limit.init",
            level="DEBUG",
            enabled=self._enabled,
            requests_per_window=self._requests_per_window,
            window_seconds=self._window_seconds,
            state_path=str(self._state_path) if self._state_path else None,
            shared=self._state_path is not None,
        )

    @classmethod
    def from_env(cls, **kwargs: Any) -> "RateLimitGuard":
        """Build a guard backed by the user-wide shared state file."""
        kwargs.setdefault("state_path", default_state_path())
        return cls(**kwargs)

    @property
    def state_path(self) -> Path | None:
        """Path of the shared state file, or None for in-memory guards."""
        return self._state_path

    @property
    def shared(self) -> bool:
        """Whether this guard shares pacing/cooldown state across processes."""
        return self._state_path is not None

    # -- Read-only introspection -------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def max_wait(self) -> float | None:
        return self._max_wait

    @property
    def requests_per_window(self) -> int:
        return self._requests_per_window

    @property
    def window_seconds(self) -> float:
        return self._window_seconds

    @property
    def rate_per_second(self) -> float:
        """The enforced average request rate (requests / window)."""
        return self._requests_per_window / self._window_seconds

    @property
    def retry_after(self) -> float:
        """Seconds of cooldown imposed by the most recent 429 (0 if none)."""
        return float(self._store.transaction(lambda state: state.retry_after))

    @property
    def cooldown_remaining(self) -> float:
        """Seconds until the current 429 cooldown expires (0 if none)."""
        now = time.time()
        return float(
            self._store.transaction(
                lambda state: max(state.cooldown_until - now, 0.0)
            )
        )

    @property
    def limit_reason(self) -> str:
        """Response ``reason`` for the last 429 (``"QUOTA_EXCEEDED"`` or "")."""
        return str(self._store.transaction(lambda state: state.reason))

    # -- The API ------------------------------------------------------------

    def acquire(self) -> None:
        """Block until a request slot is available, then take one.

        Enforces two constraints, whichever expires later:

        * the sliding-window rate (no more than ``requests_per_window`` calls
          in the last ``window_seconds``), and
        * any cooldown left over from a recorded 429.

        In shared mode the check-and-record happens atomically under the file
        lock, so concurrent processes cannot both claim the last free slot.
        """
        if not self._enabled:
            return
        logged_wait = False
        while True:
            now = time.time()
            acquired, wait, reason = self._store.transaction(
                lambda state: self._try_acquire(state, now)
            )
            if acquired:
                return
            if self._max_wait is not None and wait > self._max_wait:
                log_event(
                    _RATE_LIMIT_LOG,
                    "rate_limit.fail_fast",
                    level="INFO",
                    wait_seconds=round(wait, 3),
                    max_wait_seconds=self._max_wait,
                    reason=reason or None,
                    shared=self._state_path is not None,
                    state_path=str(self._state_path) if self._state_path else None,
                )
                raise RateLimitCooldownError(
                    wait, reason, max_wait=self._max_wait
                )
            if not logged_wait:
                log_event(
                    _RATE_LIMIT_LOG,
                    "rate_limit.wait",
                    level="DEBUG",
                    wait_seconds=round(wait, 3),
                    shared=self._state_path is not None,
                    state_path=str(self._state_path) if self._state_path else None,
                )
                logged_wait = True
            time.sleep(max(wait, 0.001))

    def record_429(
        self,
        retry_after: float | None = None,
        *,
        reason: str | None = None,
    ) -> None:
        """Record a 429 so :meth:`acquire` backs off before the next call.

        Parameters
        ----------
        retry_after:
            Seconds from the response's ``Retry-After`` header, if present.
            When None/<=0, an exponential backoff based on the number of
            consecutive 429s is used instead (``base_backoff * 2**n``,
            capped at ``max_backoff``).
        reason:
            Optional response-body ``error.reason``; Spotify uses
            ``"QUOTA_EXCEEDED"`` to distinguish a personal-app quota error
            from an ordinary rate limit (which has no reason).
        """
        if not self._enabled:
            return
        now = time.time()

        def update(state: _RateLimitState) -> tuple[float, int, str]:
            state.consecutive_429s += 1
            if retry_after is not None and retry_after > 0:
                delay = max(float(retry_after), 0.1)
            else:
                delay = min(
                    self._base_backoff * (2 ** (state.consecutive_429s - 1)),
                    self._max_backoff,
                )
            state.retry_after = delay
            state.reason = str(reason or "")
            # Never shorten a cooldown another caller already set.
            state.cooldown_until = max(state.cooldown_until, now + delay)
            return delay, state.consecutive_429s, state.reason

        delay, consecutive, stored_reason = self._store.transaction(update)
        quota = stored_reason == "QUOTA_EXCEEDED"
        log_event(
            _RATE_LIMIT_LOG,
            "rate_limit.quota_exceeded" if quota else "rate_limit.rate_limited",
            http_status=429,
            retry_after=round(delay, 3),
            consecutive_429s=consecutive,
            reason=stored_reason or None,
        )

    def record_success(self) -> None:
        """Reset the consecutive-429 counter (exponential backoff restarts)."""
        if not self._enabled:
            return

        def reset(state: _RateLimitState) -> None:
            state.consecutive_429s = 0
            state.reason = ""

        self._store.transaction(reset)

    # -- Internals ------------------------------------------------------------

    def _try_acquire(
        self, state: _RateLimitState, now: float
    ) -> tuple[bool, float, str]:
        """Claim one slot in *state*, or return ``(False, wait, reason)``."""
        state.prune(now, self._window_seconds)
        if now < state.cooldown_until:
            return False, state.cooldown_until - now, state.reason
        if len(state.timestamps) >= self._requests_per_window:
            # Window is full: wait until the oldest request rolls off.
            wait = self._window_seconds - (now - state.timestamps[0])
            return False, wait, ""
        state.timestamps.append(now)
        return True, 0.0, ""

    def __repr__(self) -> str:
        mode = f" shared={self._state_path}" if self._state_path else ""
        return (
            f"<RateLimitGuard enabled={self._enabled} "
            f"rate={self.rate_per_second:.2f}/s "
            f"({self._requests_per_window}/{self._window_seconds:.0f}s){mode} "
            f"cooldown={self.cooldown_remaining:.1f}s>"
        )