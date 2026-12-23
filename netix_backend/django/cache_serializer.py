"""The cache wire format: msgpack plus a closed set of tagged types, so reading an entry only ever builds data.

Pickle collapses repeated dict keys and msgpack does not, so larger entries are compressed: a serialized asset list
ends up about a tenth of its pickled size for well under a millisecond.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any, Final
from uuid import UUID
from zoneinfo import ZoneInfo

import msgpack
from compression import zstd
from django.utils.functional import Promise

__all__ = ("CACHE_FORMAT_VERSION", "CacheSerializer", "UncacheableValueError", "UndecodableValueError")

# Part of every cache key (CACHES[...]["VERSION"]), so pods on different wire formats never read each other's entries.
CACHE_FORMAT_VERSION: Final[int] = 2
# 0xc1 is the one byte msgpack never emits; no other format starts with it, and int() rejects it.
_PLAIN: Final[bytes] = b"\xc1\x02"
_ZSTD: Final[bytes] = b"\xc1\x03"
_COMPRESS_FROM: Final[int] = 1024
# Generated API client models are the only classes rebuilt from an entry, and only by assigning their fields.
_MODEL_PACKAGE: Final[str] = "clients."
_UNICODE_ERRORS: Final[str] = "surrogatepass"


class UncacheableValueError(TypeError):
    """The value holds a type the cache format does not carry."""


class UndecodableValueError(ValueError):
    """The entry was not written by this format, or names a model whose shape has changed since."""


def _pack(value: Any) -> bytes:
    packed: bytes = msgpack.packb(value, default=_default, strict_types=True, unicode_errors=_UNICODE_ERRORS)
    return packed


def _unpack(data: bytes) -> Any:
    return msgpack.unpackb(data, ext_hook=_ext_hook, strict_map_key=False, unicode_errors=_UNICODE_ERRORS)


def _pack_datetime(value: datetime) -> list[Any]:
    zone = value.tzinfo
    if isinstance(zone, ZoneInfo) and zone.key:
        return [value.replace(tzinfo=None).isoformat(), zone.key, value.fold]
    return [value.isoformat(), None, value.fold]


def _load_datetime(parts: list[Any]) -> datetime:
    text, zone, fold = parts
    value = datetime.fromisoformat(text).replace(fold=fold)
    return value.replace(tzinfo=ZoneInfo(zone)) if zone else value


def _model_class(module: str, name: str) -> Any:
    if not module.startswith(_MODEL_PACKAGE):
        raise UndecodableValueError(f"{module}.{name} is not a generated client class")
    found = getattr(importlib.import_module(module), name, None)
    if not isinstance(found, type) or found.__module__ != module:
        raise UndecodableValueError(f"{module}.{name} is not a class of that module")
    return found


def _field_names(cls: type) -> list[str]:
    fields = getattr(cls, "__attrs_attrs__", None)
    if fields is None:
        raise UndecodableValueError(f"{cls.__module__}.{cls.__qualname__} is not an attrs model")
    return [field.name for field in fields]


def _load_model(parts: list[Any]) -> Any:
    module, name, values = parts
    cls = _model_class(module, name)
    if list(values) != _field_names(cls):
        raise UndecodableValueError(f"{module}.{name} changed shape")
    instance = cls.__new__(cls)
    for field, value in values.items():
        object.__setattr__(instance, field, value)
    return instance


def _load_enum(parts: list[Any]) -> Enum:
    module, name, value = parts
    cls = _model_class(module, name)
    if not issubclass(cls, Enum):
        raise UndecodableValueError(f"{module}.{name} is not an enum")
    member: Enum = cls(value)
    return member


def _load_unset(parts: list[Any]) -> Any:
    module, name = parts
    _model_class(module, name)
    return importlib.import_module(module).UNSET


# Codes are part of the wire format: append, never renumber.
_MODEL, _ENUM, _UNSET = 20, 21, 22
_CODECS: Final[tuple[tuple[int, type, Callable[[Any], Any], Callable[[Any], Any]], ...]] = (
    # datetime before date: it is a subclass.
    (1, datetime, _pack_datetime, _load_datetime),
    (2, date, date.isoformat, date.fromisoformat),
    (3, time, time.isoformat, time.fromisoformat),
    (4, timedelta, lambda v: [v.days, v.seconds, v.microseconds], lambda parts: timedelta(*parts)),
    (5, Decimal, str, Decimal),
    (6, UUID, lambda v: v.bytes, lambda raw: UUID(bytes=raw)),
    (7, tuple, list, tuple),
    (8, set, list, set),
    (9, frozenset, list, frozenset),
)
_LOADERS: Final[dict[int, Callable[[Any], Any]]] = {
    **{code: load for code, _, _, load in _CODECS},
    # Integers past 64 bits, which msgpack has no type for.
    10: int,
    _MODEL: _load_model,
    _ENUM: _load_enum,
    _UNSET: _load_unset,
}


_NATIVE: Final[frozenset[type]] = frozenset({type(None), bool, float, str, bytes, list, dict})


def _default(value: Any) -> Any:
    """Everything msgpack does not carry natively, subclasses of its native types included (``strict_types``)."""
    cls = type(value)
    if cls is int:
        return msgpack.ExtType(10, _pack(str(value)))
    if cls.__module__.startswith(_MODEL_PACKAGE):
        return _default_model(cls, value)
    for code, base, dump, _ in _CODECS:
        if isinstance(value, base):
            return msgpack.ExtType(code, _pack(dump(value)))
    if isinstance(value, Enum):
        # msgpack does not ask again about what this returns, so a member's value is converted here.
        inner = value.value
        if type(inner) in _NATIVE:
            return inner
        return _plain(inner) if type(inner) is int else _default(inner)
    return _plain(value)


def _default_model(cls: type, value: Any) -> Any:
    if isinstance(value, Enum):
        return msgpack.ExtType(_ENUM, _pack([cls.__module__, cls.__qualname__, value.value]))
    if cls.__name__ == "Unset":
        return msgpack.ExtType(_UNSET, _pack([cls.__module__, cls.__qualname__]))
    if not hasattr(cls, "__attrs_attrs__"):
        return _plain(value)
    try:
        values = {name: getattr(value, name) for name in _field_names(cls)}
    except AttributeError as exc:
        raise UncacheableValueError(f"{cls.__module__}.{cls.__qualname__} has an unset field") from exc
    return msgpack.ExtType(_MODEL, _pack([cls.__module__, cls.__qualname__, values]))


def _plain(value: Any) -> Any:
    """Subclasses of the plain containers and scalars (ReturnDict, SafeString, lazy text) flatten to their base type."""
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, (str, Promise)):
        # SafeString.__str__ answers itself, so ask str for the exact type.
        return str.__str__(str(value))
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, list):
        return list(value)
    if isinstance(value, int):
        plain = int(value)
        # msgpack asks once per value, so an oversized subclass has to become the extension type here.
        return plain if -(2**63) <= plain < 2**64 else msgpack.ExtType(10, _pack(str(plain)))
    if isinstance(value, float):
        return float(value)
    raise UncacheableValueError(f"{type(value).__module__}.{type(value).__qualname__} cannot be cached")


def _ext_hook(code: int, data: bytes) -> Any:
    try:
        loader = _LOADERS[code]
    except KeyError as exc:
        raise UndecodableValueError(f"unknown type code {code}") from exc
    return loader(_unpack(data))


class CacheSerializer:
    """django_redis ``SERIALIZER``: writes the format above and refuses to read anything else."""

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        del options

    def dumps(self, value: Any) -> bytes:
        try:
            packed = _pack(value)
        except (ValueError, OverflowError, RecursionError) as exc:
            raise UncacheableValueError(f"{type(value).__qualname__} cannot be cached: {exc}") from exc
        if len(packed) < _COMPRESS_FROM:
            return _PLAIN + packed
        return _ZSTD + zstd.compress(packed, level=1)

    def loads(self, value: bytes) -> Any:
        marker, body = value[:2], value[2:]
        if marker not in (_PLAIN, _ZSTD):
            raise UndecodableValueError("not a netix_backend cache entry")
        try:
            return _unpack(zstd.decompress(body) if marker == _ZSTD else body)
        except UndecodableValueError:
            raise
        except Exception as exc:
            raise UndecodableValueError(f"corrupt cache entry: {type(exc).__name__}") from exc
