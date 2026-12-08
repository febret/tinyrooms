"""Factory for building a command context from runtime state."""

from __future__ import annotations

from collections.abc import Callable

from server.commands.outcomes import CommandContext
from server.profiles import AccountRecord


def build_command_context(
    runtime: object,
    *,
    account: AccountRecord,
    connection: object,
    serialize_user: Callable[[AccountRecord], dict[str, object]],
) -> CommandContext:
    """Build a command context for *account*.

    The connection may be a live socket or a synthetic stand-in used by
    out-of-band dispatch (mission control); handlers read ``room_id`` and
    ``account_id``/``username``/``generation`` from it.
    """

    return CommandContext(
        runtime=runtime,
        account=account,
        connection=connection,
        serialize_user=serialize_user,
    )
