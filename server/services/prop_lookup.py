"""Resolve a placed prop instance, honoring the live room layout and lighting."""

from __future__ import annotations

from server.content.worlds import PropInstanceDefinition, WorldDefinition


def resolve_visible_prop(
    world: WorldDefinition,
    room_id: str,
    instance_id: str,
    *,
    layout: object | None = None,
    environment: object | None = None,
    kind_label: str = "prop",
) -> PropInstanceDefinition:
    """Return a room's effective prop instance, rejecting missing or hidden props."""

    room = world.rooms.get(room_id)
    if room is None:
        raise ValueError("That room does not exist.")
    prop = None
    if layout is not None:
        prop = next(
            (candidate for candidate in layout.effective_props(room_id) if candidate.id == instance_id),
            None,
        )
    if prop is None:
        prop = room.props.get(instance_id)
    if prop is None:
        raise ValueError(f"That {kind_label} is not in this room.")
    if environment is not None:
        environment.require_prop_target(room_id, prop.id, prop.prop_id)
    return prop
