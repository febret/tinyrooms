"""Shared command context and result types used by all command handlers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from server.connections import LiveConnection
from server.events import CommandError, CommandOutcome, PendingRoomBroadcast
from server.profiles import AccountRecord


@dataclass(frozen=True, slots=True)
class CommandContext:
    """Runtime context passed to command handlers.

    Services are read through the owning runtime so command handlers keep the
    same ``context.profiles``/``context.rooms`` surface without a second
    38-field copy being rebuilt for every command.
    """

    runtime: object
    account: AccountRecord
    connection: LiveConnection
    serialize_user: Callable[[AccountRecord], dict[str, object]]

    @property
    def valid_stickers(self) -> frozenset[str]:
        return self.runtime.cutscenes.valid_stickers

    @property
    def recipes(self) -> dict[str, object]:
        return self.runtime.world.recipes

    def __getattr__(self, name: str) -> object:
        return getattr(self.runtime, name)


def apply_behavior_inventory(
    context: CommandContext,
    outcome: CommandOutcome,
    result: object | None,
) -> None:
    """Refresh the actor's inventory payload after a behavior granted or removed cards.

    Behavior scripts can change inventory through ``give_card``/``remove_card``
    intents, which run inside the dispatcher. The command result must carry the
    refreshed stacks so the client's inventory view updates immediately.
    """

    account_id = getattr(result, "inventory_changed_for", None)
    if not isinstance(account_id, str) or account_id != context.account.id:
        return
    stacks = context.profiles.list_inventory(context.account.id, context.world.id)
    account = context.profiles.get_account_by_id(context.account.id) or context.account
    payload = dict(outcome.payload or {})
    payload["inventory"] = context.cards.serialize_inventory_stacks(stacks)
    payload["user"] = context.serialize_user(account)
    outcome.payload = payload


def merge_behavior_result(
    context: CommandContext,
    outcome: CommandOutcome,
    result: object | None,
) -> None:
    """Fold a dispatched behavior result into a command outcome."""

    if result is None:
        return
    outcome.private_events.extend(getattr(result, "private_events", []))
    outcome.room_broadcasts.extend(getattr(result, "room_broadcasts", []))
    for message in getattr(result, "messages", []):
        if message and not outcome.message:
            outcome.message = message
    apply_behavior_inventory(context, outcome, result)
