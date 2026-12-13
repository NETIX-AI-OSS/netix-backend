"""The lifespan handshake Django does not implement; the bug it fixes is one Sentry event per worker boot."""

import pytest

from netix_backend.asgi.lifespan import LifespanWrapper, reject_websocket, serve_lifespan, wrap


class Channel:
    """Minimal ASGI receive/send pair: receive drains a scripted queue, send records."""

    def __init__(self, incoming):
        self.incoming = list(incoming)
        self.sent = []

    async def receive(self):
        if not self.incoming:
            raise AssertionError("the shim asked for a message after shutdown was acknowledged")
        return self.incoming.pop(0)

    async def send(self, message):
        self.sent.append(message)


class RecordingApp:
    """Stands in for Django's ASGIHandler, which raises ValueError on any scope it is not given."""

    def __init__(self):
        self.calls = []

    async def __call__(self, scope, receive, send):
        self.calls.append((scope, receive, send))
        await send({"type": "http.response.start", "status": 200})


@pytest.mark.parametrize("form", [wrap, LifespanWrapper])
async def test_lifespan_handshake_acknowledges_startup_ignores_unknown_and_hides_from_django(form):
    """Django's ASGIHandler raises on lifespan; both wrapper forms complete the handshake without calling it."""
    app = RecordingApp()
    channel = Channel([{"type": "lifespan.startup"}, {"type": "lifespan.something.new"}, {"type": "lifespan.shutdown"}])
    await form(app)({"type": "lifespan"}, channel.receive, channel.send)
    assert channel.sent == [{"type": "lifespan.startup.complete"}, {"type": "lifespan.shutdown.complete"}]
    assert app.calls == []


@pytest.mark.parametrize(("form", "scope_type"), [(wrap, "http"), (wrap, "websocket"), (LifespanWrapper, "http")])
async def test_served_scopes_are_forwarded_untouched(form, scope_type):
    """wrap() stays websocket-transparent: tag-service routes its Channels websockets through it."""
    app = RecordingApp()
    channel = Channel([])
    scope = {"type": scope_type, "path": "/gateways/"}
    await form(app)(scope, channel.receive, channel.send)
    assert app.calls == [(scope, channel.receive, channel.send)]
    assert channel.sent == [{"type": "http.response.start", "status": 200}]


async def test_serve_lifespan_can_be_driven_directly():
    """tag-service fuses the handshake with its own healthz short-circuit, so the primitive stays public."""
    channel = Channel([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])
    await serve_lifespan(channel.receive, channel.send)
    assert channel.sent == [{"type": "lifespan.startup.complete"}, {"type": "lifespan.shutdown.complete"}]


@pytest.mark.parametrize("path", ["/socket.io/", "/ws"])
async def test_websocket_upgrades_are_refused_before_django(path):
    """The 2026-11-26 scanner probe: Django's ValueError on each path minted one GlitchTip issue per URL."""
    app = RecordingApp()
    channel = Channel([{"type": "websocket.connect"}])
    await LifespanWrapper(app)({"type": "websocket", "path": path}, channel.receive, channel.send)
    assert app.calls == []
    assert channel.sent == [{"type": "websocket.close", "code": 1008}]


async def test_reject_websocket_ignores_a_client_that_already_left():
    channel = Channel([{"type": "websocket.disconnect", "code": 1006}])
    await reject_websocket(channel.receive, channel.send)
    assert channel.sent == []
