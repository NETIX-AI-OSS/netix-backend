"""The cache wire format: what survives a round trip, what is refused, and that reading never reaches a callable."""

from __future__ import annotations

import pickle
import sys
from collections import OrderedDict, namedtuple
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum, IntEnum, StrEnum
from types import ModuleType
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import msgpack
import pytest
from django.utils.functional import lazystr
from django.utils.safestring import mark_safe

from netix_backend.django import cache_serializer
from netix_backend.django.cache_serializer import (
    CacheSerializer,
    UncacheableValueError,
    UndecodableValueError,
)

serializer = CacheSerializer({})


def round_trip(value: Any) -> Any:
    return serializer.loads(serializer.dumps(value))


@pytest.fixture
def client_models(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """A stand-in for a generated ``clients.*`` module: an attrs-shaped model, its enums and the UNSET marker."""
    module = ModuleType("clients.demo.models")

    class Field:
        def __init__(self, name: str) -> None:
            self.name = name

    class Item:
        __slots__ = ("id", "kind", "note")
        __attrs_attrs__ = (Field("id"), Field("kind"), Field("note"))

    class Kind(StrEnum):
        PUMP = "pump"

    class Level(IntEnum):
        ONE = 1

    class Unset:
        pass

    class Plain(dict):
        pass

    for cls in (Item, Kind, Level, Unset, Plain):
        cls.__module__, cls.__qualname__ = module.__name__, cls.__name__
        setattr(module, cls.__name__, cls)
    module.UNSET = Unset()  # type: ignore[attr-defined]
    module.helper = len  # type: ignore[attr-defined]
    for name in ("clients", "clients.demo"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    yield module


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        -7,
        2**80,
        1.5,
        "text \ud800",
        b"\x00raw",
        [1, [2, {"a": None}]],
        {1: "int key", (2, 3): "tuple key"},
        (1, ("nested",)),
        {1, 2},
        frozenset({(1, 2)}),
        date(2026, 12, 23),
        time(4, 5, 6),
        timedelta(days=-1, microseconds=3),
        datetime(2026, 12, 23, 4, 5, 6, 7),
        datetime(2026, 12, 23, tzinfo=UTC),
        datetime(2026, 12, 23, tzinfo=timezone(timedelta(hours=4))),
        Decimal("10.50"),
        UUID("12345678-1234-5678-1234-567812345678"),
    ],
)
def test_round_trip_keeps_value_and_type(value: Any) -> None:
    result = round_trip(value)
    assert result == value
    assert type(result) is type(value)


def test_large_entries_are_compressed() -> None:
    rows = [{"id": n, "display_name": "Pump"} for n in range(500)]
    assert len(serializer.dumps(rows)) < len(pickle.dumps(rows))
    assert round_trip(rows) == rows


def test_a_named_zone_and_its_fold_survive() -> None:
    value = datetime(2026, 10, 25, 1, 30, tzinfo=ZoneInfo("Europe/London"), fold=1)
    result = round_trip(value)
    assert (result.tzinfo.key, result.fold, result.utcoffset()) == ("Europe/London", 1, value.utcoffset())


class Color(Enum):
    RED = "red"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (OrderedDict(a=1), {"a": 1}),
        (type("ReturnList", (list,), {})([1]), [1]),
        (mark_safe("<b>"), "<b>"),
        (lazystr("later"), "later"),
        (bytearray(b"x"), b"x"),
        (type("Ratio", (float,), {})(0.5), 0.5),
        (type("Count", (int,), {})(3), 3),
        (type("Count", (int,), {})(2**80), 2**80),
        (type("Raw", (bytes,), {})(b"x"), b"x"),
        (namedtuple("Point", "x y")(1, 2), (1, 2)),
        (Color.RED, "red"),
        (Enum("Pair", {"X": (1, 2)}).X, (1, 2)),
        (Enum("Price", {"X": Decimal("1.50")}).X, Decimal("1.50")),
        (Enum("Big", {"X": 2**80}).X, 2**80),
        (Enum("Small", {"X": 3}).X, 3),
    ],
)
def test_subclasses_flatten_to_their_plain_type(value: Any, expected: Any) -> None:
    result = round_trip(value)
    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize("value", [object(), {"deep": [object()]}, len, (n for n in ()), Enum("O", {"X": object()}).X])
def test_other_types_are_refused_on_write(value: Any) -> None:
    with pytest.raises(UncacheableValueError):
        serializer.dumps(value)


def test_a_self_referencing_value_is_refused_on_write() -> None:
    loop: list[Any] = []
    loop.append(loop)
    with pytest.raises(UncacheableValueError):
        serializer.dumps(loop)


def test_generated_client_models_round_trip(client_models: Any) -> None:
    item = client_models.Item()
    item.id, item.kind, item.note = 4, client_models.Kind.PUMP, client_models.UNSET
    result = round_trip({"rows": [item], "level": client_models.Level.ONE, "extra": client_models.Plain(a=1)})
    row = result["rows"][0]
    assert type(row) is client_models.Item
    assert (row.id, row.kind, row.note) == (4, client_models.Kind.PUMP, client_models.UNSET)
    assert result["level"] is client_models.Level.ONE
    assert result["extra"] == {"a": 1}


def test_a_half_built_model_is_refused_on_write(client_models: Any) -> None:
    with pytest.raises(UncacheableValueError, match="unset field"):
        serializer.dumps(client_models.Item())


def tagged(code: int, payload: Any) -> bytes:
    return cache_serializer._PLAIN + msgpack.packb(msgpack.ExtType(code, msgpack.packb(payload)))


@pytest.mark.parametrize(
    "entry",
    [
        pickle.dumps({"a": 1}),
        b"",
        cache_serializer._PLAIN,
        cache_serializer._ZSTD + b"not a frame",
        tagged(99, None),
        tagged(20, ["os", "system", {}]),
        tagged(20, ["clients.demo.models", "helper", {}]),
        tagged(20, ["clients.demo.models", "Missing", {}]),
        tagged(20, ["clients.demo.models", "Kind", {}]),
        tagged(20, ["clients.demo.models", "Item", {"id": 1}]),
        tagged(21, ["clients.demo.models", "Item", 1]),
        tagged(21, ["clients.demo.models", "Kind", "gone"]),
        tagged(22, ["subprocess", "Popen"]),
    ],
)
def test_anything_else_is_refused_on_read(client_models: Any, entry: bytes) -> None:
    del client_models
    with pytest.raises(UndecodableValueError):
        serializer.loads(entry)
