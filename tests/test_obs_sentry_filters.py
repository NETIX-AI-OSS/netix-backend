"""Tests for the Sentry before_send filters; every one of these guards an event the fleet must not lose."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from netix_backend.observability.sentry_filters import (
    DB_CONNECT_SIGNATURES,
    DB_READONLY_SIGNATURES,
    DB_STATEMENT_TIMEOUT_SIGNATURES,
    IGNORED_TELEMETRY_LOGGERS,
    chain,
    drop_asgi_executor_teardown,
    drop_cancelled_errors,
    drop_client_errors,
    drop_matching_signatures,
    event_text,
    event_text_candidates,
    exception_chain_text,
    fingerprint_asgi_executor_teardown,
    fingerprint_db_infra_errors,
    fingerprint_db_statement_timeouts,
    fingerprint_matching_signatures,
    group_log_events_by_template,
    hint_exception,
    is_asgi_closed_body_read,
)


class FakeApiException(Exception):
    """Stands in for DRF's APIException, which the library deliberately does not import."""

    def __init__(self, status_code):
        super().__init__(f"status {status_code}")
        self.status_code = status_code


def serialized(*types_and_values) -> dict:
    """An event carrying Sentry's serialized exception values, the shape a logging-integration event has."""
    return {"exception": {"values": [{"type": t, "value": v} for t, v in types_and_values]}}


class TestHintException:
    @pytest.mark.parametrize(
        "hint",
        [
            None,
            {},
            "nope",
            {"exc_info": (ValueError, "not an exception", None)},
            {"originalException": "boom"},
        ],
    )
    def test_returns_none_for_absent_or_non_exception_hints(self, hint):
        assert hint_exception(hint) is None

    @pytest.mark.parametrize("key", ["exc_info", "originalException"])
    def test_extracts_exception_from_hint(self, key):
        exc = ValueError("boom")
        hint = {"exc_info": (ValueError, exc, None)} if key == "exc_info" else {"originalException": exc}
        assert hint_exception(hint) is exc


class TestExceptionChainText:
    def test_none_and_single(self):
        assert exception_chain_text(None) == []
        assert exception_chain_text(ValueError("boom")) == ["ValueError: boom"]

    def test_cause_and_context_chains(self):
        try:
            try:
                raise KeyError("inner")
            except KeyError as inner:
                raise ValueError("outer") from inner
        except ValueError as exc:
            assert exception_chain_text(exc) == ["ValueError: outer", "KeyError: 'inner'"]

        try:
            try:
                raise KeyError("inner")
            except KeyError:
                raise ValueError("outer")
        except ValueError as exc:
            assert exception_chain_text(exc) == ["ValueError: outer", "KeyError: 'inner'"]

    def test_self_referential_chain_terminates(self):
        """data-service's cut-down copy loops forever here; the seen-set is why this one does not."""
        exc = ValueError("loop")
        exc.__context__ = exc
        assert exception_chain_text(exc) == ["ValueError: loop"]


class TestEventTextCandidates:
    @pytest.mark.parametrize(
        ("event", "expected"),
        [
            ("not an event", []),
            ({}, []),
            ({"exception": "broken"}, []),
            ({"exception": {"values": "broken"}}, []),
            ({"exception": {"values": ["broken"]}}, []),
            (serialized(("CancelledError", "cancelled")), ["CancelledError: cancelled"]),
            (serialized((None, "bare")), ["bare"]),
            (serialized(("ValueError", "")), []),
            (
                {"logentry": {"message": "job %s failed", "formatted": "job 42 failed"}},
                ["job %s failed", "job 42 failed"],
            ),
            ({"logentry": "broken"}, []),
            ({"message": "plain"}, ["plain"]),
            (
                {"message": {"message": "job %s failed", "formatted": "job 42 failed"}},
                ["job %s failed", "job 42 failed"],
            ),
            ({"message": ""}, []),
        ],
    )
    def test_extracts_candidates(self, event, expected):
        assert event_text_candidates(event) == expected

    def test_hint_chain_comes_first_and_event_text_joins(self):
        event = serialized(("ValueError", "serialized"))
        candidates = event_text_candidates(event, {"exc_info": (KeyError, KeyError("hinted"), None)})
        assert candidates == ["KeyError: 'hinted'", "ValueError: serialized"]
        assert event_text(serialized(("A", "a"), ("B", "b"))) == "A: a\nB: b"


