"""FastAPI assembly and lifespan for the Tinyrooms Milestone 1 backend."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, fields
from pathlib import Path
import json
import logging
import sqlite3
import time
import uuid
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from server.accounts import AccountConflictError, AccountService, AuthenticationError, LoginResult
from server.base_path import BasePathMiddleware
from server.behaviors.dispatcher import BehaviorDispatcher
from server.behaviors.events import BehaviorEvent, PeepRef
from server.behaviors.loader import BehaviorLoader
from server.behaviors.activity_ticker import ActivityTicker
from server.behaviors.ticker import RoomTicker
from server.broadcast import broadcast_room_event as _broadcast_room_event
from server.broadcast import deliver_behavior_result as _deliver_behavior_result
from server.commands.context import build_command_context
from server.commands.core import build_registry, dispatch_command
from server.commands.outcomes import CommandError, PendingRoomBroadcast
from server.commands.parser import CommandParseError, parse_command
from server.commands.registry import CommandRegistry
from server.config import AppConfig, load_config
from server.instance_policy import InstancePolicyStore
from server.connections import ConnectionRegistry, LiveConnection
from server.content.bundle import WorldBundle, load_world_bundle
from server.content.cards import CardCatalog, ContentError
from server.content.gameplay import GameplayContent
from server.content.worlds import WorldDefinition
from server.logging_ring import install_log_ring, remove_log_ring
from server.mc_api import router as mc_router
from server.mc_client import McClient
from server.mods import ModDefinition, LoadedMods, board_designs_payload, load_mods
from server.profiles import AccountRecord, ProfileRepository, SessionRecord
from server.runtime_state import RuntimeState, _build_runtime
from server.serialization import serialize_account as _serialize_account
from server.routes import chiptune as chiptune_routes
from server.routes import cutscenes as cutscene_routes
from server.routes import guest_invites as guest_invite_routes
from server.routes import prop_editor as prop_editor_routes
from server.routes import room_layout as room_layout_routes
from server.routes import surfaces as surface_routes
from server.routes import world_editor as world_editor_routes
from server.routes.activity_bridge import handle_activity_result
from server.routes.common import (
    enforce_authenticated_post as _shared_enforce_post,
    require_session as _shared_require_session,
    set_session_cookies as _shared_set_session_cookies,
)
from server.routes.static_files import register_static_routes
from server.protocol import (
    PROTOCOL_VERSION,
    ClientRtcPresenceEnvelope,
    ClientRtcSignalEnvelope,
    ProtocolError,
    error_envelope,
    parse_client_message,
    presence_enter_event,
    presence_leave_event,
    result_envelope,
    room_snapshot_envelope,
    visible_rejection_event,
)
from server.security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    RateLimitError,
    RateLimiter,
    SecurityError,
    require_matching_csrf,
    validate_origin,
)
from server.services.activities import ActivityService
from server.services.cutscenes import CutsceneService
from server.services.activity_results import ActivityResultService
from server.services.actions import ActionsService
from server.services.audit import AuditService
from server.services.card_database import CardDatabaseService
from server.services.cards import CardService
from server.services.containers import ContainerService
from server.services.crafting import CraftingService
from server.services.cross_world import CrossWorldService
from server.services.dialogs import DialogService
from server.services.dispensers import DispenserService
from server.services.dynamic_cards import DynamicCardDrops
from server.services.environment import EnvironmentService
from server.services.friends import FriendsService
from server.services.guest_invites import GuestInviteService
from server.services.inventory import InventoryService
from server.services.lighting import LightingService
from server.services.memories import MemoryService
from server.services.ownership import OwnershipService
from server.services.peep_collection import PeepCollectionService
from server.services.phone_messages import PhoneMessageService
from server.services.powers import PowersService
from server.services.pricing import CardPricingService
from server.services.progression import ProgressionService
from server.services.prop_editor import PropEditorService
from server.services.prop_shop import PropShopService
from server.services.prop_surfaces import PropSurfaceService
from server.services.whiteboard_images import WhiteboardImageStore
from server.services.room_layout import RoomLayoutService
from server.services.rooms import RoomService
from server.services.rtc import relay_signal as _relay_rtc_signal
from server.services.rtc import set_audio_presence as _set_audio_presence
from server.services.shop import ShopService
from server.services.stats import StatsService
from server.services.vibes import VibesService
from server.services.stickers import (
    custom_sticker_name,
    decode_png_data_url,
    normalize_design,
    write_custom_sticker,
)
from server.services.tasks import TaskService
from server.services.titles import TitleService
from server.services.world_editor import WorldEditorService
from server.state.migrations import DatabaseHub, ensure_profile_database, ensure_world_database
from server.state.npc_peep_states import NpcPeepStateRepository
from server.state.world_state import WorldStateRepository


LOGGER = logging.getLogger("tinyrooms.server")


def _log_event(event: str, **fields: object) -> None:
    """Write one structured log record without request bodies or credentials.

    This runs for every request, command and connect. The level check comes
    first: serialising a record that is then discarded is pure overhead on the
    event loop, and INFO is off by default.
    """

    if not LOGGER.isEnabledFor(logging.INFO):
        return
    LOGGER.info(json.dumps({"event": event, **fields}, separators=(",", ":")))


class AuthRequest(BaseModel):
    """Create-account or login request payload."""

    username: str = Field(min_length=3, max_length=24)
    password: str = Field(min_length=8, max_length=256)
    passphrase: str | None = None


class StickerConfirmRequest(BaseModel):
    """Sticker confirmation request payload.

    A preset choice sends ``sticker``. A custom render sends ``image`` (a PNG
    data URL) plus ``design`` (the recipe used to re-edit the sticker).
    """

    sticker: str | None = None
    image: str | None = None
    design: dict[str, object] | None = None


class ActivityBridgeRequest(BaseModel):
    """Activity bridge request payload."""

    type: str
    payload: dict[str, object] = Field(default_factory=dict)



def _client_source_key(request: Request) -> str:
    client = request.client
    return "unknown" if client is None else client.host


def _json_error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"ok": False, "code": code, "message": message})


def _set_session_cookies(response: Response, *, token: str, csrf_token: str, expires_at: str) -> None:
    _shared_set_session_cookies(
        response,
        token=token,
        csrf_token=csrf_token,
        expires_at=expires_at,
    )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def _auth_response(runtime: RuntimeState, result: LoginResult, account: AccountRecord) -> Response:
    response = JSONResponse(
        {
            "ok": True,
            "csrf_token": result.csrf_token,
            "user": _serialize_account(runtime, account),
        }
    )
    _set_session_cookies(response, token=result.session_token, csrf_token=result.csrf_token, expires_at=result.expires_at)
    return response


def _get_runtime(request: Request) -> RuntimeState:
    return request.app.state.runtime


def _session_from_request(runtime: RuntimeState, request: Request) -> SessionRecord | None:
    return runtime.accounts.authenticate(request.cookies.get(SESSION_COOKIE))


def _require_session(runtime: RuntimeState, request: Request) -> SessionRecord:
    return _shared_require_session(runtime, request)


def _enforce_authenticated_post(runtime: RuntimeState, request: Request, session: SessionRecord) -> None:
    _shared_enforce_post(runtime, request, session)


async def _detach_connection(
    runtime: RuntimeState,
    connection: LiveConnection,
    *,
    reason: str = "disconnected",
    notify_message: str | None = None,
    only_if_active: bool = False,
) -> None:
    """Tear down one live connection with the same cleanup on every path."""

    account_id = connection.account_id
    if only_if_active:
        active = await runtime.connections.get(account_id)
        if active is not connection:
            return
    if connection.room_id is not None:
        await _broadcast_room_event(
            runtime,
            room_id=connection.room_id,
            event=presence_leave_event(
                account_id=account_id,
                username=connection.username,
                label=runtime.titles.display_label_for(account_id),
                room_id=connection.room_id,
                reason=reason,
            ),
            exclude_account_id=account_id,
        )
        runtime.activities.close(account_id)
        runtime.dialogs.end(account_id, reason)
        leave_result = await runtime.behaviors.dispatch(
            BehaviorEvent(
                type="leave",
                actor=PeepRef(kind="user", peep_id=None, account_id=account_id),
                target=None,
                room_id=connection.room_id,
                action=None,
                data={"destination_room_id": None},
            )
        )
        await _deliver_behavior_result(runtime, leave_result)
    if notify_message is not None:
        await runtime.connections.send_session_replaced(connection, notify_message)
    await runtime.connections.unregister(account_id, connection)
    with suppress(Exception):
        await connection.close()


async def _handle_replaced_connection(
    runtime: RuntimeState,
    replaced: LiveConnection,
    *,
    reason: str = "session_replaced",
    message: str = "Your session was replaced by a newer login.",
) -> None:
    await _detach_connection(
        runtime,
        replaced,
        reason=reason,
        notify_message=message,
    )


def create_runtime(config: AppConfig) -> RuntimeState:
    """Create the loaded runtime state."""

    profile_db_path = config.users_path / "profiles.sqlite3"
    ensure_profile_database(profile_db_path)
    ensure_world_database(config.worldstate_path)
    hub = DatabaseHub(profile_db_path, config.worldstate_path)
    loaded_mods = load_mods(config)
    return _build_runtime(config, hub=hub, loaded_mods=loaded_mods)




def create_app(config: AppConfig | None = None) -> FastAPI:
    """Create the FastAPI application."""

    loaded_config = config or load_config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        runtime = create_runtime(loaded_config)
        app.state.runtime = runtime
        app.state.log_ring = None
        mc_client: McClient | None = None
        if loaded_config.mc_endpoint:
            app.state.log_ring = install_log_ring()
            mc_client = McClient(runtime)
            mc_client.start()
        runtime.start_tickers()
        runtime.start_mod_runtimes()
        try:
            yield
        finally:
            runtime.stop_mod_runtimes()
            runtime.stop_tickers()
            if mc_client is not None:
                await mc_client.stop()
            if app.state.log_ring is not None:
                remove_log_ring(app.state.log_ring)
            runtime.hub.close()

    app = FastAPI(title="Tinyrooms Server", version="1.0.0", lifespan=lifespan)

    @app.middleware("http")
    async def request_logging(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        started_at = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        _log_event(
            "http.request",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=round((time.perf_counter() - started_at) * 1000, 2),
        )
        return response

    @app.exception_handler(ContentError)
    async def content_error_handler(request: Request, exc: ContentError) -> JSONResponse:  # noqa: ARG001
        return _json_error(500, "content_error", str(exc))

    @app.exception_handler(AuthenticationError)
    async def auth_error_handler(request: Request, exc: AuthenticationError) -> JSONResponse:  # noqa: ARG001
        return _json_error(401, "auth_error", str(exc))

    @app.exception_handler(AccountConflictError)
    async def account_conflict_handler(request: Request, exc: AccountConflictError) -> JSONResponse:  # noqa: ARG001
        return _json_error(409, getattr(exc, "code", "account_conflict"), str(exc))

    @app.exception_handler(RateLimitError)
    async def rate_limit_error_handler(request: Request, exc: RateLimitError) -> JSONResponse:  # noqa: ARG001
        return _json_error(429, "rate_limited", str(exc))

    @app.exception_handler(SecurityError)
    async def security_error_handler(request: Request, exc: SecurityError) -> JSONResponse:  # noqa: ARG001
        return _json_error(403, "security_error", str(exc))

    @app.get("/health")
    async def health() -> dict[str, object]:
        runtime = app.state.runtime
        return {"ok": True, "protocol_version": PROTOCOL_VERSION,
                "world_id": runtime.world.id, "instance_id": runtime.config.mc_instance_id}

    @app.get("/api/entry/ready")
    async def entry_ready(request: Request) -> Response:
        runtime = _get_runtime(request)
        origin = request.headers.get("origin")
        headers = {"Vary": "Origin", "Cache-Control": "no-store"}
        if origin:
            entry = urlsplit(runtime.config.entry_url or "")
            entry_origin = f"{entry.scheme}://{entry.netloc}" if entry.netloc else None
            if origin != entry_origin:
                validate_origin(origin, runtime.config)
            headers["Access-Control-Allow-Origin"] = origin
        return JSONResponse(
            {"ok": True, "world_id": runtime.world.id, "instance_id": runtime.config.mc_instance_id},
            headers=headers,
        )

    @app.get("/api/stickers")
    async def list_stickers(request: Request) -> dict[str, object]:
        runtime = _get_runtime(request)
        return {
            "ok": True,
            "stickers": [
                {"name": sticker_name, "image_url": f"/assets/stickers/{sticker_name}"}
                for sticker_name in runtime.accounts.list_stickers()
            ],
        }

    @app.get("/api/session")
    async def session_status(request: Request) -> dict[str, object]:
        runtime = _get_runtime(request)
        session = _session_from_request(runtime, request)
        if session is None:
            return {"ok": True, "logged_in": False}
        account = runtime.profiles.get_account_by_id(session.account_id)
        if account is None:
            return {"ok": True, "logged_in": False}
        return {
            "ok": True,
            "logged_in": True,
            "csrf_token": session.csrf_token,
            "user": _serialize_account(runtime, account),
        }

    @app.post("/api/auth/create")
    async def create_account(request: Request, payload: AuthRequest) -> Response:
        runtime = _get_runtime(request)
        validate_origin(request.headers.get("origin"), runtime.config)
        result = runtime.accounts.create_account(
            payload.username,
            payload.password,
            payload.passphrase or "",
            _client_source_key(request),
        )
        return _auth_response(runtime, result, result.account)

    @app.post("/api/auth/login")
    async def login(request: Request, payload: AuthRequest) -> Response:
        runtime = _get_runtime(request)
        validate_origin(request.headers.get("origin"), runtime.config)
        result = runtime.accounts.login(payload.username, payload.password, _client_source_key(request))
        account = runtime.profiles.get_account_by_id(result.account.id)
        replaced = await runtime.connections.get(account.id)
        if replaced is not None:
            await _handle_replaced_connection(runtime, replaced)
        return _auth_response(runtime, result, account)

    @app.post("/api/auth/logout")
    async def logout(request: Request) -> Response:
        runtime = _get_runtime(request)
        session = _require_session(runtime, request)
        _enforce_authenticated_post(runtime, request, session)
        runtime.activities.close(session.account_id)
        runtime.accounts.logout(request.cookies.get(SESSION_COOKIE))
        active = await runtime.connections.get(session.account_id)
        if active is not None:
            await _handle_replaced_connection(
                runtime,
                active,
                reason="signed_out",
                message="You signed out.",
            )
        response = JSONResponse({
            "ok": True,
            # Worlds reached through mission control entry send the browser back
            # to the MC login page after logout; standalone worlds stay local.
            "redirect_url": runtime.config.entry_url,
        })
        _clear_session_cookies(response)
        return response

    @app.post("/api/stickers/confirm")
    async def confirm_sticker(request: Request, payload: StickerConfirmRequest) -> dict[str, object]:
        runtime = _get_runtime(request)
        session = _require_session(runtime, request)
        _enforce_authenticated_post(runtime, request, session)
        account = runtime.profiles.get_account_by_id(session.account_id)
        if account is None:
            raise HTTPException(status_code=401, detail="Session expired.")
        try:
            if payload.image is not None:
                if payload.design is None:
                    raise ValueError("A custom sticker requires a design.")
                design_json = normalize_design(payload.design)
                png_bytes = decode_png_data_url(payload.image)
                filename = custom_sticker_name(account.id)
                if account.initial_sticker_complete:
                    account = runtime.shop.swap_sticker(
                        account,
                        filename,
                        set(runtime.accounts.list_stickers()),
                        sticker_design=design_json,
                    )
                    write_custom_sticker(runtime.config.custom_stickers_path, filename, png_bytes)
                else:
                    account = runtime.accounts.confirm_custom_sticker(
                        account.id,
                        png_bytes,
                        design_json,
                    )
            else:
                filename = (payload.sticker or "").strip()
                if not filename:
                    raise ValueError("Choose a sticker.")
                if account.initial_sticker_complete:
                    account = runtime.shop.swap_sticker(
                        account,
                        filename,
                        set(runtime.accounts.list_stickers()),
                    )
                else:
                    account = runtime.accounts.confirm_initial_sticker(account.id, filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        runtime.activities.close(session.account_id)
        return {"ok": True, "user": _serialize_account(runtime, account)}

    @app.get("/api/bootstrap")
    async def bootstrap(request: Request) -> dict[str, object]:
        runtime = _get_runtime(request)
        session = _require_session(runtime, request)
        account = runtime.profiles.get_account_by_id(session.account_id)
        payload = _serialize_account(runtime, account)
        payload["can_enter_world"] = bool(account.initial_sticker_complete)
        return {
            "ok": True,
            "user": payload,
            "rtc": {"ice_servers": runtime.config.ice_servers},
            "board_designs": board_designs_payload(runtime.mod_definitions),
        }

    @app.get("/api/activities/current")
    async def current_activity(request: Request) -> dict[str, object]:
        runtime = _get_runtime(request)
        session = _require_session(runtime, request)
        account = runtime.profiles.get_account_by_id(session.account_id)
        activity = runtime.activities.get(account.id)
        if not account.initial_sticker_complete:
            activity = runtime.activities.ensure_initial_sticker(account.id, runtime.world.entry_room_id, account.username_display)
        return {"ok": True, "activity": runtime.activities.serialize(activity)}

    @app.get("/api/activities/{activity_id}")
    async def get_activity(request: Request, activity_id: str) -> dict[str, object]:
        runtime = _get_runtime(request)
        session = _require_session(runtime, request)
        activity = runtime.activities.get(session.account_id)
        if activity is None or activity.id != activity_id:
            raise HTTPException(status_code=404, detail="Activity not found.")
        return {"ok": True, "activity": runtime.activities.serialize(activity)}

    @app.post("/api/activities/{activity_id}/bridge")
    async def activity_bridge(request: Request, activity_id: str, payload: ActivityBridgeRequest) -> dict[str, object]:
        runtime = _get_runtime(request)
        session = _require_session(runtime, request)
        _enforce_authenticated_post(runtime, request, session)
        activity = runtime.activities.get(session.account_id)
        if activity is None or activity.id != activity_id:
            raise HTTPException(status_code=404, detail="Activity not found.")
        if payload.type not in {
            "activity.ready",
            "activity.attention",
            "activity.cancel",
            "activity.complete",
            "activity.result",
            "activity.surface",
        }:
            raise HTTPException(status_code=400, detail="Unsupported activity bridge message type.")
        if payload.type == "activity.result":
            return await handle_activity_result(runtime, session, activity, dict(payload.payload))
        if payload.type == "activity.surface":
            if activity.kind != "whiteboard" or not activity.room_id:
                raise HTTPException(status_code=400, detail="That activity cannot save a surface.")
            connection = await runtime.connections.get(session.account_id)
            if connection is None or connection.room_id != activity.room_id:
                raise HTTPException(status_code=409, detail="Return to the whiteboard's room to save it.")
            try:
                surface = runtime.surfaces.save_activity_surface(
                    activity,
                    session.account_id,
                    payload.payload.get("content"),
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if surface is None:
                raise HTTPException(status_code=400, detail="That whiteboard is not available.")
            await _broadcast_room_event(
                runtime,
                room_id=activity.room_id,
                event={
                    "type": "room.prop.surface",
                    "room_id": activity.room_id,
                    "prop_id": surface.instance_id,
                    "surface": surface.serialize(),
                },
            )
            return {
                "ok": True,
                "activity": runtime.activities.serialize(activity),
                "surface": surface.serialize(),
            }
        if payload.type == "activity.attention":
            updated = runtime.activities.mark_attention(session.account_id)
            return {"ok": True, "activity": runtime.activities.serialize(updated)}
        if payload.type in {"activity.cancel", "activity.complete"}:
            closed = runtime.activities.close(session.account_id)
            return {
                "ok": True,
                "activity": None,
                "closed": runtime.activities.serialize(closed),
                "reason": "cancelled" if payload.type == "activity.cancel" else "completed",
            }
        return {"ok": True, "activity": runtime.activities.serialize(activity)}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        runtime = websocket.app.state.runtime
        try:
            validate_origin(websocket.headers.get("origin"), runtime.config)
        except ValueError:
            await websocket.close(code=4403)
            return
        token = websocket.cookies.get(SESSION_COOKIE)
        session = runtime.accounts.authenticate(token)
        if session is None:
            await websocket.close(code=4401)
            return
        account = runtime.profiles.get_account_by_id(session.account_id)
        if account is None or not account.initial_sticker_complete:
            await websocket.close(code=4403)
            return
        await websocket.accept()
        _log_event(
            "websocket.connected",
            account_id=account.id,
            generation=session.generation,
        )
        connection = LiveConnection(
            websocket=websocket,
            account_id=account.id,
            username=account.username_display,
            generation=session.generation,
        )
        await connection.start()
        replaced = await runtime.connections.register(connection)
        if replaced is not None:
            await _handle_replaced_connection(runtime, replaced)
        room_id = runtime.rooms.current_room_for_account(account.id)
        await runtime.connections.set_room(account.id, room_id)
        enter_result = await runtime.behaviors.dispatch(
            BehaviorEvent(
                type="enter",
                actor=PeepRef(kind="user", peep_id=None, account_id=account.id),
                target=None,
                room_id=room_id,
                action=None,
                data={"source_room_id": None},
            )
        )
        snapshot = await runtime.rooms.build_snapshot(account, room_id)
        await connection.send(room_snapshot_envelope(snapshot))
        await _deliver_behavior_result(runtime, enter_result)
        if runtime.config.mc_instance_id:
            runtime.profiles.remember_instance(account.id, runtime.config.mc_instance_id)
        arrival = runtime.profiles.take_world_arrival(account.id)
        await _broadcast_room_event(
            runtime,
            room_id=room_id,
            event=presence_enter_event(
                account_id=account.id,
                username=account.username_display,
                label=runtime.titles.display_label_for(account.id),
                room_id=room_id,
                source_room_id=str(arrival["room_id"]) if arrival and arrival.get("room_id") else None,
                source_room_label=str(arrival["room_label"]) if arrival and arrival.get("room_label") else None,
                occupant=await runtime.rooms.describe_occupant(account.id, room_id),
            ),
            exclude_account_id=account.id,
        )
        try:
            while True:
                raw_text = await websocket.receive_text()
                try:
                    envelope_type, client_payload = parse_client_message(raw_text)
                except ProtocolError as exc:
                    await connection.send(error_envelope("protocol_error", str(exc)))
                    continue
                current_session = runtime.accounts.authenticate(token)
                current_account = runtime.profiles.get_account_by_id(account.id)
                if current_session is None or current_account is None:
                    await connection.send(
                        error_envelope(
                            "session_missing",
                            "Your session is no longer active.",
                        )
                    )
                    await _detach_connection(
                        runtime,
                        connection,
                        reason="session_missing",
                        only_if_active=True,
                    )
                    return
                if current_session.generation != connection.generation:
                    await _detach_connection(
                        runtime,
                        connection,
                        reason="session_replaced",
                        notify_message="Your session was replaced.",
                        only_if_active=True,
                    )
                    return
                if envelope_type == "snapshot.request":
                    known_layout = getattr(client_payload, "layout_revision", None)
                    known_environment = getattr(client_payload, "environment_revision", None)
                    refreshed_snapshot = await runtime.rooms.build_snapshot(
                        current_account,
                        connection.room_id or room_id,
                        known_layout_revision=known_layout,
                        known_environment_revision=known_environment,
                    )
                    await connection.send(room_snapshot_envelope(refreshed_snapshot))
                    continue
                if envelope_type == "rtc.presence" and isinstance(client_payload, ClientRtcPresenceEnvelope):
                    await _set_audio_presence(
                        runtime,
                        connection,
                        enabled=client_payload.enabled,
                    )
                    continue
                if envelope_type == "rtc.signal" and isinstance(client_payload, ClientRtcSignalEnvelope):
                    await _relay_rtc_signal(
                        runtime,
                        connection,
                        target_id=client_payload.to,
                        signal=client_payload.signal,
                    )
                    continue
                request_id = client_payload.request_id
                try:
                    parsed_command = parse_command(client_payload.command)
                    _log_event(
                        "command.received",
                        request_id=request_id,
                        account_id=account.id,
                        command=parsed_command.name,
                    )
                    context = build_command_context(
                        runtime,
                        account=current_account,
                        connection=connection,
                        serialize_user=lambda account: _serialize_account(runtime, account),
                    )
                    outcome = await dispatch_command(context, parsed_command)
                except (CommandParseError, CommandError, ValueError, sqlite3.IntegrityError) as exc:
                    await connection.send(
                        result_envelope(
                            request_id,
                            ok=False,
                            code="command_rejected",
                            message=str(exc),
                            events=[visible_rejection_event("command_rejected", str(exc))],
                        )
                    )
                    continue
                await connection.send(
                    result_envelope(
                        request_id,
                        ok=True,
                        code=outcome.code,
                        message=outcome.message,
                        payload=outcome.payload,
                        events=outcome.private_events,
                        toast=outcome.toast,
                        log=outcome.log,
                    )
                )
                if outcome.snapshot is not None:
                    await connection.send(room_snapshot_envelope(outcome.snapshot))
                for pending in outcome.room_broadcasts:
                    exclude = connection.account_id if pending.event.get("type") == "presence.enter" else None
                    await _broadcast_room_event(
                        runtime,
                        room_id=pending.room_id,
                        event=pending.event,
                        exclude_account_id=exclude,
                    )
        except WebSocketDisconnect:
            await _detach_connection(
                runtime,
                connection,
                reason="disconnected",
                only_if_active=True,
            )
            _log_event(
                "websocket.disconnected",
                account_id=account.id,
                generation=connection.generation,
            )

    register_static_routes(app)
    app.include_router(guest_invite_routes.router)

    for feature, router in (
        ("world-editor", world_editor_routes.router),
        ("prop-editor", prop_editor_routes.router),
    ):
        if feature in loaded_config.features:
            app.include_router(router)
    app.include_router(room_layout_routes.router)
    app.include_router(surface_routes.router)
    app.include_router(chiptune_routes.router)
    app.include_router(cutscene_routes.router)
    if loaded_config.mc_endpoint:
        app.include_router(mc_router)
    return BasePathMiddleware(app, loaded_config.base_path)
