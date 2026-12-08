"""Shared Mission Control HTTP auth and error helpers.

Both the operator routes and player-entry routes depend on these, so they live
in a leaf module instead of one route module importing the other.
"""

from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from server.mission_control.auth import MC_SESSION_COOKIE, McSession
from server.security import require_matching_csrf, validate_origin


def runtime_of(request: Request):
    """Return the Mission Control runtime attached to the app."""

    return request.app.state.mc


def json_error(status_code: int, code: str, message: str) -> JSONResponse:
    """Return the standard error envelope."""

    return JSONResponse(
        status_code=status_code,
        content={"ok": False, "code": code, "message": message},
    )


def require_token(request: Request) -> None:
    """Validate the shared Mission Control API token header."""

    from server.routes.common import require_mc_token

    runtime = runtime_of(request)
    try:
        require_mc_token(
            presented=request.headers.get("x-mc-token"),
            expected=runtime.config.token,
            path=request.url.path,
        )
    except Exception:
        runtime.audit.record(
            "unknown", "mc.token_rejected", result="denied", detail={"path": request.url.path}
        )
        raise


def require_operator(request: Request) -> McSession:
    """Return the signed-in operator session or reject the request."""

    runtime = runtime_of(request)
    session = runtime.sessions.get(request.cookies.get(MC_SESSION_COOKIE))
    if session is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return session


def enforce_post(request: Request, session: McSession) -> None:
    """Enforce same-origin and CSRF checks for a mutating request."""

    runtime = runtime_of(request)
    validate_origin(request.headers.get("origin"), runtime.config)
    require_matching_csrf(session.csrf_token, request.headers.get("x-csrf-token"))


def client_key(request: Request) -> str:
    """Return a stable per-client key for rate limiting."""

    client = request.client
    return "unknown" if client is None else client.host
