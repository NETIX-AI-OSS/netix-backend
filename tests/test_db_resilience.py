"""Classifying transient database faults, and retiring connections in worker loops."""

from unittest.mock import Mock

import pytest
from django.db import DataError, InterfaceError, InternalError, OperationalError

from netix_backend.django import db_resilience
from netix_backend.django.db_resilience import (
    TRANSIENT_DB_ERRORS,
    close_stale_connections,
    is_transient_db_error,
)


def _internal(message: str = "boom", sqlstate: str | None = None) -> InternalError:
    error = InternalError(message)
    if sqlstate:
        cause = Exception(message)
        cause.sqlstate = sqlstate  # type: ignore[attr-defined]
        error.__cause__ = cause
    return error


@pytest.mark.parametrize("error", [OperationalError("gone"), InterfaceError("closed"), _internal(sqlstate="25006")])
def test_transient_errors(error: Exception) -> None:
    assert is_transient_db_error(error)
    assert isinstance(error, TRANSIENT_DB_ERRORS)


@pytest.mark.parametrize("error", [_internal(), _internal(sqlstate="XX001"), DataError("bad"), ValueError("no")])
def test_other_errors_are_not_transient(error: Exception) -> None:
    assert not is_transient_db_error(error)


def test_read_only_message_match_is_opt_in() -> None:
    error = _internal("cannot execute UPDATE in a Read-Only Transaction")
    assert not is_transient_db_error(error)
    assert is_transient_db_error(error, match_read_only_message=True)
    assert not is_transient_db_error(_internal(), match_read_only_message=True)
    assert not is_transient_db_error(ValueError("read-only transaction"), match_read_only_message=True)


def test_close_stale_connections_skips_open_transactions(monkeypatch: pytest.MonkeyPatch) -> None:
    idle = Mock(in_atomic_block=False)
    busy = Mock(in_atomic_block=True)
    handler = Mock()
    handler.all.return_value = [idle, busy]
    monkeypatch.setattr(db_resilience, "connections", handler)

    close_stale_connections()
    idle.close_if_unusable_or_obsolete.assert_called_once_with()
    idle.close.assert_not_called()

    close_stale_connections(force=True)
    idle.close.assert_called_once_with()
    assert not busy.method_calls
    handler.all.assert_called_with(initialized_only=True)
