"""The shared contract suite, run against this library's own middleware in both knob positions."""

import pytest

from netix_backend.asgi.testing import RequestTimeoutContract, ServerCycle


@pytest.mark.parametrize(
    "method_name",
    [
        "test_event_loop_survives_a_timed_out_sync_view",
        "test_no_request_timeout_middleware_installed",
        "test_ceiling_clears_the_statement_timeout",
    ],
)
def test_opt_in_checks_skip_under_default_knobs(method_name: str) -> None:
    """With default knobs unset, the three opt-in contract checks skip cleanly."""
    with pytest.raises(pytest.skip.Exception):
        getattr(RequestTimeoutContract(), method_name)()


class TestContractOptIns(RequestTimeoutContract):
    """Every opt-in knob on, the way a repo with app/db_timeout.py and a slow-view urlconf configures it."""

    urlconf = "tests.asgi_slow_urls"
    forbid_middleware_entry = True
    db_statement_timeout_ms = 30000


async def test_server_cycle_waits_for_the_final_body_chunk():
    """A streamed response only completes on the chunk without more_body, exactly as uvicorn's cycle does."""
    cycle = ServerCycle()
    await cycle.send({"type": "http.response.start", "status": 200})
    await cycle.send({"type": "http.response.body", "body": b"chunk", "more_body": True})
    assert cycle.response_complete is False
    assert cycle.statuses == [200]
    assert await cycle.receive() == {"type": "http.request", "body": b"", "more_body": False}

    await cycle.send({"type": "http.response.body", "body": b"end"})
    assert await cycle.receive() == {"type": "http.disconnect"}
