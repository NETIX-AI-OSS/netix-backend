"""django_redis clients that treat an entry the serializer refuses as a miss, instead of failing the request."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from django_redis.client import DefaultClient as _DefaultClient
from django_redis.client import SentinelClient as _SentinelClient

from netix_backend.django.cache_serializer import UncacheableValueError, UndecodableValueError

__all__ = ("DefaultClient", "SentinelClient")

logger = logging.getLogger(__name__)

_MISSING = object()


class _TolerantMixin:
    """Keys are never logged: some hold token hashes."""

    def get(self, key: Any, default: Any = None, *args: Any, **kwargs: Any) -> Any:
        try:
            return super().get(key, default, *args, **kwargs)  # type: ignore[misc]
        except UndecodableValueError as exc:
            logger.warning("Cache entry ignored: %s", exc)
            return default

    def get_many(self, keys: Iterable[Any], *args: Any, **kwargs: Any) -> dict[Any, Any]:
        keys = list(keys)
        try:
            found: dict[Any, Any] = super().get_many(keys, *args, **kwargs)  # type: ignore[misc]
            return found
        except UndecodableValueError:
            values = {key: self.get(key, _MISSING, *args, **kwargs) for key in keys}
            return {key: value for key, value in values.items() if value is not _MISSING}

    def set(self, key: Any, value: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return super().set(key, value, *args, **kwargs)  # type: ignore[misc]
        except UncacheableValueError as exc:
            # add() reads a falsy answer as "someone else holds the key", so a lock must fail loudly.
            if kwargs.get("nx"):
                raise
            logger.error("Value not cached: %s", exc)
            return False


class DefaultClient(_TolerantMixin, _DefaultClient):
    pass


class SentinelClient(_TolerantMixin, _SentinelClient):
    pass
