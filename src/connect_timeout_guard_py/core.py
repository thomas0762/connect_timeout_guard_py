"""Wrap a socket connection attempt with a monotonic-clock deadline.

The problem this solves: ``socket.socket.connect`` blocks until the TCP
handshake completes or the operating system gives up. The OS default can be
tens of seconds, and ``socket.settimeout`` only bounds a single blocking
operation, not a sequence of retries or a multi-address DNS result. This
module gives the caller one absolute deadline, measured on a monotonic clock,
so that the total time spent trying to connect is bounded regardless of how
many addresses are attempted.

Design decisions worth stating plainly:

* The deadline is compared against ``time.monotonic()`` values obtained from a
  clock callable that is injected. Tests can therefore supply a deterministic
  fake clock and never sleep.
* ``connect_with_deadline`` does not create the socket for you. It accepts an
  already-created socket so it can be used with ``socket.create_connection``
  style argument tuples, custom socket subclasses, and non-blocking sockets.
* Only ``TimeoutError`` and ``socket.timeout`` raised by ``connect`` are
  translated into :class:`ConnectTimeoutError`. ``ConnectionRefusedError``
  and friends propagate unchanged: they are real answers from the network and
  hiding them behind a timeout would be misleading.
"""

from __future__ import annotations

import socket
import time
from typing import Callable, Iterable, List, Optional, Sequence, Tuple, Union

__all__ = [
    "ConnectTimeoutError",
    "Deadline",
    "connect_with_deadline",
    "monotonic_clock",
]


Clock = Callable[[], float]


def monotonic_clock() -> float:
    """Return the current monotonic time in seconds.

    Thin wrapper so callers can pass ``monotonic_clock`` explicitly instead of
    relying on the module-level ``time.monotonic`` lookup, and so tests can
    substitute a fake with the same signature.
    """
    return time.monotonic()


class ConnectTimeoutError(OSError):
    """Raised when a connect attempt exceeds its monotonic deadline.

    Subclasses :class:`OSError` because the standard library raises
    ``socket.timeout`` (itself an ``OSError``) for the same situation; code
    that catches ``OSError`` around networking keeps working.
    """

    def __init__(self, message: str, elapsed: float, timeout: float) -> None:
        super().__init__(message)
        self.elapsed = elapsed
        self.timeout = timeout

    def __str__(self) -> str:  # pragma: no cover - trivial formatting
        return (
            f"{self.args[0]} (elapsed={self.elapsed:.6f}s, "
            f"timeout={self.timeout:.6f}s)"
        )


class Deadline:
    """An absolute point in time on a monotonic clock.

    The deadline is stored as a float of seconds. ``remaining`` never returns
    a negative number: once the deadline has passed it reports ``0.0`` so that
    callers can pass the result straight to ``socket.settimeout`` without
    having to special-case the expired state.
    """

    __slots__ = ("_clock", "_expires_at")

    def __init__(self, timeout: float, clock: Clock = monotonic_clock) -> None:
        if timeout < 0:
            raise ValueError("timeout must be non-negative")
        self._clock = clock
        self._expires_at = clock() + timeout

    @property
    def timeout(self) -> float:
        """The original timeout, in seconds."""
        return self._expires_at - (self._expires_at - self._expires_at)

    @property
    def expires_at(self) -> float:
        """Absolute monotonic timestamp at which the deadline fires."""
        return self._expires_at

    def remaining(self) -> float:
        """Seconds left before the deadline, clamped at ``0.0``."""
        left = self._expires_at - self._clock()
        if left < 0.0:
            return 0.0
        return left

    def expired(self) -> bool:
        """True if the deadline has been reached or passed."""
        return self._clock() >= self._expires_at


Address = Union[Tuple[str, int], Tuple[str, int, int, int], str]


def _normalise_addresses(
    address: Union[Address, Sequence[Address]],
) -> List[Address]:
    """Return ``address`` as a list of address tuples.

    ``socket.connect`` accepts a single tuple, but the common retry pattern is
    to iterate over the results of ``getaddrinfo``. Both shapes are accepted
    here so the guard can be dropped into either call site.
    """
    if isinstance(address, str):
        return [address]
    if isinstance(address, tuple):
        return [address]
    return list(address)


def connect_with_deadline(
    sock: socket.socket,
    address: Union[Address, Iterable[Address]],
    timeout: float,
    clock: Clock = monotonic_clock,
) -> None:
    """Connect ``sock`` to ``address`` within ``timeout`` seconds.

    ``address`` may be a single address tuple, a bare host string (unix
    sockets), or an iterable of address tuples. When several addresses are
    given they are tried in order until one succeeds or the shared deadline
    expires; the deadline is not reset between addresses.

    Raises :class:`ConnectTimeoutError` if the deadline passes before a
    connection completes. Other ``OSError`` subclasses raised by the socket
    layer (``ConnectionRefusedError``, ``socket.gaierror``, ...) propagate
    unchanged, because they are answers rather than timeouts.
    """
    if timeout < 0:
        raise ValueError("timeout must be non-negative")

    deadline = Deadline(timeout, clock=clock)
    addresses = _normalise_addresses(address)
    last_error: Optional[BaseException] = None

    for addr in addresses:
        remaining = deadline.remaining()
        if remaining <= 0.0:
            raise ConnectTimeoutError(
                "connect deadline expired before attempting address",
                elapsed=timeout - remaining,
                timeout=timeout,
            )

        # ``settimeout`` bounds a single blocking call. The outer deadline
        # still matters because a caller may pass many addresses and the sum
        # of per-address timeouts would otherwise be unbounded.
        sock.settimeout(remaining)
        try:
            sock.connect(addr)
        except (socket.timeout, TimeoutError) as exc:
            last_error = exc
            if deadline.expired():
                raise ConnectTimeoutError(
                    "connect timed out",
                    elapsed=timeout,
                    timeout=timeout,
                ) from exc
            continue
        except OSError:
            raise
        else:
            return

    if last_error is not None:
        raise ConnectTimeoutError(
            "connect timed out for all addresses",
            elapsed=timeout,
            timeout=timeout,
        ) from last_error

    raise ConnectTimeoutError(
        "connect deadline expired with no addresses attempted",
        elapsed=timeout,
        timeout=timeout,
    )
