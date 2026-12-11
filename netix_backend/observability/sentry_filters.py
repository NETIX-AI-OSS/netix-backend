"""Sentry ``before_send`` noise filters as pure functions over event dicts, so sentry_sdk is never imported here."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

logger = logging.getLogger(__name__)

# Mirrors sentry_sdk.types.Event/Hint without importing the SDK; before_send sees plain dicts either way.
Event = dict[str, Any]
Hint = Mapping[str, Any]
EventFilter = Callable[[Event, Hint | None], Event | None]

# Muted at source by sentry_sdk's ignore_logger, which matches exactly and never by prefix.
IGNORED_TELEMETRY_LOGGERS: tuple[str, ...] = (
    "opentelemetry.context",  # "Failed to detach context" -- OTel's own logger.exception, handled=true
    "opentelemetry.exporter.otlp.proto.grpc.exporter",  # Tempo OTLP export retries / DEADLINE_EXCEEDED
    "opentelemetry.sdk.trace.export",  # BatchSpanProcessor export failures
)

# One shared-Postgres bounce reaches every service at once. Matched by substring on the exception chain, these
# pin the whole fan-out to one issue per failure mode instead of one per service, per view and per message variant.

# PGBouncer/libpq connect failures: the pool is gone, the query never ran, and no service can do anything about it.
DB_CONNECT_SIGNATURES: tuple[str, ...] = (
    "connection timeout expired",
    "connection failed: connection to server at",
    "consuming input failed: server closed the connection unexpectedly",
    "server closed the connection unexpectedly",
    "the connection is closed",
    # PGBouncer control-plane messages (these strings exist only in PGBouncer):
    "server login has been failing",
    "server conn crashed?",
    "server shutting down",
    "database removed",
    "the database system is shutting down",
    "the database system is starting up",
    "no more connections allowed",
    "query_wait_timeout",
    # Postgres' own wording for pg_terminate_backend, a restart or a failover cutting the session.
    "terminating connection due to administrator command",
)

# A standby serving writes after failover: accepted then lost. Its own fingerprint, because the fix is different.
DB_READONLY_SIGNATURES: tuple[str, ...] = ("in a read-only transaction",)

# Deliberately NOT in DB_CONNECT_SIGNATURES: a statement timeout is as often one slow application query -- a missing
# index, an N+1, an unbounded report -- as it is infrastructure, and folding it into the connection-failure issue
# buries a real performance regression where nobody looks for it. Opt in per service with
# `fingerprint_db_statement_timeouts` when the timeout is short enough to be purely an infra circuit-breaker.
DB_STATEMENT_TIMEOUT_SIGNATURES: tuple[str, ...] = ("canceling statement due to statement timeout",)

# asgiref#526: a client that disconnects before a response exists makes Django's ASGI handler send
# request_finished, whose sync receivers hit an already-quit CurrentThreadExecutor. Harmless per request, but it
# arrives twice -- DjangoIntegration's capture and uvicorn's "Exception in ASGI application" log -- and fragments by
# view and logger. Matched on message text because the logger is not stable. drop_asgi_executor_teardown discards it;
# fingerprint_asgi_executor_teardown remains for a service that wants a genuinely broken executor kept visible.
ASGI_EXECUTOR_TEARDOWN_SIGNATURES: tuple[str, ...] = ("CurrentThreadExecutor already quit or is broken",)

# The same hang-up seen from the sync view thread: Django closed the spooled body while the view was still reading it.
ASGI_CLOSED_BODY_SIGNATURE = "I/O operation on closed file"
# Only this frame makes the closed-file ValueError a request-body race; anywhere else it is a real bug.
ASGI_CLOSED_BODY_MODULE = "django/http/request.py"


def hint_exception(hint: Hint | None) -> BaseException | None:
    """Best-effort exception object from a Sentry ``before_send`` hint."""
    if not isinstance(hint, Mapping) or not hint:
        return None
    exc_info = hint.get("exc_info")
    if isinstance(exc_info, tuple) and len(exc_info) >= 2:
        exc = exc_info[1]
        return exc if isinstance(exc, BaseException) else None
    original = hint.get("originalException")
    return original if isinstance(original, BaseException) else None


def exception_chain_text(exc: BaseException | None) -> list[str]:
    """``["Type: msg", ...]`` for *exc* and its ``__cause__``/``__context__`` chain, guarded against cycles."""
    out: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while isinstance(current, BaseException) and id(current) not in seen:
        seen.add(id(current))
        out.append(f"{type(current).__name__}: {current}")
        current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
    return out


def _exception_values(event: Event) -> list[Any]:
    """The serialized exception entries Sentry ships on an event, defensively unwrapped."""
    exception = event.get("exception") if isinstance(event, Mapping) else None
    values = exception.get("values") if isinstance(exception, Mapping) else None
    return values if isinstance(values, list) else []


def event_text_candidates(event: Event, hint: Hint | None = None) -> list[str]:
    """Every place Sentry may carry the message, as a list of strings."""
    candidates = exception_chain_text(hint_exception(hint))
    if not isinstance(event, Mapping):
        return candidates
    # Serialized exception values: logging-integration events carry no exc_info.
    for exc_data in _exception_values(event):
        if not isinstance(exc_data, Mapping):
            continue
        exc_type, exc_val = exc_data.get("type"), exc_data.get("value")
        if exc_val:
            candidates.append(f"{exc_type}: {exc_val}" if exc_type else str(exc_val))
    # Log entry: both the "%s"-style template and the formatted string.
    logentry = event.get("logentry") or {}
    if isinstance(logentry, Mapping):
        candidates += [str(logentry[key]) for key in ("message", "formatted") if logentry.get(key)]
    # Event message: a plain string or a {message, formatted} dict.
    event_msg = event.get("message")
    if isinstance(event_msg, Mapping):
        candidates += [str(event_msg.get("message") or ""), str(event_msg.get("formatted") or "")]
    elif event_msg:
        candidates.append(str(event_msg))
    return candidates


def event_text(event: Event, hint: Hint | None = None) -> str:
    """The candidates joined into one blob, which is what every signature rule matches against."""
    return "\n".join(event_text_candidates(event, hint))


def _serialized_frame_paths(event: Event) -> list[str]:
    """Every filename/abs_path in the serialized stack traces of *event*."""
    paths: list[str] = []
    for exc_data in _exception_values(event):
        stacktrace = exc_data.get("stacktrace") if isinstance(exc_data, Mapping) else None
        frames = stacktrace.get("frames") if isinstance(stacktrace, Mapping) else None
        for frame in frames if isinstance(frames, list) else []:
            if isinstance(frame, Mapping):
                paths += [str(frame[key]) for key in ("filename", "abs_path") if frame.get(key)]
    return paths


def _traceback_paths(exc: BaseException | None) -> list[str]:
    """Every frame filename in the traceback of *exc*."""
    paths: list[str] = []
    tb = exc.__traceback__ if isinstance(exc, BaseException) else None
    while tb is not None:
        paths.append(tb.tb_frame.f_code.co_filename)
        tb = tb.tb_next
    return paths


def is_asgi_closed_body_read(event: Event, hint: Hint | None = None) -> bool:
    """True for the closed-file ValueError raised while Django's request.body reads a body the disconnect closed."""
    if ASGI_CLOSED_BODY_SIGNATURE not in event_text(event, hint):
        return False
    paths = _serialized_frame_paths(event) + _traceback_paths(hint_exception(hint))
    return any(path.replace("\\", "/").endswith(ASGI_CLOSED_BODY_MODULE) for path in paths)


