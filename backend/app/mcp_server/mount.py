from starlette.types import ASGIApp, Receive, Scope, Send


class MCPPathMiddleware:
    """Route only the exact MCP path without taking over unrelated unknown paths."""

    def __init__(self, app: ASGIApp, mcp_app: ASGIApp):
        self.app = app
        self.mcp_app = mcp_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") in {"/mcp", "/mcp/"}:
            mcp_scope = dict(scope)
            mcp_scope["path"] = "/"
            mcp_scope["root_path"] = f"{scope.get('root_path', '').rstrip('/')}/mcp"
            await self.mcp_app(mcp_scope, receive, send)
            return
        await self.app(scope, receive, send)
