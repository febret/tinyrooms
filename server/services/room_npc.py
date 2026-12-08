"""NPC serialization, movement, and summon helpers for RoomService."""

from __future__ import annotations

import logging

from server.content.room_grid import direction_between
from server.content.worlds import ExitDefinition, PeepDefinition, RoomDefinition
from server.protocol import peep_enter_event, peep_leave_event
from server.services.prop_actions import exit_command as make_exit_command
from server.services.rooms_types import NpcMoveResult, NpcSummonResult, resolve_npc_move


LOGGER = logging.getLogger("tinyrooms.rooms")


class RoomNpcMixin:
    """RoomService methods that serialize and move NPC peeps."""

    def _room_peeps(
        self,
        room_id: str,
        *,
        vibes_by_id: dict[str, dict[str, object]] | None = None,
    ) -> list[dict[str, object]]:
        return [
            self.serialize_npc(
                peep,
                room_id,
                vibes=(vibes_by_id or {}).get(peep.id),
            )
            for peep in self._npc_peeps_in(room_id)
        ]

    def serialize_npc(
        self,
        peep: PeepDefinition,
        room_id: str | None = None,
        *,
        vibes: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Serialize an NPC definition with the actions available in its room."""

        resolved_room_id = room_id if room_id is not None else self.peep_room(peep)
        room = self._world.rooms.get(resolved_room_id)
        quick_actions = self._visible_prop_actions(room, peep.actions) if room is not None else []
        sprite_payload: dict[str, object] = {}
        position = self._sprites.ensure_npc(peep.id, resolved_room_id)
        if position is not None:
            sprite_payload["sprite"] = {"position": list(position)}
        payload: dict[str, object] = {
            "id": peep.id,
            "kind": "npc",
            "label": peep.label,
            "description": peep.description,
            "room_id": resolved_room_id,
            "image_url": f"/assets/world/{self._world.id}/peeps/{peep.image_name}",
            "quick_actions": quick_actions,
            "tags": list(peep.tags),
            **sprite_payload,
            **({"vibes": vibes} if vibes else {}),
        }
        for state in self._mod_states:
            hook = getattr(state, "npc_payload", None)
            if hook is None:
                continue
            try:
                extra = hook(peep, resolved_room_id)
            except Exception:
                LOGGER.exception("room.mod_npc_payload_failed")
                continue
            if isinstance(extra, dict):
                payload.update(extra)
        return payload

    async def move_npc(self, peep_id: str, exit_id: str) -> NpcMoveResult:
        """Move an NPC through an authored exit and return its room events."""

        peep = self._world.peeps.get(peep_id)
        if peep is None:
            raise ValueError("That peep does not exist.")
        if self._peep_states is None:
            raise ValueError("NPC movement is unavailable.")
        source_room_id = self.peep_room(peep)
        move = resolve_npc_move(self._world, peep, source_room_id, exit_id)
        with self._hub.transaction() as connection:
            self._peep_states.set_in_transaction(connection, peep_id, move.destination_room_id)
        self._peep_states.record(peep_id, move.destination_room_id)
        self._sprites.forget_npc(peep_id)
        source_room = self._world.rooms[move.source_room_id]
        return NpcMoveResult(
            move=move,
            source_event=peep_leave_event(
                peep_id=peep.id,
                label=peep.label,
                room_id=move.source_room_id,
                destination_room_id=move.destination_room_id,
                direction=move.direction,
            ),
            destination_event=peep_enter_event(
                peep_id=peep.id,
                label=peep.label,
                room_id=move.destination_room_id,
                source_room_id=move.source_room_id,
                source_room_label=source_room.label,
                npc=self.describe_npc(peep.id, move.destination_room_id),
            ),
        )

    async def summon_npc(self, peep_id: str, room_id: str) -> NpcSummonResult:
        """Move an NPC directly into a room and return its room events."""

        peep = self._world.peeps.get(peep_id)
        if peep is None:
            raise ValueError("That peep does not exist.")
        if self._peep_states is None:
            raise ValueError("NPC movement is unavailable.")
        if room_id not in self._world.rooms:
            raise ValueError("That room does not exist.")
        source_room_id = self.peep_room(peep)
        if source_room_id == room_id:
            raise ValueError("That peep is already in that room.")
        if self._dialogs is not None and self._dialogs.has_open_session(peep_id):
            raise ValueError(f"{peep.label} is in conversation and cannot leave right now.")
        source_room = self._world.rooms.get(source_room_id)
        if source_room is None:
            raise ValueError("That peep is not in a known room.")
        with self._hub.transaction() as connection:
            self._peep_states.set_in_transaction(connection, peep_id, room_id)
        self._peep_states.record(peep_id, room_id)
        self._sprites.forget_npc(peep_id)
        return NpcSummonResult(
            peep_id=peep.id,
            label=peep.label,
            source_room_id=source_room_id,
            destination_room_id=room_id,
            source_event=peep_leave_event(
                peep_id=peep.id,
                label=peep.label,
                room_id=source_room_id,
                destination_room_id=room_id,
            ),
            destination_event=peep_enter_event(
                peep_id=peep.id,
                label=peep.label,
                room_id=room_id,
                source_room_id=source_room_id,
                source_room_label=source_room.label,
                npc=self.describe_npc(peep.id, room_id),
            ),
        )

    def _exit_direction(self, room: RoomDefinition, exit_definition: ExitDefinition) -> str | None:
        """Return the grid direction for an in-world exit, when it is adjacent."""

        if exit_definition.target_world_id is not None or not exit_definition.target_room_id:
            return None
        target = self._world.rooms.get(exit_definition.target_room_id)
        if target is None:
            return None
        return direction_between(room.grid, target.grid)

    def _serialize_exit(self, room: RoomDefinition, exit_definition: ExitDefinition) -> dict[str, object]:
        return {
            "id": exit_definition.id,
            "label": exit_definition.label,
            "target_room_id": exit_definition.target_room_id,
            "target_world_id": exit_definition.target_world_id,
            "direction": self._exit_direction(room, exit_definition),
            "locked": exit_definition.locked,
            "requires_card_id": exit_definition.requires_card_id,
            "npc_barrier": exit_definition.npc_barrier,
            "transition": exit_definition.transition,
            "quick_action": {"label": exit_definition.label, "command": make_exit_command(exit_definition.id)},
        }