def drop_asgi_executor_teardown(event: Event, hint: Hint | None = None) -> Event | None:
    """Drop the asgiref#526 client-disconnect race in both its executor-quit and closed-body forms."""
    if any(signature in event_text(event, hint) for signature in ASGI_EXECUTOR_TEARDOWN_SIGNATURES):
        return None
    if is_asgi_closed_body_read(event, hint):
        return None
    return event


def drop_cancelled_errors(event: Event, hint: Hint | None = None) -> Event | None:
    """Drop ASGI request cancellations, which are expected when clients disconnect or probes time out."""
    if isinstance(hint_exception(hint), asyncio.CancelledError):
        return None
    # Scan every serialized value, not just the last: a cancellation is rarely the terminal frame.
    if any(isinstance(value, Mapping) and value.get("type") == "CancelledError" for value in _exception_values(event)):
        return None
    return event


def drop_client_errors(
    *exception_classes: type[BaseException],
    status_range: tuple[int, int] = (400, 500),
) -> EventFilter:
    """Build a filter dropping caller-fault API exceptions; classes are passed in so DRF stays out of this module."""
    classes: tuple[type[BaseException], ...] = exception_classes or (BaseException,)
    low, high = status_range

    def _drop_client_errors(event: Event, hint: Hint | None = None) -> Event | None:
        exc = hint_exception(hint)
        if not isinstance(exc, classes):
            return event
        status_code = getattr(exc, "status_code", None)
        # isinstance(int), not int(): a raising before_send would drop every event.
        if isinstance(status_code, int) and low <= status_code < high:
            return None
        return event

    return _drop_client_errors


