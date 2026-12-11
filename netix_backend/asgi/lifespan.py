"""Answer the ASGI lifespan protocol and refuse websockets outside Django, so neither scope reaches ASGIHandler."""

from __future__ import annotations

from netix_backend.asgi.types import ASGIApp, Receive, Scope, Send


async def serve_lifespan(receive: Receive, send: Send) -> None:
    """Complete the startup/shutdown handshake and return once the server shuts down."""
    # Unknown message types are ignored rather than answered with lifespan.startup.failed, as every copy does today.
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        elif message["type"] == "lifespan.shutdown":
            await send({"type": "lifespan.shutdown.complete"})
            return


# RFC 6455 "policy violation": these services are HTTP-only, and scanners probe /ws, /socket.io/ and friends.
WEBSOCKET_REJECT_CODE = 1008


async def reject_websocket(receive: Receive, send: Send) -> None:
    """Refuse the upgrade during the handshake; the server answers the client with HTTP 403."""
    message = await receive()
    if message["type"] == "websocket.connect":
        await send({"type": "websocket.close", "code": WEBSOCKET_REJECT_CODE})


def wrap(app: ASGIApp) -> ASGIApp:
    """Return an ASGI app that handles lifespan, refuses websockets, and forwards http scopes untouched."""

    async def application(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await serve_lifespan(receive, send)
            return
        if scope["type"] == "websocket":
            await reject_websocket(receive, send)
            return
        await app(scope, receive, send)

    return application


# The call form eight repos already spell as LifespanWrapper(app); identical semantics to wrap().
class LifespanWrapper:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await serve_lifespan(receive, send)
            return
        if scope["type"] == "websocket":
            await reject_websocket(receive, send)
            return
        await self.app(scope, receive, send)


__all__ = ("WEBSOCKET_REJECT_CODE", "LifespanWrapper", "reject_websocket", "serve_lifespan", "wrap")
