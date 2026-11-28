"""Deterministic tests for connect_timeout_guard_py.

Every test injects a fake clock. No test sleeps, and no test depends on wall
clock time, so the suite is stable on slow CI machines.
"""

import os
import socket
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from connect_timeout_guard_py import (  # noqa: E402
    ConnectTimeoutError,
    Deadline,
    connect_with_deadline,
    monotonic_clock,
)


class FakeClock:
    """A monotonic clock whose value only moves when the test moves it."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class RecordingSocket:
    """Socket double that records ``settimeout`` and ``connect`` calls."""

    def __init__(self, outcomes):
        # ``outcomes`` is a list of exceptions or None, consumed per connect.
        self.outcomes = list(outcomes)
        self.timeouts = []
        self.connected = []

    def settimeout(self, value):
        self.timeouts.append(value)

    def connect(self, address):
        self.connected.append(address)
        if not self.outcomes:
            return
        outcome = self.outcomes.pop(0)
        if outcome is not None:
            raise outcome


class TestDeadline(unittest.TestCase):
    def test_remaining_decreases_with_clock(self):
        clock = FakeClock()
        deadline = Deadline(5.0, clock=clock)
        self.assertAlmostEqual(deadline.remaining(), 5.0)
        clock.advance(2.0)
        self.assertAlmostEqual(deadline.remaining(), 3.0)

    def test_remaining_clamps_at_zero(self):
        clock = FakeClock()
        deadline = Deadline(1.0, clock=clock)
        clock.advance(10.0)
        self.assertEqual(deadline.remaining(), 0.0)
        self.assertTrue(deadline.expired())

    def test_zero_timeout_is_immediately_expired(self):
        clock = FakeClock()
        deadline = Deadline(0.0, clock=clock)
        self.assertTrue(deadline.expired())
        self.assertEqual(deadline.remaining(), 0.0)

    def test_negative_timeout_rejected(self):
        with self.assertRaises(ValueError):
            Deadline(-1.0, clock=FakeClock())

    def test_expires_at_is_absolute(self):
        clock = FakeClock(start=100.0)
        deadline = Deadline(3.0, clock=clock)
        self.assertEqual(deadline.expires_at, 103.0)

    def test_monotonic_clock_is_callable(self):
        self.assertIsInstance(monotonic_clock(), float)


class TestConnectWithDeadline(unittest.TestCase):
    def test_single_address_success(self):
        clock = FakeClock()
        sock = RecordingSocket([None])
        connect_with_deadline(sock, ("127.0.0.1", 80), 5.0, clock=clock)
        self.assertEqual(sock.connected, [("127.0.0.1", 80)])
        self.assertEqual(len(sock.timeouts), 1)
        self.assertAlmostEqual(sock.timeouts[0], 5.0)

    def test_retries_second_address_after_timeout(self):
        clock = FakeClock()
        sock = RecordingSocket([socket.timeout("slow"), None])
        connect_with_deadline(
            sock,
            [("127.0.0.1", 80), ("127.0.0.1", 81)],
            5.0,
            clock=clock,
        )
        self.assertEqual(len(sock.connected), 2)
        self.assertEqual(sock.connected[1], ("127.0.0.1", 81))

    def test_deadline_expired_before_first_address(self):
        clock = FakeClock()
        sock = RecordingSocket([None])
        with self.assertRaises(ConnectTimeoutError) as ctx:
            connect_with_deadline(sock, ("127.0.0.1", 80), 0.0, clock=clock)
        self.assertEqual(sock.connected, [])
        self.assertEqual(ctx.exception.timeout, 0.0)

    def test_timeout_after_clock_advances_raises(self):
        clock = FakeClock()

        class AdvancingSocket(RecordingSocket):
            def connect(self, address):
                self.connected.append(address)
                clock.advance(10.0)
                raise socket.timeout("slow")

        sock = AdvancingSocket([None])
        with self.assertRaises(ConnectTimeoutError) as ctx:
            connect_with_deadline(sock, ("127.0.0.1", 80), 5.0, clock=clock)
        self.assertEqual(ctx.exception.timeout, 5.0)

    def test_connection_refused_propagates(self):
        clock = FakeClock()
        sock = RecordingSocket([ConnectionRefusedError("nope")])
        with self.assertRaises(ConnectionRefusedError):
            connect_with_deadline(sock, ("127.0.0.1", 80), 5.0, clock=clock)

    def test_bare_string_address_accepted(self):
        clock = FakeClock()
        sock = RecordingSocket([None])
        connect_with_deadline(sock, "/tmp/socket", 5.0, clock=clock)
        self.assertEqual(sock.connected, ["/tmp/socket"])

    def test_negative_timeout_rejected(self):
        clock = FakeClock()
        sock = RecordingSocket([None])
        with self.assertRaises(ValueError):
            connect_with_deadline(sock, ("127.0.0.1", 80), -1.0, clock=clock)

    def test_remaining_timeout_shrinks_across_addresses(self):
        clock = FakeClock()

        class SlowFirstSocket(RecordingSocket):
            def connect(self, address):
                self.connected.append(address)
                if len(self.connected) == 1:
                    clock.advance(2.0)
                    raise socket.timeout("slow")

        sock = SlowFirstSocket([None, None])
        connect_with_deadline(
            sock,
            [("127.0.0.1", 80), ("127.0.0.1", 81)],
            5.0,
            clock=clock,
        )
        self.assertAlmostEqual(sock.timeouts[0], 5.0)
        self.assertAlmostEqual(sock.timeouts[1], 3.0)

    def test_connect_timeout_error_is_oserror(self):
        self.assertTrue(issubclass(ConnectTimeoutError, OSError))

    def test_empty_address_list_raises(self):
        clock = FakeClock()
        sock = RecordingSocket([])
        with self.assertRaises(ConnectTimeoutError):
            connect_with_deadline(sock, [], 5.0, clock=clock)


if __name__ == "__main__":
    unittest.main()