class TestDropCancelledErrors:
    @pytest.mark.parametrize(
        ("event", "hint"),
        [
            ({}, {"exc_info": (asyncio.CancelledError, asyncio.CancelledError(), None)}),
            ({}, {"originalException": asyncio.CancelledError()}),
            # Non-terminal frame: redirect-service/visualization-backend only check values[-1].
            (serialized(("CancelledError", "cancelled"), ("RuntimeError", "teardown")), None),
            (serialized(("CancelledError", "cancelled")), None),
        ],
    )
    def test_drops_cancelled_shapes(self, event, hint):
        assert drop_cancelled_errors(event, hint) is None

    def test_keeps_real_errors_and_non_mapping_events(self):
        event = serialized(("ValueError", "boom"))
        assert drop_cancelled_errors(event, {"exc_info": (ValueError, ValueError("boom"), None)}) is event
        assert drop_cancelled_errors("not an event") == "not an event"


class TestDropClientErrors:
    @pytest.mark.parametrize(
        ("classes", "kwargs", "hint", "dropped"),
        [
            ((FakeApiException,), {}, {"exc_info": (FakeApiException, FakeApiException(404), None)}, True),
            ((FakeApiException,), {}, {"originalException": FakeApiException(503)}, False),
            ((FakeApiException,), {}, {"originalException": ValueError("boom")}, False),
            ((FakeApiException,), {}, None, False),
            # Non-integer status must not be int()-coerced and raise inside before_send.
            ((FakeApiException,), {}, {"originalException": FakeApiException("404")}, False),
            ((FakeApiException,), {"status_range": (400, 600)}, {"originalException": FakeApiException(503)}, True),
            ((), {}, {"originalException": FakeApiException(400)}, True),
        ],
    )
    def test_filters_by_class_and_status_range(self, classes, kwargs, hint, dropped):
        drop = drop_client_errors(*classes, **kwargs)
        event = {}
        assert (drop(event, hint) is None) is dropped


class TestSignatureFilters:
    def test_drop_matching_signatures(self):
        drop = drop_matching_signatures(("No master found for",))
        assert drop(serialized(("ConnectionError", "No master found for mymaster"))) is None
        other = serialized(("ValueError", "boom"))
        assert drop(other) is other

    def test_fingerprint_matching_signatures(self):
        pin = fingerprint_matching_signatures(("in a read-only transaction",), ["db-infra", "postgres-read-only"])
        matched = serialized(("OperationalError", "cannot execute in a read-only transaction"))
        assert pin(matched)["fingerprint"] == ["db-infra", "postgres-read-only"]
        assert "fingerprint" not in pin(serialized(("ValueError", "boom")))
        existing = {**matched, "fingerprint": ["mine"]}
        assert pin(existing)["fingerprint"] == ["mine"]
        assert pin("not an event") == "not an event"


class TestGroupLogEventsByTemplate:
    @pytest.mark.parametrize(
        ("event", "hint"),
        [
            ({}, None),
            ({}, {"exc_info": None}),
            ({}, {"log_record": SimpleNamespace(msg=object(), name="svc", exc_info=None)}),
            ("not an event", {"log_record": SimpleNamespace(msg="t", name="svc", exc_info=None)}),
        ],
    )
    def test_passthrough_when_record_or_event_is_unusable(self, event, hint):
        assert group_log_events_by_template(event, hint) == event

    def test_an_existing_fingerprint_wins(self):
        hint = {"log_record": SimpleNamespace(msg="t", name="svc", exc_info=None)}
        assert group_log_events_by_template({"fingerprint": ["mine"]}, hint)["fingerprint"] == ["mine"]

    @pytest.mark.parametrize(
        ("record", "expected"),
        [
            (
                logging.LogRecord("svc", logging.ERROR, __file__, 1, "job %s failed", (42,), None),
                ["svc", "job %s failed"],
            ),
            (
                SimpleNamespace(msg="t", name="svc", exc_info=(ValueError, ValueError("x"), None)),
                ["svc", "t", "ValueError"],
            ),
            (SimpleNamespace(msg="t", name="svc", exc_info=(None, None, None)), ["svc", "t"]),
        ],
    )
    def test_fingerprints_on_template_and_exception_type(self, record, expected):
        assert group_log_events_by_template({}, {"log_record": record})["fingerprint"] == expected


class TestChain:
    def test_empty_chain_is_a_passthrough(self):
        event = {}
        assert chain()(event) is event

    def test_filters_run_in_order_and_short_circuit_on_drop(self):
        before_send = chain(
            fingerprint_matching_signatures(("boom",), ["first"]),
            fingerprint_matching_signatures(("boom",), ["second"]),
        )
        assert before_send(serialized(("ValueError", "boom")))["fingerprint"] == ["first"]

        calls = []
        drop_chain = chain(drop_cancelled_errors, lambda ev, hint=None: calls.append(ev) or ev)
        assert drop_chain(serialized(("CancelledError", "cancelled"))) is None
        assert calls == []

    def test_a_raising_filter_is_skipped_rather_than_dropping_the_event(self, caplog):
        """A before_send that raises drops every event, which is the hazard this combinator exists to remove."""

        def _broken(event, hint=None):
            raise RuntimeError("filter bug")

        event = {}
        with caplog.at_level(logging.ERROR):
            assert chain(_broken)(event) is event
        assert "filter bug" in caplog.text


