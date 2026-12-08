"""Card interaction and serialization helpers."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
import sqlite3
import logging
from typing import Protocol

from server.content.cards import (
    NON_EQUIP_TYPES,
    CardCatalog,
    CardDefinition,
    card_asset_url,
    card_background_url,
)
from server.content.gameplay import DEFAULT_MAX_EQUIPPED
from server.content.sounds import sounds_payload
from server.profiles import AccountRecord, InventoryStack, ProfileRepository
from server.services import dynamic_cards as dynamic_card_store
from server.state.migrations import DatabaseHub
from server.state.world_state import ContainerCardStack, RoomCardStack, WorldStateRepository


class PricingView(Protocol):
    """The subset of card pricing that inventory helpers depend on."""

    def sell_value(self, definition: CardDefinition) -> int: ...

    def is_sellable(self, definition: CardDefinition) -> bool: ...


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CardMutationResult:
    """Outcome of a pickup or drop command."""

    inventory: list[dict[str, object]]
    room_event: dict[str, object]


def require_definition(catalog: CardCatalog, card_def_id: str) -> CardDefinition:
    """Return a loaded card definition, rejecting unknown ids."""

    definition = catalog.cards.get(card_def_id)
    if definition is None:
        raise ValueError(f"Unknown card '{card_def_id}'.")
    return definition


def require_inventory_stack(
    profiles: ProfileRepository,
    world_id: str,
    account_id: str,
    stack_id: str,
) -> InventoryStack:
    """Return an owned inventory stack, rejecting unknown ids."""

    stack = profiles.get_inventory_stack(account_id, world_id, stack_id)
    if stack is None:
        raise ValueError("That card stack is not in your inventory.")
    return stack


def grant_card_to_inventory(
    profiles: ProfileRepository,
    connection: sqlite3.Connection,
    *,
    account_id: str,
    definition: CardDefinition,
    world_id: str,
) -> list[InventoryStack]:
    """Add one copy of a collectible, scoping world cards to the active world."""

    if dynamic_card_store.is_dynamic_card_id(definition.id):
        # Dynamic definitions live in the shared profile database, so their
        # stacks stay global and resolve in every world.
        scope = "global"
    else:
        scope = "world" if definition.source == world_id else "global"
    return profiles.add_inventory_card(
        connection,
        account_id=account_id,
        world_id=world_id if scope == "world" else None,
        card_def_id=definition.id,
        quantity=1,
        scope=scope,
        stack_limit=definition.stack_limit,
    )


def should_auto_equip(definition: CardDefinition) -> bool:
    """Return whether a picked-up card should occupy an equipped slot."""

    return definition.type not in NON_EQUIP_TYPES


def auto_equip_new_stacks(
    profiles: ProfileRepository,
    connection: sqlite3.Connection,
    *,
    account_id: str,
    world_id: str,
    definition: CardDefinition,
    created_stacks: list[InventoryStack],
    equipped_cap: int,
) -> list[InventoryStack]:
    """Equip one newly received stack when the equipped hand has room.

    Called by room pickups and dispenser draws. Admin/GM grants and crafted
    outputs intentionally leave new stacks unequipped.

    Returns the account's visible inventory stacks after any equip change.
    """

    inventory_rows = profiles.list_inventory(account_id, world_id)
    if not should_auto_equip(definition):
        return inventory_rows
    if sum(1 for item in inventory_rows if item.equipped) >= equipped_cap:
        return inventory_rows
    for created_stack in created_stacks:
        if created_stack.equipped:
            continue
        profiles.set_stack_equipped(
            connection,
            account_id=account_id,
            world_id=world_id,
            stack_id=created_stack.stack_id,
            equipped=True,
        )
        inventory_rows = [
            replace(item, equipped=True) if item.stack_id == created_stack.stack_id else item
            for item in inventory_rows
        ]
        break
    return inventory_rows


class CardService:
    """Own serialization and mutation of room/inventory card stacks."""

    def __init__(
        self,
        hub: DatabaseHub,
        profiles: ProfileRepository,
        world_state: WorldStateRepository,
        catalog: CardCatalog,
        world_id: str,
        equipped_caps: dict[int, int] | None = None,
        pricing: PricingView | None = None,
        environment: object | None = None,
    ) -> None:
        self._hub = hub
        self._profiles = profiles
        self._world_state = world_state
        self._catalog = catalog
        self._world_id = world_id
        self._equipped_caps = equipped_caps or {}
        self._pricing = pricing
        self._environment = environment

    def definition(self, card_def_id: str) -> CardDefinition:
        """Return an authored or dynamic card definition by ID."""

        return dynamic_card_store.require_definition(self._catalog, self._profiles, card_def_id)

    def has_definition(self, card_def_id: str) -> bool:
        """Return whether a card id resolves to an authored or dynamic definition."""

        return dynamic_card_store.has_definition(self._catalog, self._profiles, card_def_id)

    def prefetch_dynamic_definitions(self, card_def_ids: list[str]) -> dict[str, CardDefinition]:
        """Batch-resolve dynamic ids for snapshot serialization."""

        return dynamic_card_store.batch_dynamic_definitions(self._catalog, self._profiles, card_def_ids)

    def asset_urls(self, definition: CardDefinition) -> tuple[str, str | None]:
        """Return the served art URLs for a card as ``(still, animation)``."""

        still = card_asset_url(
            self._world_id,
            definition.source,
            definition.image_name,
            missing=definition.image_missing,
        )
        animation = (
            card_asset_url(self._world_id, definition.source, definition.animation_name)
            if definition.animation_name
            else None
        )
        return still, animation

    def back_url(self, definition: CardDefinition) -> str | None:
        """Return the served card-back art: the pack back of the card's source set."""

        for pack in self._catalog.packs.values():
            if pack.source == definition.source:
                return card_asset_url(
                    self._world_id,
                    pack.source,
                    pack.back_image_name,
                    missing=pack.back_image_missing,
                )
        return None

    def serialize_definition(self, definition: CardDefinition) -> dict[str, object]:
        """Serialize a card definition for clients."""

        payload = {
            "back_url": self.back_url(definition),
            "energy_cost": definition.energy_cost,
            "id": definition.id,
            "label": definition.label,
            "description": definition.description,
            "type": definition.type,
            "collectible": definition.collectible,
            "decorative": definition.decorative,
            "stack_limit": definition.stack_limit,
            "one_use": definition.one_use,
            "passive": definition.passive,
            "image_url": card_asset_url(
                self._world_id,
                definition.source,
                definition.image_name,
                missing=definition.image_missing,
            ),
            "background_url": card_background_url(definition.rarity, definition.tags),
            "rarity": definition.rarity,
            "quality": definition.quality,
            "target": definition.target,
            "effect": definition.effect,
            "amount": definition.amount,
            "duration": definition.duration,
            "category": definition.category,
            "cutscene": definition.cutscene,
            "rank": definition.rank,
            "bonuses": definition.bonuses,
            "tags": sorted(definition.tags),
            "quest": definition.quest,
            "sell_price": (
                self._pricing.sell_value(definition)
                if self._pricing is not None and self._pricing.is_sellable(definition)
                else None
            ),
            "sounds": sounds_payload(definition.sounds),
        }
        return payload

    def serialize_core_cards(self) -> list[dict[str, object]]:
        """Serialize core card definitions in authored order."""

        ordered = sorted(
            (
                definition
                for definition in self._catalog.cards.values()
                if definition.type == "core"
            ),
            key=lambda definition: definition.order if definition.order is not None else 0,
        )
        return [
            {**self.serialize_definition(definition), "order": definition.order}
            for definition in ordered
        ]

    def _serialize_stack_base(
        self,
        stack_id: str,
        card_def_id: str,
        quantity: int,
        pinned: bool,
        extra_action: dict[str, str],
        *,
        definition: CardDefinition | None = None,
    ) -> dict[str, object]:
        resolved = definition if definition is not None else self.definition(card_def_id)
        return {
            "stack_id": stack_id,
            "quantity": quantity,
            "pinned": pinned,
            "definition": self.serialize_definition(resolved),
            "quick_actions": [extra_action],
        }

    def _warn_missing_definition(self, stack_id: str, card_def_id: str) -> None:
        logger.warning(
            "Ignoring card stack '%s' with missing definition '%s' referenced in world state.",
            stack_id,
            card_def_id,
        )

    def serialize_inventory_stack(
        self,
        stack: InventoryStack,
        *,
        prefetched: dict[str, CardDefinition] | None = None,
    ) -> dict[str, object] | None:
        """Serialize an inventory stack, or ``None`` when its definition is missing."""

        definition = (prefetched or {}).get(stack.card_def_id)
        if definition is None:
            if not self.has_definition(stack.card_def_id):
                self._warn_missing_definition(stack.stack_id, stack.card_def_id)
                return None
            definition = self.definition(stack.card_def_id)
        payload = self._serialize_stack_base(
            stack.stack_id,
            stack.card_def_id,
            stack.quantity,
            stack.pinned,
            {"label": "Drop", "command": f".drop @card:{stack.stack_id} 1"},
            definition=definition,
        )
        payload["scope"] = stack.scope
        payload["world_id"] = stack.world_id
        payload["equipped"] = stack.equipped
        return payload

    def serialize_inventory_stacks(
        self, stacks: Iterable[InventoryStack]
    ) -> list[dict[str, object]]:
        """Serialize inventory stacks, skipping entries with missing definitions."""

        materialized = list(stacks)
        prefetched = self.prefetch_dynamic_definitions([stack.card_def_id for stack in materialized])
        payloads: list[dict[str, object]] = []
        for stack in materialized:
            payload = self.serialize_inventory_stack(stack, prefetched=prefetched)
            if payload is not None:
                payloads.append(payload)
        return payloads

    def serialize_room_stack(
        self,
        stack: RoomCardStack,
        *,
        prefetched: dict[str, CardDefinition] | None = None,
    ) -> dict[str, object] | None:
        """Serialize a room card stack, or ``None`` when its definition is missing."""

        definition = (prefetched or {}).get(stack.card_def_id)
        if definition is None:
            if not self.has_definition(stack.card_def_id):
                self._warn_missing_definition(stack.stack_id, stack.card_def_id)
                return None
            definition = self.definition(stack.card_def_id)
        payload = self._serialize_stack_base(
            stack.stack_id,
            stack.card_def_id,
            stack.quantity,
            stack.pinned,
            {"label": "Pick up 1", "command": f".pickup @card:{stack.stack_id} 1"},
            definition=definition,
        )
        payload["position"] = [stack.position[0], stack.position[1], stack.position[2]]
        return payload

    def serialize_room_stacks(self, stacks: Iterable[RoomCardStack]) -> list[dict[str, object]]:
        """Serialize room card stacks, skipping entries with missing definitions."""

        materialized = list(stacks)
        prefetched = self.prefetch_dynamic_definitions([stack.card_def_id for stack in materialized])
        payloads: list[dict[str, object]] = []
        for stack in materialized:
            payload = self.serialize_room_stack(stack, prefetched=prefetched)
            if payload is not None:
                payloads.append(payload)
        return payloads

    def serialize_container_stack(
        self,
        stack: ContainerCardStack,
        *,
        prefetched: dict[str, CardDefinition] | None = None,
    ) -> dict[str, object] | None:
        """Serialize a container card stack, or ``None`` when its definition is missing."""

        definition = (prefetched or {}).get(stack.card_def_id)
        if definition is None:
            if not self.has_definition(stack.card_def_id):
                self._warn_missing_definition(stack.stack_id, stack.card_def_id)
                return None
            definition = self.definition(stack.card_def_id)
        payload = self._serialize_stack_base(
            stack.stack_id,
            stack.card_def_id,
            stack.quantity,
            False,
            {"label": "Take 1", "command": f".take @prop:{stack.instance_id} @card:{stack.stack_id} 1"},
            definition=definition,
        )
        payload["placed_by_account_id"] = stack.placed_by_account_id
        return payload

    def serialize_container_stacks(self, stacks: Iterable[ContainerCardStack]) -> list[dict[str, object]]:
        """Serialize container card stacks, skipping entries with missing definitions."""

        materialized = list(stacks)
        prefetched = self.prefetch_dynamic_definitions([stack.card_def_id for stack in materialized])
        payloads: list[dict[str, object]] = []
        for stack in materialized:
            payload = self.serialize_container_stack(stack, prefetched=prefetched)
            if payload is not None:
                payloads.append(payload)
        return payloads

    def list_inventory_payload(self, account_id: str) -> list[dict[str, object]]:
        """Serialize all visible inventory for the current world."""

        return self.serialize_inventory_stacks(
            self._profiles.list_inventory(account_id, self._world_id)
        )

    def pickup(self, account: AccountRecord, room_id: str, stack_id: str, quantity: int) -> CardMutationResult:
        """Move cards from a room stack into inventory atomically."""

        if self._environment is not None:
            self._environment.require_room_target(room_id)
        with self._hub.transaction() as connection:
            stack, deleted = self._world_state.take_room_card(
                connection,
                room_id=room_id,
                stack_id=stack_id,
                quantity=quantity,
            )
            definition = self.definition(stack.card_def_id)
            if dynamic_card_store.is_dynamic_card_id(definition.id):
                pickup_world_id: str | None = None
                pickup_scope = "global"
            else:
                pickup_world_id = self._world_id if definition.collectible else None
                pickup_scope = "world" if definition.collectible else "global"
            created_stacks = self._profiles.add_inventory_card(
                connection,
                account_id=account.id,
                world_id=pickup_world_id,
                card_def_id=stack.card_def_id,
                quantity=quantity,
                scope=pickup_scope,
                stack_limit=definition.stack_limit,
            )
            inventory_rows = auto_equip_new_stacks(
                self._profiles,
                connection,
                account_id=account.id,
                world_id=self._world_id,
                definition=definition,
                created_stacks=created_stacks,
                equipped_cap=self._equipped_caps.get(account.level, DEFAULT_MAX_EQUIPPED),
            )
        event = {
            "type": "room.card.removed" if deleted else "room.card.updated",
            "stack_id": stack.stack_id,
            "room_id": room_id,
            "quantity": 0 if deleted else stack.quantity - quantity,
            "picked_up_by": account.username_display,
            "inventory_stack_ids": [created_stack.stack_id for created_stack in created_stacks],
        }
        return CardMutationResult(
            inventory=self.serialize_inventory_stacks(inventory_rows),
            room_event=event,
        )

    def drop(
        self,
        account: AccountRecord,
        room_id: str,
        stack_id: str,
        quantity: int,
        pos: tuple[float, float, float],
    ) -> CardMutationResult:
        """Move cards from inventory into a room atomically."""

        with self._hub.transaction() as connection:
            inventory_stack, _deleted = self._profiles.remove_inventory_quantity(
                connection,
                account_id=account.id,
                world_id=self._world_id,
                stack_id=stack_id,
                quantity=quantity,
            )
            self.definition(inventory_stack.card_def_id)
            room_stack = self._world_state.add_room_card(
                connection,
                room_id=room_id,
                card_def_id=inventory_stack.card_def_id,
                quantity=quantity,
                pos=pos,
                placed_by_account_id=account.id,
            )
            inventory_rows = self._profiles.list_inventory(account.id, self._world_id)
        event = {
            "type": "room.card.added",
            "room_id": room_id,
            "stack": self.serialize_room_stack(room_stack),
            "dropped_by": account.username_display,
        }
        return CardMutationResult(
            inventory=self.serialize_inventory_stacks(inventory_rows),
            room_event=event,
        )
