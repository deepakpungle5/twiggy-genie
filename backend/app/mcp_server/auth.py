import contextvars
import json
import logging
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.database import DatabaseConfigurationError, get_session_factory
from app.core.security import InvalidCredentialsError, verify_access_token
from app.models import User


logger = logging.getLogger(__name__)
authenticated_user_id: contextvars.ContextVar[UUID | None] = contextvars.ContextVar(
    "mcp_authenticated_user_id", default=None
)


async def _json_response(send: Send, status_code: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"www-authenticate", b"Bearer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class MCPBearerAuthMiddleware:
    """Authenticate each Streamable HTTP request using the existing user JWT."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") not in {
            "/",
            "",
            "/mcp",
            "/mcp/",
        }:
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        authorization = next(
            (
                value.decode("latin-1")
                for key, value in headers.items()
                if key.lower() == b"authorization"
            ),
            "",
        )
        scheme, separator, credentials = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not credentials or " " in credentials:
            await _json_response(send, 401, "Invalid or missing bearer token.")
            return

        try:
            user_id = verify_access_token(credentials)
        except InvalidCredentialsError:
            await _json_response(send, 401, "Invalid or missing bearer token.")
            return

        try:
            with get_session_factory()() as db:
                if db.get(User, user_id) is None:
                    await _json_response(send, 401, "Invalid or missing bearer token.")
                    return
        except (DatabaseConfigurationError, SQLAlchemyError) as exc:
            logger.error("MCP authentication database check failed: %s", type(exc).__name__)
            await _json_response(send, 503, "Authentication service is temporarily unavailable.")
            return

        context_token = authenticated_user_id.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            authenticated_user_id.reset(context_token)