def drop_matching_signatures(signatures: Sequence[str]) -> EventFilter:
    """Build a filter dropping events whose text carries any of *signatures*; keep the list service-local."""

    def _drop_matching_signatures(event: Event, hint: Hint | None = None) -> Event | None:
        if any(signature in event_text(event, hint) for signature in signatures):
            return None
        return event

    return _drop_matching_signatures


def fingerprint_matching_signatures(signatures: Sequence[str], fingerprint: Sequence[str]) -> EventFilter:
    """Build a filter pinning events matching *signatures* to one issue; an already-set fingerprint always wins."""

    def _fingerprint_matching_signatures(event: Event, hint: Hint | None = None) -> Event | None:
        if not isinstance(event, Mapping) or event.get("fingerprint"):
            return event
        if any(signature in event_text(event, hint) for signature in signatures):
            event["fingerprint"] = list(fingerprint)
        return event

    return _fingerprint_matching_signatures


def group_log_events_by_template(event: Event, hint: Hint | None = None) -> Event:
    """Fingerprint on ``[logger, template, exc type]`` so a per-entity id in the message cannot fan out issues."""
    record = hint.get("log_record") if isinstance(hint, Mapping) else None
    message_template = getattr(record, "msg", None)
    # Only LoggingIntegration records carry a template; nothing else can be regrouped this way.
    if not isinstance(message_template, str):
        return event
    # An explicitly set fingerprint (ours or the SDK's) always wins -- never override a deliberate choice.
    if not isinstance(event, Mapping) or event.get("fingerprint"):
        return event
    fingerprint = [getattr(record, "name", ""), message_template]
    exc_info = getattr(record, "exc_info", None)
    # Append the exception type so a shared catch-all message does not merge genuinely different faults.
    if exc_info and exc_info[0] is not None:
        fingerprint.append(exc_info[0].__name__)
    event["fingerprint"] = fingerprint
    return event


def chain(*filters: EventFilter) -> EventFilter:
    """Compose ``before_send`` filters; one that raises is skipped, because a raising hook drops every event."""

    def _chained(event: Event, hint: Hint | None = None) -> Event | None:
        current = event
        for event_filter in filters:
            try:
                result = event_filter(current, hint)
            except Exception:
                logger.exception("sentry before_send filter %r raised; keeping the event unchanged", event_filter)
                continue
            if result is None:
                return None
            current = result
        return current

    return _chained


# Ready-made, because every service needs the same one: read-only first, since it is the more specific signature
# and the first fingerprint set wins. One Postgres restart minted ~15 separate issues across the fleet without it.
fingerprint_db_infra_errors: EventFilter = chain(
    fingerprint_matching_signatures(DB_READONLY_SIGNATURES, ("db-infra", "postgres-read-only-transaction")),
    fingerprint_matching_signatures(DB_CONNECT_SIGNATURES, ("db-infra", "postgres-connection-failure")),
)

# Opt-in companion, kept out of the chain above. Its own fingerprint, not the connection-failure one: a service
# that decides its timeouts are infra still wants them separable from "the pool went away".
fingerprint_db_statement_timeouts: EventFilter = fingerprint_matching_signatures(
    DB_STATEMENT_TIMEOUT_SIGNATURES, ("db-infra", "postgres-statement-timeout")
)

# Same fingerprint as user-management's local copy, so its existing GlitchTip issue keeps absorbing the events.
# Chain it before group_log_events_by_template, or uvicorn's log form lands in the generic
# ["uvicorn.error", "Exception in ASGI application", "RuntimeError"] issue first.
fingerprint_asgi_executor_teardown: EventFilter = fingerprint_matching_signatures(
    ASGI_EXECUTOR_TEARDOWN_SIGNATURES, ("asgi-shutdown", "current-thread-executor-quit")
)


__all__ = (
    "ASGI_CLOSED_BODY_MODULE",
    "ASGI_CLOSED_BODY_SIGNATURE",
    "ASGI_EXECUTOR_TEARDOWN_SIGNATURES",
    "DB_CONNECT_SIGNATURES",
    "DB_READONLY_SIGNATURES",
    "DB_STATEMENT_TIMEOUT_SIGNATURES",
    "IGNORED_TELEMETRY_LOGGERS",
    "Event",
    "EventFilter",
    "Hint",
    "chain",
    "drop_asgi_executor_teardown",
    "drop_cancelled_errors",
    "drop_client_errors",
    "drop_matching_signatures",
    "event_text",
    "event_text_candidates",
    "exception_chain_text",
    "fingerprint_asgi_executor_teardown",
    "fingerprint_db_infra_errors",
    "fingerprint_db_statement_timeouts",
    "fingerprint_matching_signatures",
    "group_log_events_by_template",
    "hint_exception",
    "is_asgi_closed_body_read",
)
