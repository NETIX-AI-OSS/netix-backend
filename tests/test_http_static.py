"""static-service helpers: the 200-vs-201 dedup contract, required retention, 404 expiry and raising failures."""

from datetime import UTC, date, datetime

import httpx2
import pytest

from netix_backend.env import ConfigurationError
from netix_backend.http import static

RETENTION = datetime(2027, 1, 1, tzinfo=UTC)
UPLOADED = {"id": 7, "name": "report.html", "link": "https://static.internal/api/file/abc"}


@pytest.fixture(autouse=True)
def _static_env(monkeypatch):
    monkeypatch.setenv("STATIC_SVC_URL", "https://static.internal")
    monkeypatch.setenv("STATIC_SVC_AUTH", "static-token")
    monkeypatch.setenv("STATIC_SVC_TIMEOUT", "7")
    monkeypatch.setenv("STATIC_SVC_VERIFY_SSL", "1")
    monkeypatch.delenv("NETIX_HTTP_RETRIES", raising=False)
    monkeypatch.delenv("NETIX_HTTP_RETRY_BACKOFF", raising=False)


@pytest.fixture(autouse=True)
def _no_real_sleeping(monkeypatch):
    monkeypatch.setattr(static.time, "sleep", lambda _delay: None)


def _transport(*responses, record=None):
    queue = list(responses)

    def handler(request):
        if record is not None:
            record.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return httpx2.MockTransport(handler)


def _upload(*responses, record=None, **kwargs):
    return static.static_upload(
        name="report.html",
        content=b"<p>hi</p>",
        mime="text/html",
        retention_date=RETENTION,
        transport=_transport(*responses, record=record),
        **kwargs,
    )


def _call_op(op, *responses, record=None, **kwargs):
    if op == "upload":
        return _upload(*responses, record=record, **kwargs)
    return static.static_fetch("/api/file/abc", transport=_transport(*responses, record=record), **kwargs)


@pytest.mark.parametrize("status", [201, 200])
def test_upload_accepts_created_and_dedup_hit(status):
    """201 created and 200 checksum-dedup both succeed and mirror link onto file."""
    payload = _upload(httpx2.Response(status, json=UPLOADED))
    assert payload["link"] == UPLOADED["link"]
    assert payload["file"] == UPLOADED["link"]


def test_upload_posts_the_documented_payload_shape():
    seen: list[httpx2.Request] = []
    _upload(httpx2.Response(201, json=UPLOADED), record=seen, description="monthly")
    request = seen[0]
    assert request.url.path == static.UPLOAD_PATH
    assert request.headers["Authorization"] == "static-token"
    body = request.content.decode()
    assert 'name="name"' in body and "report.html" in body
    assert "text/html" in body
    assert "2027-01-01T00:00:00+00:00" in body
    assert "monthly" in body


@pytest.mark.parametrize(
    ("retention", "expected"),
    [(date(2027, 5, 4), "2027-05-04"), ("2027-05-04", "2027-05-04")],
)
def test_upload_serialises_every_retention_form(retention, expected):
    seen: list[httpx2.Request] = []
    static.static_upload(
        name="r.html",
        content=b"x",
        mime="text/html",
        retention_date=retention,
        transport=_transport(httpx2.Response(201, json=UPLOADED), record=seen),
    )
    assert expected in seen[0].content.decode()


def test_upload_rejects_a_response_without_a_link():
    with pytest.raises(static.StaticServiceError, match="no 'link'"):
        _upload(httpx2.Response(201, json={"id": 7}))


@pytest.mark.parametrize("op", ["upload", "fetch"])
def test_client_error_raises_without_retrying(op):
    seen: list[httpx2.Request] = []
    with pytest.raises(static.StaticServiceError, match="status=400"):
        _call_op(op, httpx2.Response(400, text="bad"), record=seen)
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("op", "ok_response", "expected"),
    [
        ("upload", httpx2.Response(201, json=UPLOADED), UPLOADED["link"]),
        ("fetch", httpx2.Response(200, text="body"), b"body"),
    ],
)
def test_retries_5xx_then_succeeds(op, ok_response, expected):
    seen: list[httpx2.Request] = []
    result = _call_op(op, httpx2.Response(503), ok_response, record=seen)
    assert (result["link"] if op == "upload" else result) == expected
    assert len(seen) == 2