def test_ignored_telemetry_loggers_matches_the_fleet_tuple():
    assert IGNORED_TELEMETRY_LOGGERS == (
        "opentelemetry.context",
        "opentelemetry.exporter.otlp.proto.grpc.exporter",
        "opentelemetry.sdk.trace.export",
    )


CONNECTION_FAILURE = ["db-infra", "postgres-connection-failure"]


class TestDbInfraFingerprints:
    """One shared-Postgres bounce minted ~15 issues across the fleet; these pin the whole fan-out to one."""

    @pytest.mark.parametrize("signature", DB_CONNECT_SIGNATURES)
    def test_every_connect_signature_pins_one_fingerprint(self, signature):
        event = serialized(("OperationalError", f"psycopg.OperationalError: {signature} (host pgbouncer)"))
        assert fingerprint_db_infra_errors(event)["fingerprint"] == CONNECTION_FAILURE

    def test_rca_signatures_and_immutability(self):
        assert "terminating connection due to administrator command" in DB_CONNECT_SIGNATURES
        assert "failed to resolve host" in DB_CONNECT_SIGNATURES
        assert "invalid server parameter" in DB_CONNECT_SIGNATURES
        assert "canceling statement due to statement timeout" not in DB_CONNECT_SIGNATURES
        for signatures in (DB_CONNECT_SIGNATURES, DB_READONLY_SIGNATURES, DB_STATEMENT_TIMEOUT_SIGNATURES):
            assert isinstance(signatures, tuple)

    @pytest.mark.parametrize(
        "message",
        [
            'connection failed: failed to resolve host "pgbouncer.internal": Name or service not known',
            "connection failed: invalid server parameter",
        ],
    )
    def test_dns_and_server_parameter_connect_errors_pin_connection_failure(self, message):
        event = serialized(("OperationalError", message))
        assert fingerprint_db_infra_errors(event)["fingerprint"] == CONNECTION_FAILURE

    @pytest.mark.parametrize(
        "text",
        [
            "cannot execute UPDATE in a read-only transaction",
            # Read-only wins over connect match so failover does not read as a bounce.
            "in a read-only transaction; the connection is closed",
        ],
    )
    def test_read_only_gets_its_own_fingerprint(self, text):
        assert fingerprint_db_infra_errors(serialized(("InternalError", text)))["fingerprint"] == [
            "db-infra",
            "postgres-read-only-transaction",
        ]

    def test_matches_hint_respects_existing_and_ignores_app_and_timeout_errors(self):
        exc = OSError("connection failed: connection to server at 10.0.0.5, port 6432 failed")
        assert fingerprint_db_infra_errors({}, {"originalException": exc})["fingerprint"] == CONNECTION_FAILURE

        existing = {"fingerprint": ["mine"], **serialized(("OperationalError", "the connection is closed"))}
        assert fingerprint_db_infra_errors(existing)["fingerprint"] == ["mine"]

        assert "fingerprint" not in fingerprint_db_infra_errors(serialized(("ValueError", "asset 42 missing serial")))
        timeout_event = serialized(
            ("OperationalError", f"psycopg.errors.QueryCanceled: {DB_STATEMENT_TIMEOUT_SIGNATURES[0]}")
        )
        assert "fingerprint" not in fingerprint_db_infra_errors(timeout_event)
        assert fingerprint_db_statement_timeouts(timeout_event)["fingerprint"] == [
            "db-infra",
            "postgres-statement-timeout",
        ]
        assert "fingerprint" not in fingerprint_db_statement_timeouts(serialized(("ValueError", "boom")))


EXECUTOR_TEARDOWN = ["asgi-shutdown", "current-thread-executor-quit"]
EXECUTOR_MESSAGE = "CurrentThreadExecutor already quit or is broken"


def _executor_exc_info():
    try:
        raise RuntimeError(EXECUTOR_MESSAGE)
    except RuntimeError as exc:
        return (RuntimeError, exc, exc.__traceback__)


