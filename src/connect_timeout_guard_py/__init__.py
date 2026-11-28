"""Public API for connect_timeout_guard_py.

Only the names re-exported here are part of the supported surface.
"""

from .core import (
    ConnectTimeoutError,
    Deadline,
    connect_with_deadline,
    monotonic_clock,
)

__all__ = [
    "ConnectTimeoutError",
    "Deadline",
    "connect_with_deadline",
    "monotonic_clock",
]
