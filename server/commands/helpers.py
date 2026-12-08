"""Shared command argument and context helpers.

These live outside ``server.commands.core`` so sibling command modules can use
them without importing the core module and creating an import cycle.
"""

from __future__ import annotations

import math

from server.commands.outcomes import CommandContext, CommandError


def _parse_quantity(args: tuple[str, ...], index: int = 1) -> int:
    """Parse a positive integer quantity argument."""

    if len(args) <= index:
        return 1
    try:
        quantity = int(args[index])
    except ValueError as exc:
        raise CommandError("Quantity must be an integer.") from exc
    if quantity < 1:
        raise CommandError("Quantity must be at least 1.")
    return quantity


def _parse_drop_position(args: tuple[str, ...]) -> tuple[float, float, float]:
    """Parse and clamp an optional x/y/z drop position."""

    coordinates = [50.0, 50.0, 0.0]
    for index in range(3):
        argument_index = 2 + index
        if len(args) <= argument_index:
            break
        try:
            coordinates[index] = float(args[argument_index])
        except ValueError as exc:
            raise CommandError("Drop position coordinates must be numbers.") from exc
    if not all(math.isfinite(value) for value in coordinates):
        raise CommandError("Drop position coordinates must be finite numbers.")
    return (
        min(100.0, max(0.0, coordinates[0])),
        min(100.0, max(0.0, coordinates[1])),
        min(50.0, max(0.0, coordinates[2])),
    )


def require_room_id(context: CommandContext) -> str:
    """Return the actor's room id or reject the command."""

    if context.connection.room_id is None:
        raise CommandError("You are not currently in a room.")
    return context.connection.room_id
