"""Transient runtime overrides for prop mesh states, effect sets, and lights.

Authored defaults live in YAML. This in-memory service only tracks switches made
through the runtime API; a restart or room reset falls back to the authored
default. Keeping all three maps together guarantees a single ``clear_room`` call
resets every prop override for that room.
"""

from __future__ import annotations

from typing import Generic, TypeVar

T = TypeVar("T")


class _RoomMap(Generic[T]):
    def __init__(self) -> None:
        self._values: dict[tuple[str, str], T] = {}

    def get(self, room_id: str, instance_id: str, default: T | None = None) -> T | None:
        return self._values.get((room_id, instance_id), default)

    def set(self, room_id: str, instance_id: str, value: T) -> None:
        self._values[(room_id, instance_id)] = value

    def clear_room(self, room_id: str) -> None:
        for key in [key for key in self._values if key[0] == room_id]:
            del self._values[key]

    def clear(self) -> None:
        self._values.clear()


class PropRuntimeState:
    """Track per-instance prop state, effect, and light overrides."""

    def __init__(self) -> None:
        self._states: _RoomMap[str] = _RoomMap()
        self._effects: _RoomMap[str] = _RoomMap()
        self._lights: _RoomMap[bool] = _RoomMap()

    def state_for(self, room_id: str, instance_id: str, default: str | None) -> str | None:
        """Return the runtime mesh-state override, or the authored default."""

        return self._states.get(room_id, instance_id, default)

    def set_state(self, room_id: str, instance_id: str, value: str) -> None:
        self._states.set(room_id, instance_id, value)

    def active_for(self, room_id: str, instance_id: str, default: str | None) -> str | None:
        """Return the runtime effect-set override, or the authored default."""

        return self._effects.get(room_id, instance_id, default)

    def set_effect(self, room_id: str, instance_id: str, value: str) -> None:
        self._effects.set(room_id, instance_id, value)

    def is_on(self, room_id: str, instance_id: str, default: bool = True) -> bool:
        """Return whether a light fixture is switched on."""

        return bool(self._lights.get(room_id, instance_id, default))

    def toggle(self, room_id: str, instance_id: str, default: bool = True) -> bool:
        """Flip a fixture's runtime state and return the new value."""

        value = not self.is_on(room_id, instance_id, default)
        self._lights.set(room_id, instance_id, value)
        return value

    def clear_room(self, room_id: str) -> None:
        """Drop every prop override recorded for one room."""

        self._states.clear_room(room_id)
        self._effects.clear_room(room_id)
        self._lights.clear_room(room_id)

    def clear(self) -> None:
        self._states.clear()
        self._effects.clear()
        self._lights.clear()
