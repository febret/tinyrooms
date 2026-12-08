"""Dependency-free event and error value types shared across layers.

Keeping these here lets services raise command errors and queue room broadcasts
without importing the command layer, which would create an import cycle.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class CommandError(ValueError):
    """Raised when a command is rejected."""


@dataclass(frozen=True, slots=True)
class PendingRoomBroadcast:
    """A room event waiting to be broadcast."""

    room_id: str
    event: dict[str, object]


@dataclass(slots=True)
class CommandOutcome:
    """Result of executing a command handler."""

    message: str | None = None
    code: str | None = None
    payload: dict[str, object] | None = None
    private_events: list[dict[str, object]] = field(default_factory=list)
    room_broadcasts: list[PendingRoomBroadcast] = field(default_factory=list)
    snapshot: dict[str, object] | None = None
    toast: bool = True
    log: bool = True
