"""Shared DRF exception handler emitting the NETIX {"status_code", "messages"} envelope."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any, Final

from django.conf import settings
from django.db import DatabaseError, OperationalError
from django.http import Http404
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger(__name__)

HTTP404_MESSAGE: Final = "404: Resource not found"
DB_UNAVAILABLE_MESSAGE: Final = "Service temporarily unavailable"


def _iter_consistent_messages(value: Any, path: str = "") -> Iterator[str]:
    """Walk DRF error details without exposing Python list or dict representations."""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, int):
                # DRF keys the errors of a list serializer or ListField by row index.
                child_path = f"{path}[{key}]"
            elif key in {"detail", "message"}:
                # DRF's generic keys describe the error, rather than a form field.
                child_path = path
            else:
                child_path = f"{path}.{key}" if path else str(key)
            yield from _iter_consistent_messages(item, child_path)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            child_path = f"{path}[{index}]" if isinstance(item, (dict, list, tuple)) else path
            yield from _iter_consistent_messages(item, child_path)
    elif value is not None:
        message = str(value)
        if message:
            yield f"{path}: {message}" if path else message


def consistent_messages(exc: Exception) -> list[str]:
    """The flat list of messages for one exception; nested validation errors keep their field path."""
    if isinstance(exc, Http404):
        return [HTTP404_MESSAGE]
    detail: Any = getattr(exc, "detail", None)
    if detail is None:
        detail = getattr(exc, "message", None)
    if detail is None:
        detail = str(exc)
    return list(_iter_consistent_messages(detail))


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """DRF EXCEPTION_HANDLER: delegates to DRF first, then rewrites the body to the NETIX envelope."""
    response = exception_handler(exc, context)

    if response is None:
        db_unavailable = getattr(settings, "NETIX_ERRORS_DB_UNAVAILABLE_503", False)
        if db_unavailable and isinstance(exc, (DatabaseError, OperationalError)):
            logger.exception("Unhandled database error during request")
            return Response({"status_code": 503, "messages": [DB_UNAVAILABLE_MESSAGE]}, status=503)
        return None

    response.data = {"status_code": response.status_code, "messages": consistent_messages(exc)}
    return response
