"""Draft content-graph normalization shared by the World Editor and Publish."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from server.content.common import ContentError
from server.content.exit_props import (
    ARROW_PROP_ID,
    DOOR_PROP_ID,
    EXIT_STYLES_BY_KIND,
    STAIRS_PROP_ID,
    validate_exit_finish,
)
from server.content.lighting import LIGHTING_ENVIRONMENTS
from server.content.prop_definitions import (
    MODEL_RENDER_KINDS,
    PROP_RENDER_KINDS,
    SPLAT_MODEL_SUFFIXES,
)
from server.content.room_grid import parse_room_grid
from server.content.surface_props import validate_sign_style
from server.content.text_props import validate_text
from server.content.wall_props import WALL_PROP_ID, WALL_RENDER_KIND, validate_wall_style
from server.content.worlds import EXIT_TRANSITION_TYPES, MAX_SPRITE_SCALE, MIN_SPRITE_SCALE, PROPS_CONFIG_KEY


DRAFT_FORMAT_VERSION = 1

_SECTION_FILES: tuple[tuple[str, str], ...] = (
    ("world", "world.yaml"),
    ("props", "props/props.yaml"),
    ("rooms", "rooms/rooms.yaml"),
    ("peeps", "peeps/peeps.yaml"),
    ("recipes", "recipes.yaml"),
    ("tasks", "tasks.yaml"),
    ("activities", "activities.yaml"),
)

_YAML_FILE_ORDER: tuple[str, ...] = tuple(file_name for _, file_name in _SECTION_FILES)


@dataclass(frozen=True, slots=True)
class DraftIssue:
    """A structural validation error with a field path."""

    path: str
    message: str

    def to_payload(self) -> dict[str, str]:
        """Return a JSON-serializable representation."""

        return {"path": self.path, "message": self.message}


@dataclass(frozen=True, slots=True)
class DraftReferences:
    """Known identifiers a draft may reference."""

    card_ids: frozenset[str] = frozenset()
    prop_ids: frozenset[str] = frozenset()
    activity_ids: frozenset[str] = frozenset()
    recipe_ids: frozenset[str] = frozenset()


def _read_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ContentError(f"{path} must contain a top-level mapping.")
    return raw


def build_draft(world_path: Path, *, world_id: str) -> dict[str, Any]:
    """Build a fresh draft by copying the published YAML sections."""

    draft: dict[str, Any] = {
        "format_version": DRAFT_FORMAT_VERSION,
        "world_id": world_id,
        "draft_revision": 0,
        "base_published_revision": None,
        "updated_at": None,
    }
    for section, file_name in _SECTION_FILES:
        draft[section] = _read_mapping(world_path / file_name)
    return draft


def draft_yaml_files(draft: dict[str, Any]) -> dict[str, object]:
    """Return the YAML file payloads a draft serializes to."""

    files: dict[str, object] = {}
    for section, file_name in _SECTION_FILES:
        payload = draft.get(section)
        if section == "rooms" and isinstance(payload, dict):
            # Initial room cards were removed: stale drafts must not write them
            # back into room definitions on publish.
            payload = {
                room_id: (
                    {key: value for key, value in room.items() if key != "cards"}
                    if isinstance(room, dict)
                    else room
                )
                for room_id, room in payload.items()
            }
        files[file_name] = payload if isinstance(payload, dict) else {}
    return files


def yaml_file_names() -> tuple[str, ...]:
    """Return the editable YAML file names in publish order."""

    return _YAML_FILE_ORDER


def _issue(issues: list[DraftIssue], path: str, message: str) -> None:
    issues.append(DraftIssue(path=path, message=message))


def _check_identifier_list(
    issues: list[DraftIssue],
    value: Any,
    path: str,
    known: frozenset[str],
    label: str,
) -> None:
    if value is None:
        return
    if not isinstance(value, list):
        _issue(issues, path, f"{label} must be a list.")
        return
    for index, entry in enumerate(value):
        if not isinstance(entry, str) or not entry:
            _issue(issues, f"{path}[{index}]", f"{label} entries must be non-empty strings.")
        elif known and entry not in known:
            _issue(issues, f"{path}[{index}]", f"Unknown {label[:-1]} '{entry}'.")


def _prop_render_kinds(draft_props: Any) -> dict[str, str]:
    kinds = {
        "builtin:text": "text",
        "builtin:sign": "sign",
        "builtin:whiteboard": "whiteboard",
        DOOR_PROP_ID: "door",
        ARROW_PROP_ID: "arrow",
        STAIRS_PROP_ID: "stairs",
        WALL_PROP_ID: WALL_RENDER_KIND,
    }
    if isinstance(draft_props, dict):
        for prop_id, prop in draft_props.items():
            if prop_id == PROPS_CONFIG_KEY or not isinstance(prop, dict):
                continue
            kinds[prop_id] = prop.get("render_kind", "model")
    return kinds


def _prop_one_per_room(draft_props: Any) -> frozenset[str]:
    if not isinstance(draft_props, dict):
        return frozenset()
    return frozenset(
        prop_id
        for prop_id, prop in draft_props.items()
        if isinstance(prop, dict) and prop.get("one_per_room") is True
    )


def _check_room_grid(
    issues: list[DraftIssue],
    room_id: str,
    room: dict[str, Any],
    base: str,
) -> tuple[int, int, int] | None:
    raw = room.get("grid")
    if raw is None:
        return None
    try:
        return parse_room_grid(raw, room_id)
    except ContentError as exc:
        _issue(issues, f"{base}.grid", str(exc))
        return None


def _check_rooms(
    issues: list[DraftIssue],
    rooms: Any,
    references: DraftReferences,
    prop_kinds: dict[str, str],
    single_use_props: frozenset[str],
) -> None:
    if not isinstance(rooms, dict) or not rooms:
        _issue(issues, "rooms", "At least one room is required.")
        return
    room_ids = frozenset(rooms)
    position_rooms: dict[tuple[int, int, int], list[str]] = {}
    unpositioned: list[str] = []
    for room_id, room in rooms.items():
        base = f"rooms.{room_id}"
        if not isinstance(room_id, str) or not room_id:
            _issue(issues, base, "Room id must be a non-empty string.")
        if not isinstance(room, dict):
            _issue(issues, base, "Room must be a mapping.")
            continue
        for field_name in ("label", "board_image"):
            if not isinstance(room.get(field_name), str) or not room.get(field_name):
                _issue(issues, f"{base}.{field_name}", f"Room {field_name} is required.")
        _check_lighting_name(issues, room.get("environment"), f"{base}.environment")
        template = bool(room.get("template", False))
        point = _check_room_grid(issues, room_id if isinstance(room_id, str) else "", room, base)
        if point is not None:
            if template:
                _issue(issues, f"{base}.grid", "Template rooms must not define a grid position.")
            else:
                position_rooms.setdefault(point, []).append(room_id)
        elif not template and room.get("grid") is None:
            unpositioned.append(room_id)
        editor = room.get("editor")
        if editor is not None and not isinstance(editor, dict):
            _issue(issues, f"{base}.editor", "editor must be a mapping.")
        props = room.get("props")
        raw_exits = room.get("exits")
        exit_ids = frozenset(raw_exits) if isinstance(raw_exits, dict) else frozenset()
        if props is not None:
            if not isinstance(props, dict):
                _issue(issues, f"{base}.props", "props must be a mapping.")
            else:
                for instance_id, instance in props.items():
                    instance_path = f"{base}.props.{instance_id}"
                    if not isinstance(instance, dict):
                        _issue(issues, instance_path, "Prop instance must be a mapping.")
                        continue
                    prop_id = instance.get("prop")
                    if not isinstance(prop_id, str) or not prop_id:
                        _issue(issues, f"{instance_path}.prop", "Prop reference is required.")
                    elif references.prop_ids and prop_id not in references.prop_ids:
                        _issue(issues, f"{instance_path}.prop", f"Unknown prop '{prop_id}'.")
                    label = instance.get("label")
                    if label is not None and not isinstance(label, str):
                        _issue(issues, f"{instance_path}.label", "Prop label must be a string.")
                    description = instance.get("description")
                    if description is not None and not isinstance(description, str):
                        _issue(issues, f"{instance_path}.description", "Prop description must be a string.")
                    render_kind = prop_kinds.get(prop_id, "model") if isinstance(prop_id, str) else "model"
                    exit_to = instance.get("exit_to")
                    if exit_to is not None:
                        if not isinstance(exit_to, str) or not exit_to:
                            _issue(issues, f"{instance_path}.exit_to", "Prop exit_to must be a non-empty string.")
                        elif exit_to not in exit_ids:
                            _issue(issues, f"{instance_path}.exit_to", f"Unknown exit '{exit_to}'.")
                    exit_style = instance.get("exit_style")
                    if exit_style is not None:
                        if render_kind not in EXIT_STYLES_BY_KIND:
                            _issue(issues, f"{instance_path}.exit_style", "Only door, arrow, and stairs props may have an exit_style.")
                        else:
                            try:
                                validate_exit_finish(exit_style, render_kind)
                            except ValueError as exc:
                                _issue(issues, f"{instance_path}.exit_style", str(exc))
                    if render_kind == "text":
                        try:
                            validate_text(instance.get("text"))
                        except ValueError as exc:
                            _issue(issues, f"{instance_path}.text", str(exc))
                    elif "text" in instance:
                        _issue(issues, f"{instance_path}.text", "Only text props may have a text recipe.")
                    if render_kind == "sign":
                        try:
                            validate_sign_style(instance.get("sign_style"))
                        except ValueError as exc:
                            _issue(issues, f"{instance_path}.sign_style", str(exc))
                    elif "sign_style" in instance:
                        _issue(issues, f"{instance_path}.sign_style", "Only sign props may have a sign_style.")
                    wall_style = instance.get("wall_style")
                    if wall_style is not None:
                        if render_kind != WALL_RENDER_KIND:
                            _issue(issues, f"{instance_path}.wall_style", "Only wall props may have a wall_style.")
                        else:
                            try:
                                validate_wall_style(wall_style)
                            except ValueError as exc:
                                _issue(issues, f"{instance_path}.wall_style", str(exc))
                single_use_counts: dict[str, int] = {}
                for instance in props.values():
                    if not isinstance(instance, dict):
                        continue
                    prop_id = instance.get("prop")
                    if prop_id in single_use_props:
                        single_use_counts[prop_id] = single_use_counts.get(prop_id, 0) + 1
                for prop_id, count in single_use_counts.items():
                    if count > 1:
                        _issue(issues, f"{base}.props", f"Only one '{prop_id}' prop may be placed per room.")
        exits = room.get("exits")
        if exits is not None:
            if not isinstance(exits, dict):
                _issue(issues, f"{base}.exits", "exits must be a mapping.")
            else:
                for exit_id, exit_definition in exits.items():
                    exit_path = f"{base}.exits.{exit_id}"
                    if not isinstance(exit_definition, dict):
                        _issue(issues, exit_path, "Exit must be a mapping.")
                        continue
                    target = exit_definition.get("target")
                    target_world = exit_definition.get("target_world")
                    has_world = isinstance(target_world, str) and bool(target_world)
                    if target_world is not None and not has_world:
                        _issue(issues, f"{exit_path}.target_world", "Exit target world must be a non-empty string.")
                    if isinstance(target, str) and target:
                        if not has_world and target not in room_ids:
                            _issue(issues, f"{exit_path}.target", f"Exit target '{target}' is not a room.")
                    elif not has_world:
                        _issue(issues, f"{exit_path}.target", "Exit target is required.")
                    transition = exit_definition.get("transition")
                    if transition is not None and transition not in EXIT_TRANSITION_TYPES:
                        allowed = ", ".join(sorted(EXIT_TRANSITION_TYPES))
                        _issue(issues, f"{exit_path}.transition", f"Exit transition must be one of: {allowed}.")
        sprites_enabled = room.get("sprites_enabled")
        if sprites_enabled is not None and not isinstance(sprites_enabled, bool):
            _issue(issues, f"{base}.sprites_enabled", "Room sprites_enabled must be a boolean.")
        sprite_scale = room.get("sprite_scale")
        if sprite_scale is not None:
            if isinstance(sprite_scale, bool) or not isinstance(sprite_scale, (int, float)):
                _issue(issues, f"{base}.sprite_scale", "Room sprite_scale must be a number.")
            elif not MIN_SPRITE_SCALE <= float(sprite_scale) <= MAX_SPRITE_SCALE:
                _issue(
                    issues,
                    f"{base}.sprite_scale",
                    f"Room sprite_scale must be between {MIN_SPRITE_SCALE} and {MAX_SPRITE_SCALE}.",
                )
    if position_rooms:
        for point in sorted(position_rooms):
            room_names = sorted(position_rooms[point], key=str)
            if len(room_names) > 1:
                _issue(
                    issues,
                    "rooms",
                    f"Rooms {room_names} share grid position [{point[0]}, {point[1]}, {point[2]}].",
                )
        for room_id in sorted(unpositioned, key=str):
            _issue(
                issues,
                f"rooms.{room_id}.grid",
                "This room needs a grid position because this world uses a room grid.",
            )


def _check_world(issues: list[DraftIssue], world: Any, room_ids: frozenset[str]) -> None:
    if not isinstance(world, dict):
        _issue(issues, "world", "World must be a mapping.")
        return
    if not isinstance(world.get("id"), str) or not world.get("id"):
        _issue(issues, "world.id", "World id is required.")
    entry_room = world.get("entry_room")
    if not isinstance(entry_room, str) or not entry_room:
        _issue(issues, "world.entry_room", "Entry room is required.")
    elif room_ids and entry_room not in room_ids:
        _issue(issues, "world.entry_room", f"Entry room '{entry_room}' is not defined.")
    _check_lighting_name(issues, world.get("environment"), "world.environment")


def _check_lighting_name(issues: list[DraftIssue], value: Any, path: str) -> None:
    if value is None:
        return
    if not isinstance(value, str) or value.strip().lower() not in LIGHTING_ENVIRONMENTS:
        _issue(
            issues,
            path,
            f"Unknown environment '{value}'. Expected one of {', '.join(LIGHTING_ENVIRONMENTS)}.",
        )


def _check_peeps(issues: list[DraftIssue], peeps: Any, room_ids: frozenset[str]) -> None:
    if peeps is None:
        return
    if not isinstance(peeps, dict):
        _issue(issues, "peeps", "peeps must be a mapping.")
        return
    for peep_id, peep in peeps.items():
        base = f"peeps.{peep_id}"
        if not isinstance(peep, dict):
            _issue(issues, base, "Peep must be a mapping.")
            continue
        if not isinstance(peep.get("label"), str) or not peep.get("label"):
            _issue(issues, f"{base}.label", "Peep label is required.")
        room = peep.get("room")
        if not isinstance(room, str) or not room:
            _issue(issues, f"{base}.room", "Peep room is required.")
        elif room_ids and room not in room_ids:
            _issue(issues, f"{base}.room", f"Unknown room '{room}'.")
        tags = peep.get("tags")
        if tags is not None:
            if not isinstance(tags, list):
                _issue(issues, f"{base}.tags", "Peep tags must be a list.")
            elif any(not str(tag).strip() for tag in tags):
                _issue(issues, f"{base}.tags", "Peep tags must be non-empty.")
        dialog = peep.get("dialog")
        if dialog is not None:
            _check_dialog(issues, dialog, f"{base}.dialog")


def _check_dialog(issues: list[DraftIssue], dialog: Any, base: str) -> None:
    if not isinstance(dialog, dict) or not dialog:
        _issue(issues, base, "Dialog must be a non-empty mapping.")
        return
    if "start" not in dialog:
        _issue(issues, base, "Dialog requires a 'start' node.")
    for node_id, node in dialog.items():
        node_path = f"{base}.{node_id}"
        if not isinstance(node, dict):
            _issue(issues, node_path, "Dialog node must be a mapping.")
            continue
        choices = node.get("choices")
        if not isinstance(choices, list):
            _issue(issues, f"{node_path}.choices", "Dialog node requires a choices list.")
            continue
        for index, choice in enumerate(choices):
            choice_path = f"{node_path}.choices[{index}]"
            if not isinstance(choice, dict):
                _issue(issues, choice_path, "Dialog choice must be a mapping.")
                continue
            if not isinstance(choice.get("label"), str) or not choice.get("label"):
                _issue(issues, f"{choice_path}.label", "Choice label is required.")
            next_node = choice.get("next")
            if next_node is not None and next_node not in dialog:
                _issue(issues, f"{choice_path}.next", f"Unknown dialog node '{next_node}'.")


def validate_structure(draft: dict[str, Any], references: DraftReferences) -> list[DraftIssue]:
    """Validate a draft's shape and reference targets without touching assets."""

    issues: list[DraftIssue] = []
    if not isinstance(draft, dict):
        return [DraftIssue(path="draft", message="Draft must be a mapping.")]
    rooms = draft.get("rooms")
    room_ids = frozenset(rooms) if isinstance(rooms, dict) else frozenset()
    props = draft.get("props")
    _check_world(issues, draft.get("world"), room_ids)
    _check_rooms(issues, rooms, references, _prop_render_kinds(props), _prop_one_per_room(props))
    _check_peeps(issues, draft.get("peeps"), room_ids)
    if props is not None:
        if not isinstance(props, dict):
            _issue(issues, "props", "props must be a mapping.")
        else:
            for prop_id, prop in props.items():
                if prop_id == PROPS_CONFIG_KEY:
                    continue
                prop_path = f"props.{prop_id}"
                if not isinstance(prop, dict):
                    _issue(issues, prop_path, "Prop must be a mapping.")
                    continue
                render_kind = prop.get("render_kind", "model")
                if render_kind not in PROP_RENDER_KINDS:
                    _issue(issues, f"{prop_path}.render_kind", f"Unknown render_kind '{render_kind}'.")
                elif render_kind in MODEL_RENDER_KINDS:
                    model = prop.get("model")
                    if not isinstance(model, str) or not model:
                        _issue(issues, f"{prop_path}.model", "Prop model is required.")
                    elif (
                        render_kind == "splat"
                        and Path(model).suffix.lower() not in SPLAT_MODEL_SUFFIXES
                    ):
                        _issue(
                            issues,
                            f"{prop_path}.model",
                            "Splat props require a .spz or .ply model.",
                        )
                elif isinstance(prop.get("model"), str) and prop.get("model"):
                    _issue(issues, f"{prop_path}.model", f"render_kind '{render_kind}' must not define a model.")
                for field_name in ("behavior", "activity"):
                    value = prop.get(field_name)
                    if value is not None and not isinstance(value, str):
                        _issue(issues, f"{prop_path}.{field_name}", f"Prop {field_name} must be a string.")
                _check_identifier_list(
                    issues, prop.get("content"), f"{prop_path}.content",
                    references.card_ids, "cards",
                )
                _check_identifier_list(
                    issues, prop.get("recipes"), f"{prop_path}.recipes",
                    references.recipe_ids, "recipes",
                )
                cooldown = prop.get("cooldown")
                if cooldown is not None and (
                    isinstance(cooldown, bool) or not isinstance(cooldown, (int, float)) or cooldown < 0
                ):
                    _issue(issues, f"{prop_path}.cooldown", "Prop cooldown must be a non-negative number.")
                if prop.get("one_per_room") is not None and not isinstance(prop.get("one_per_room"), bool):
                    _issue(issues, f"{prop_path}.one_per_room", "Prop one_per_room must be a boolean.")
                default_actions = prop.get("default_actions")
                if default_actions is not None:
                    if not isinstance(default_actions, list):
                        _issue(issues, f"{prop_path}.default_actions", "Prop default_actions must be a list.")
                    else:
                        for index, entry in enumerate(default_actions):
                            if (
                                not isinstance(entry, list)
                                or len(entry) not in (2, 3)
                                or not isinstance(entry[0], str)
                                or not isinstance(entry[1], str)
                            ):
                                _issue(
                                    issues,
                                    f"{prop_path}.default_actions[{index}]",
                                    "Default actions must be [label, command] or [label, command, default] lists.",
                                )
                activity = prop.get("activity")
                if (
                    isinstance(activity, str)
                    and activity
                    and references.activity_ids
                    and activity not in references.activity_ids
                ):
                    _issue(issues, f"{prop_path}.activity", f"Unknown activity '{activity}'.")
    recipes = draft.get("recipes")
    if recipes is not None and not isinstance(recipes, dict):
        _issue(issues, "recipes", "recipes must be a mapping.")
    tasks = draft.get("tasks")
    if tasks is not None and not isinstance(tasks, dict):
        _issue(issues, "tasks", "tasks must be a mapping.")
    activities = draft.get("activities")
    if activities is not None and not isinstance(activities, dict):
        _issue(issues, "activities", "activities must be a mapping.")
    return issues


@dataclass(slots=True)
class DraftInfo:
    """Summary of a persisted draft."""

    world_id: str
    draft_revision: int
    base_published_revision: str | None
    updated_at: str | None
    sections: tuple[str, ...] = field(default_factory=tuple)

    def to_payload(self) -> dict[str, object]:
        """Return a JSON-serializable representation."""

        return {
            "world_id": self.world_id,
            "draft_revision": self.draft_revision,
            "base_published_revision": self.base_published_revision,
            "updated_at": self.updated_at,
            "sections": list(self.sections),
        }
