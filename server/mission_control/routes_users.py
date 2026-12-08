"""Mission Control user, inventory, destination, and vibe management routes."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from server.mission_control.destinations import (
    repair_candidates,
    validate_running_destination,
)
from server.mission_control.http_helpers import (
    enforce_post as _enforce_post,
    json_error as _json_error,
    require_operator as _require_operator,
    runtime_of as _runtime,
)


router = APIRouter()


class EditUserPayload(BaseModel):
    """User edit payload."""

    fields: dict[str, object]


class AddInventoryPayload(BaseModel):
    """Inventory grant payload."""

    card_def_id: str
    quantity: int = 1
    world_id: str | None = None
    scope: str = "global"


class EditInventoryPayload(BaseModel):
    """Inventory quantity edit payload."""

    quantity: int


class EditVibePayload(BaseModel):
    """Vibe edit payload."""

    store: str
    world_id: str = ""
    source_peep_id: str
    target_peep_id: str
    value: int


class RepairUserDestinationPayload(BaseModel):
    """Operator destination-repair payload."""

    instance_id: str


@router.get("/api/mission-control/users")
async def list_users(request: Request, q: str | None = None, limit: int = 50) -> dict[str, object]:
    """Search or list accounts."""

    _require_operator(request)
    runtime = _runtime(request)
    return {"ok": True, "users": runtime.users.search(q, limit=max(1, min(limit, 200)))}


@router.get("/api/mission-control/users/{account_id}")
async def user_detail(request: Request, account_id: str) -> dict[str, object]:
    """Return an account and its related rows."""

    _require_operator(request)
    runtime = _runtime(request)
    detail = runtime.users.detail(account_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Account not found.")
    return {"ok": True, "user": detail}


@router.patch("/api/mission-control/users/{account_id}")
async def edit_user(request: Request, account_id: str, payload: EditUserPayload) -> dict[str, object]:
    """Apply supported edits to an account."""

    runtime = _runtime(request)
    session = _require_operator(request)
    _enforce_post(request, session)
    try:
        updated = runtime.users.edit("operator", account_id, payload.fields)
    except ValueError as exc:
        return _json_error(400, "user_edit_rejected", str(exc))
    return {"ok": True, "user": updated}


@router.post("/api/mission-control/users/{account_id}/inventory")
async def add_inventory(
    request: Request, account_id: str, payload: AddInventoryPayload
) -> dict[str, object]:
    """Grant one new inventory stack to a player."""

    runtime = _runtime(request)
    session = _require_operator(request)
    _enforce_post(request, session)
    try:
        stack = runtime.users.add_inventory(
            "operator",
            account_id,
            payload.card_def_id,
            payload.quantity,
            payload.world_id,
            payload.scope,
        )
    except ValueError as exc:
        return _json_error(400, "inventory_rejected", str(exc))
    return {"ok": True, "stack": stack}


@router.patch("/api/mission-control/users/{account_id}/inventory/{stack_id}")
async def edit_inventory_stack(
    request: Request,
    account_id: str,
    stack_id: str,
    payload: EditInventoryPayload,
) -> dict[str, object]:
    """Set the quantity of one owned inventory stack."""

    runtime = _runtime(request)
    session = _require_operator(request)
    _enforce_post(request, session)
    try:
        runtime.users.edit_inventory("operator", account_id, stack_id, payload.quantity)
    except ValueError as exc:
        return _json_error(400, "inventory_rejected", str(exc))
    return {"ok": True}


@router.delete("/api/mission-control/users/{account_id}/inventory/{stack_id}")
async def delete_inventory_stack(
    request: Request, account_id: str, stack_id: str
) -> dict[str, object]:
    """Delete one owned inventory stack."""

    runtime = _runtime(request)
    session = _require_operator(request)
    _enforce_post(request, session)
    try:
        runtime.users.delete_inventory("operator", account_id, stack_id)
    except ValueError as exc:
        return _json_error(400, "inventory_rejected", str(exc))
    return {"ok": True}


@router.get("/api/mission-control/vibes")
async def list_vibes(request: Request, q: str | None = None, limit: int = 200) -> dict[str, object]:
    """List vibe rows from the profile DB and reachable spawned world DBs."""

    _require_operator(request)
    runtime = _runtime(request)
    return {
        "ok": True,
        "stores": runtime.vibes.stores(),
        **runtime.vibes.list_rows(q, limit=max(1, min(limit, 500))),
    }


@router.patch("/api/mission-control/vibes")
async def edit_vibe(request: Request, payload: EditVibePayload) -> dict[str, object]:
    """Upsert one directed vibe score."""

    runtime = _runtime(request)
    session = _require_operator(request)
    _enforce_post(request, session)
    try:
        row = runtime.vibes.edit(
            "operator",
            payload.store,
            payload.world_id,
            payload.source_peep_id,
            payload.target_peep_id,
            payload.value,
        )
    except ValueError as exc:
        return _json_error(400, "vibes_rejected", str(exc))
    return {"ok": True, "vibe": row}


@router.delete("/api/mission-control/vibes")
async def delete_vibe(
    request: Request,
    store: str,
    source_peep_id: str,
    target_peep_id: str,
    world_id: str = "",
) -> dict[str, object]:
    """Delete one directed vibe score."""

    runtime = _runtime(request)
    session = _require_operator(request)
    _enforce_post(request, session)
    try:
        runtime.vibes.delete("operator", store, world_id, source_peep_id, target_peep_id)
    except ValueError as exc:
        return _json_error(400, "vibes_rejected", str(exc))
    return {"ok": True}


@router.get("/api/mission-control/users/{account_id}/destination")
async def user_destination(request: Request, account_id: str) -> dict[str, object]:
    """Show a player's saved destination and valid same-world replacements."""

    _require_operator(request)
    runtime = _runtime(request)
    profile = runtime.profiles.get_user_profile(account_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Player profile not found.")
    saved_instance_id = profile.last_instance_id
    record = runtime.registry.get(saved_instance_id) if saved_instance_id else None
    retirement = runtime.retired.get(saved_instance_id)
    successor = retirement.get("successor_instance_id") if retirement else None
    candidates = repair_candidates(
        runtime,
        request,
        profile.last_world_id,
        saved_instance_id=saved_instance_id,
        successor_instance_id=successor if isinstance(successor, str) else None,
    )
    return {
        "ok": True,
        "world_id": profile.last_world_id,
        "saved_instance_id": saved_instance_id,
        "status": runtime.registry.snapshot(record)["status"] if record is not None else None,
        "retired": retirement is not None,
        "successor_instance_id": successor if isinstance(successor, str) else None,
        "candidates": candidates,
    }


@router.post("/api/mission-control/users/{account_id}/destination")
async def repair_user_destination(
    request: Request,
    account_id: str,
    payload: RepairUserDestinationPayload,
) -> dict[str, object]:
    """Point one player's saved destination at another running same-world instance."""

    runtime = _runtime(request)
    session = _require_operator(request)
    _enforce_post(request, session)
    profile = runtime.profiles.get_user_profile(account_id)
    if profile is None:
        return _json_error(404, "profile_missing", "Player profile not found.")
    record = runtime.registry.get(payload.instance_id)
    if record is None:
        return _json_error(404, "destination_missing", "Destination instance is not registered.")
    if record.world_id != profile.last_world_id:
        return _json_error(
            400, "destination_world_mismatch", "Destination must serve the player's saved world."
        )
    try:
        client_url = await validate_running_destination(runtime, record)
    except HTTPException as exc:
        return _json_error(
            exc.status_code,
            str(getattr(exc, "code", "destination_invalid")),
            str(exc.detail),
        )
    if urlsplit(client_url).hostname != request.url.hostname:
        return _json_error(
            400, "destination_host_mismatch", "Destination must use the player entry hostname."
        )
    runtime.profiles.remember_instance(account_id, record.instance_id)
    runtime.audit.record(
        "operator",
        "user.destination",
        target=account_id,
        detail={"instance_id": record.instance_id, "world_id": record.world_id},
    )
    return {
        "ok": True,
        "instance_id": record.instance_id,
        "world_id": record.world_id,
        "client_url": client_url,
    }
