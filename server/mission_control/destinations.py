"""Destination validation and repair candidates for player entry."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Request

from server.mission_control.registry import SPAWNED, STATUS_RUNNING, InstanceRecord


class EntryError(HTTPException):
    """A player-entry failure carrying a machine-readable code and repair data."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        data: dict[str, object] | None = None,
    ) -> None:
        super().__init__(status_code, message)
        self.code = code
        self.data = data


def instance_label(record: InstanceRecord) -> str:
    """Return a human-readable instance label for entry errors."""

    return f"'{record.name}' ({record.instance_id})"


def format_client_url(record: InstanceRecord) -> str:
    """Validate and return an instance's browser URL."""

    value = record.client_url or ""
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname
            and parsed.port != 0
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and "?" not in value
            and "#" not in value
            and not any(character.isspace() or character == "\\" for character in value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise EntryError(
            409,
            "entry_instance_client_url",
            f"Destination client URL for {instance_label(record)} is invalid.",
        )
    return value


async def validate_running_destination(runtime, record: InstanceRecord) -> str:
    """Validate a running instance's identity and client URL, without host checks."""

    status = runtime.registry.snapshot(record)["status"]
    label = instance_label(record)
    if not record.registered_at:
        if status == STATUS_RUNNING:
            raise EntryError(
                503,
                "entry_instance_not_registered",
                f"Instance {label} is running but has not re-registered since Mission Control restarted. "
                "It should reconnect within a few seconds; retry, or restart it in Server Manager.",
            )
        raise EntryError(
            503,
            "entry_instance_not_registered",
            f"Instance {label} is {status.replace('_', ' ')} and has not registered with Mission Control. "
            "Start or restart it in Server Manager.",
        )
    if status != STATUS_RUNNING:
        raise EntryError(
            503,
            "entry_instance_not_running",
            f"Instance {label} is {status.replace('_', ' ')}. Start it in Server Manager, then retry.",
        )
    if not record.world_id:
        raise EntryError(
            409,
            "entry_instance_no_world",
            f"Instance {label} has not reported a world identity. Restart it in Server Manager.",
        )
    if record.source == SPAWNED:
        users_path = (record.spawn_config or {}).get("users_path")
        if not users_path or Path(str(users_path)).resolve() != runtime.config.users_path.resolve():
            raise EntryError(
                409,
                "entry_instance_db_mismatch",
                f"Instance {label} does not use the shared player database.",
            )
    client_url = format_client_url(record)
    try:
        response = await runtime.http.get(
            f"{record.endpoint.rstrip('/')}{record.base_path}/health", timeout=5.0
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise EntryError(
            503,
            "entry_instance_unreachable",
            f"Instance {label} is registered but could not be reached. Retry, or restart it in Server Manager.",
        ) from exc
    if (
        not isinstance(data, dict)
        or data.get("world_id") != record.world_id
        or data.get("instance_id") != record.instance_id
    ):
        raise EntryError(
            409,
            "entry_instance_identity",
            f"Instance {label} health response does not match its registration. Restart it in Server Manager.",
        )
    return client_url


def is_runnable(runtime, record: InstanceRecord) -> bool:
    """Return whether an instance is registered and currently running."""

    return bool(record.registered_at) and runtime.registry.snapshot(record)["status"] == STATUS_RUNNING


def repair_candidates(
    runtime,
    request: Request,
    world_id: str,
    *,
    saved_instance_id: str | None = None,
    successor_instance_id: str | None = None,
) -> list[dict[str, object]]:
    """Return runnable same-world instances a player could explicitly choose."""

    candidates: list[dict[str, object]] = []
    for record in runtime.registry.list():
        if record.instance_id == saved_instance_id or record.world_id != world_id:
            continue
        if not record.registered_at:
            continue
        if runtime.registry.snapshot(record)["status"] != STATUS_RUNNING:
            continue
        try:
            client_url = format_client_url(record)
        except HTTPException:
            continue
        if urlsplit(client_url).hostname != request.url.hostname:
            continue
        candidates.append(
            {
                "instance_id": record.instance_id,
                "world_id": record.world_id,
                "label": record.name,
                "client_url": client_url,
                "entry_room_id": record.entry_room_id,
                "replacement": record.instance_id == successor_instance_id,
            }
        )
    candidates.sort(
        key=lambda candidate: (
            not candidate["replacement"],
            str(candidate["label"]).casefold(),
            str(candidate["instance_id"]),
        )
    )
    return candidates
