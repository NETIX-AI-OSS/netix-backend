"""Transient database faults in worker loops, which have no request cycle to retire connections for them.

``CONN_MAX_AGE`` is applied by Django's ``request_started``/``request_finished`` signals. A management
command has neither, so it keeps whatever socket it opened first, including a dead one after the
database or its pooler restarts.
"""

from __future__ import annotations

from typing import Final

from django.db import InterfaceError, InternalError, OperationalError, connections

__all__ = ("READ_ONLY_SQLSTATE", "TRANSIENT_DB_ERRORS", "close_stale_connections", "is_transient_db_error")

# read_only_sql_transaction: a failover can leave the old primary's write port open.
READ_ONLY_SQLSTATE: Final = "25006"

# For the ``except`` clause only; pair it with is_transient_db_error, or a real InternalError is swallowed.
TRANSIENT_DB_ERRORS: Final = (OperationalError, InterfaceError, InternalError)


def is_transient_db_error(exc: BaseException, *, match_read_only_message: bool = False) -> bool:
    """OperationalError and InterfaceError are retryable; InternalError only for a read-only database.

    ``match_read_only_message`` also accepts an InternalError that says "read-only transaction" but carries
    no SQLSTATE on its cause.
    """
    if isinstance(exc, (OperationalError, InterfaceError)):
        return True
    if not isinstance(exc, InternalError):
        return False
    if getattr(exc.__cause__, "sqlstate", None) == READ_ONLY_SQLSTATE:
        return True
    return match_read_only_message and "read-only transaction" in str(exc).lower()


def close_stale_connections(force: bool = False) -> None:
    """Retire connections, leaving those inside an atomic block: closing one there breaks the transaction."""
    for connection in connections.all(initialized_only=True):
        if connection.in_atomic_block:
            continue
        if force:
            connection.close()
        else:
            connection.close_if_unusable_or_obsolete()