@pytest.mark.parametrize("op", ["upload", "fetch"])
def test_exhausts_5xx_retries_and_handles_negative_budget(op):
    seen: list[httpx2.Request] = []
    with pytest.raises(static.StaticServiceError, match="attempt 2/2"):
        _call_op(op, httpx2.Response(500), httpx2.Response(502), record=seen, retries=1)
    assert len(seen) == 2

    with pytest.raises(static.StaticServiceError, match="made no attempts"):
        _call_op(op, httpx2.Response(200), retries=-1)


@pytest.mark.parametrize(
    ("op", "exc"),
    [
        ("upload", httpx2.ConnectError("no route to static-service")),
        ("fetch", httpx2.ReadTimeout("static-service is wedged")),
    ],
)
def test_transport_failure_retries_and_surfaces_as_static_error(op, exc):
    """A connect/read error must surface as StaticServiceError, or link_or_empty's callers stop failing softly."""
    seen: list[httpx2.Request] = []
    with pytest.raises(static.StaticServiceError, match="could not reach the service"):
        _call_op(op, exc, exc, record=seen, retries=1)
    assert len(seen) == 2


def test_link_or_empty_returns_the_link_and_swallows_failures(caplog):
    assert (
        static.link_or_empty(
            name="r.html",
            content=b"x",
            mime="text/html",
            retention_date=RETENTION,
            transport=_transport(httpx2.Response(200, json=UPLOADED)),
        )
        == UPLOADED["link"]
    )
    assert (
        static.link_or_empty(
            name="r.html",
            content=b"x",
            mime="text/html",
            retention_date=RETENTION,
            transport=_transport(httpx2.Response(400, text="nope")),
        )
        == ""
    )
    assert "static-service upload failed" in caplog.text


def test_fetch_returns_bytes_text_and_maps_404_to_expiry():
    assert static.static_fetch("/api/file/abc", transport=_transport(httpx2.Response(200, text="body"))) == b"body"
    assert static.static_fetch_text("/api/file/abc", transport=_transport(httpx2.Response(200, text="body"))) == "body"
    with pytest.raises(static.StaticFileExpired, match="past retention"):
        static.static_fetch("/api/file/gone", transport=_transport(httpx2.Response(404)))


def test_an_injected_client_is_reused_and_left_open():
    client = httpx2.Client(
        base_url="https://static.internal",
        transport=_transport(httpx2.Response(201, json=UPLOADED)),
    )
    payload = static.static_upload(
        name="r.html",
        content=b"x",
        mime="text/html",
        retention_date=RETENTION,
        client=client,
    )
    assert payload["link"] == UPLOADED["link"]
    assert client.is_closed is False
    client.close()


def test_build_static_client_env_timeout_registry_and_missing_url(monkeypatch):
    with static.build_static_client() as client:
        assert str(client.base_url) == "https://static.internal"
        assert client.headers["Authorization"] == "static-token"
        assert client.timeout == httpx2.Timeout(7.0)
    with static.build_static_client(timeout=1.5) as explicit:
        assert explicit.timeout == httpx2.Timeout(1.5)

    monkeypatch.setattr(static, "service_url", {"static-service": "http://static-service.backend:8002"}.get)
    with static.build_static_client() as discovered:
        assert str(discovered.base_url) == "http://static-service.backend:8002"

    monkeypatch.setattr(static, "service_url", lambda _name: None)
    monkeypatch.delenv("STATIC_SVC_URL")
    with pytest.raises(ConfigurationError, match="STATIC_SVC_URL"):
        static.build_static_client()


def test_the_default_client_does_not_retry_underneath_the_helper_loop(monkeypatch):
    """The helpers own the retry budget; a retrying transport under them would square the attempt count."""
    seen: list[httpx2.Request] = []

    def handle(self, request):
        seen.append(request)
        return httpx2.Response(503)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
    with pytest.raises(static.StaticServiceError):
        static.static_fetch("https://static.internal/api/file/abc", retries=2)
    assert len(seen) == 3
