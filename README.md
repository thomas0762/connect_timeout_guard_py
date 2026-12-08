# connect_timeout_guard_py

Wrap a socket connection attempt with a monotonic-clock deadline that aborts if the TCP handshake does not complete.

```python
import socket

from connect_timeout_guard_py import connect_with_deadline, ConnectTimeoutError

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    connect_with_deadline(sock, ("127.0.0.1", 9), timeout=2.0)
except ConnectTimeoutError as exc:
    print("gave up after", exc.elapsed, "seconds")
except OSError as exc:
    print("connection failed:", exc)
else:
    sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
finally:
    sock.close()
```

## Why this exists

`socket.settimeout` bounds a single blocking call. A caller that iterates over
the addresses returned by `getaddrinfo`, or that retries a connection, can
spend `timeout * len(addresses)` seconds before giving up, and the operating
system's own default can be far longer than any user is willing to wait. This
library tracks one absolute deadline on `time.monotonic()` and shrinks the
per-attempt socket timeout to whatever is left, so the total wait is bounded by
the value the caller asked for.

The trade-off: the deadline is shared across all addresses, and the guard does
not create the socket for you. That keeps it usable with pre-configured
sockets, but it also means the guard cannot retry a socket that the kernel has
already torn down. If you need that, create a fresh socket per address and call
`connect_with_deadline` for each one with the remaining time.

## API

- `monotonic_clock() -> float` — the default clock, a thin wrapper around
  `time.monotonic`.
- `Deadline(timeout, clock=monotonic_clock)` — an absolute monotonic deadline.
  `remaining()` returns seconds left, clamped at `0.0`; `expired()` reports
  whether the deadline has passed; `expires_at` is the absolute timestamp.
- `connect_with_deadline(sock, address, timeout, clock=monotonic_clock)` —
  connect `sock` to `address`, which may be a single address tuple, a bare
  string (for unix sockets), or an iterable of address tuples. Raises
  `ConnectTimeoutError` when the deadline passes first. Other `OSError`
  subclasses such as `ConnectionRefusedError` propagate unchanged.
- `ConnectTimeoutError` — subclasses `OSError` and carries `elapsed` and
  `timeout` attributes.

## The awkward edge

A timeout of `0.0` is legal and means "do not wait": the guard raises
`ConnectTimeoutError` before touching the socket. A negative timeout is a
programming error and raises `ValueError` immediately. Note also that
`connect_with_deadline` does not reset the clock between addresses — a second
address gets only the time the first one left behind, which is the point, but
it can surprise anyone who expects each attempt to get the full timeout.

## Design notes

The window stores values eagerly rather than keeping running aggregates. Running
sums drift with floating point over long streams, and recomputing from a small
buffer is cheap enough that the drift is not worth the speed.