def _uvicorn_event_and_hint():
    exc_info = _executor_exc_info()
    record = logging.LogRecord(
        "uvicorn.error", logging.ERROR, __file__, 1, "Exception in ASGI application\n", (), exc_info
    )
    event = {
        "logger": "uvicorn.error",
        "logentry": {"message": "Exception in ASGI application\n", "params": []},
        **serialized(("RuntimeError", EXECUTOR_MESSAGE)),
    }
    return event, {"exc_info": exc_info, "log_record": record}


class TestAsgiExecutorTeardownFingerprint:
    """asgiref#526 arrives twice per disconnect and fragments per view/logger; both shapes must land in one issue."""

    def test_django_uvicorn_and_serialized_shapes_share_one_fingerprint(self):
        before_send = chain(drop_cancelled_errors, fingerprint_asgi_executor_teardown, group_log_events_by_template)
        exc_info = _executor_exc_info()
        django_event = before_send(
            {"transaction": "/api/v1/assets/", **serialized(("RuntimeError", EXECUTOR_MESSAGE))},
            {"exc_info": exc_info},
        )
        uvicorn_event, uvicorn_hint = _uvicorn_event_and_hint()
        uvicorn_result = before_send(uvicorn_event, uvicorn_hint)
        serialized_only = fingerprint_asgi_executor_teardown(serialized(("RuntimeError", EXECUTOR_MESSAGE)))
        assert (
            django_event["fingerprint"]
            == uvicorn_result["fingerprint"]
            == serialized_only["fingerprint"]
            == EXECUTOR_TEARDOWN
        )

    def test_unrelated_and_existing_fingerprints_are_preserved(self):
        assert "fingerprint" not in fingerprint_asgi_executor_teardown(
            serialized(("RuntimeError", "dictionary changed size during iteration"))
        )
        existing = {"fingerprint": ["mine"], **serialized(("RuntimeError", EXECUTOR_MESSAGE))}
        assert fingerprint_asgi_executor_teardown(existing)["fingerprint"] == ["mine"]


CLOSED_BODY_MESSAGE = "I/O operation on closed file."
DJANGO_BODY_FRAME = {
    "filename": "django/http/request.py",
    "abs_path": "/home/appuser/code/.venv/lib/python3.14/site-packages/django/http/request.py",
    "function": "body",
}


def closed_body_event(*frames) -> dict:
    """The UPDATE-SERVICE-1J shape: DRF request.data -> Django request.body -> ValueError on the closed spool."""
    value = {"type": "ValueError", "value": CLOSED_BODY_MESSAGE, "stacktrace": {"frames": list(frames)}}
    return {"exception": {"values": [value]}}


class TestDropAsgiExecutorTeardown:
    """The asgiref#526 hang-up race is upstream noise; fingerprinting it still opened a fresh issue per release."""

    def test_executor_teardown_events_are_dropped(self):
        exc_info = _executor_exc_info()
        django_event = {"transaction": "/api/v1/assets/", **serialized(("RuntimeError", EXECUTOR_MESSAGE))}
        assert drop_asgi_executor_teardown(django_event, {"exc_info": exc_info}) is None

        before_send = chain(drop_cancelled_errors, drop_asgi_executor_teardown, group_log_events_by_template)
        uvicorn_event, uvicorn_hint = _uvicorn_event_and_hint()
        assert before_send(uvicorn_event, uvicorn_hint) is None

    @pytest.mark.parametrize(
        "frames",
        [
            ({"filename": "rest_framework/request.py"}, DJANGO_BODY_FRAME),
            ({"abs_path": "C:\\venv\\Lib\\site-packages\\django\\http\\request.py"},),
            ("not-a-frame", DJANGO_BODY_FRAME),
        ],
    )
    def test_closed_request_body_from_django_is_dropped(self, frames):
        event = closed_body_event(*frames)
        assert is_asgi_closed_body_read(event)
        assert drop_asgi_executor_teardown(event) is None

    def test_closed_request_body_matches_on_the_hint_traceback(self):
        code = compile("raise ValueError('I/O operation on closed file.')", "/venv/django/http/request.py", "exec")
        try:
            exec(code)  # pylint: disable=exec-used
        except ValueError as exc:
            hint = {"exc_info": (ValueError, exc, exc.__traceback__)}
        assert drop_asgi_executor_teardown(serialized(("ValueError", CLOSED_BODY_MESSAGE)), hint) is None

    @pytest.mark.parametrize(
        "event",
        [
            closed_body_event({"filename": "service/exports.py", "abs_path": "/app/service/exports.py"}),
            serialized(("ValueError", CLOSED_BODY_MESSAGE)),
            serialized(("RuntimeError", "dictionary changed size during iteration")),
        ],
    )
    def test_non_django_closed_file_and_unrelated_errors_are_kept(self, event):
        assert drop_asgi_executor_teardown(event) is event
