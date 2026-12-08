"""Shared prop state/effect payload construction."""

from __future__ import annotations

from server.content.prop_definitions import PropDefinition
from server.content.worlds import WorldDefinition, prop_model_url


def states_payload(world: WorldDefinition, definition: PropDefinition) -> dict[str, str]:
    """Return every mesh state's served model URL."""

    return {
        state_name: prop_model_url(world.id, definition, state_name) or ""
        for state_name in definition.states
    }


def effect_sets_payload(
    world: WorldDefinition, definition: PropDefinition
) -> dict[str, list[dict[str, object]]]:
    """Return every effect set with its serialized effect definitions."""

    return {
        set_name: [
            world.effects[effect_id].serialize()
            for effect_id in effect_ids
            if effect_id in world.effects
        ]
        for set_name, effect_ids in definition.effect_sets.items()
    }


def active_state(
    prop_runtime: object | None,
    room_id: str,
    instance_id: str,
    definition: PropDefinition,
) -> str | None:
    """Return the runtime mesh state, falling back to the authored default."""

    if not definition.states:
        return None
    active = definition.active_state
    if prop_runtime is not None:
        active = prop_runtime.state_for(room_id, instance_id, active)
    return active if active in definition.states else definition.active_state


def active_effect(
    prop_runtime: object | None,
    room_id: str,
    instance_id: str,
    definition: PropDefinition,
) -> str | None:
    """Return the runtime effect set, falling back to the authored default."""

    if not definition.effect_sets:
        return None
    active = definition.active_effect
    if prop_runtime is not None:
        active = prop_runtime.active_for(room_id, instance_id, active)
    return active if active in definition.effect_sets else definition.active_effect
