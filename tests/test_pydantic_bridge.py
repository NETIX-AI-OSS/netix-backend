"""The pydantic read path must be indistinguishable from the DRF one it replaces."""

import datetime as dt
import uuid
import zoneinfo
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from django.db import models
from django.test import override_settings
from django.utils import timezone
from rest_framework import serializers
from rest_framework.fields import SkipField

from netix_backend.django.pydantic_bridge import (
    PydanticListSerializer,
    PydanticReadMixin,
    build_output_adapter,
    describe,
)
from tests.models import ScopedWidget

NOW = dt.datetime(2026, 8, 12, 10, 30, 15, 123456, tzinfo=dt.UTC)


class Country:
    def __str__(self) -> str:
        return "AE"


class RowSerializer(PydanticReadMixin, serializers.Serializer):
    secret = serializers.CharField(write_only=True)
    name = serializers.CharField()
    email = serializers.EmailField()
    url = serializers.URLField()
    slug = serializers.SlugField()
    uuid = serializers.UUIDField()
    ip = serializers.IPAddressField()
    country = serializers.CharField()
    flag = serializers.BooleanField()
    count = serializers.IntegerField()
    big = serializers.BigIntegerField()
    ratio = serializers.FloatField()
    price = serializers.DecimalField(max_digits=10, decimal_places=2)
    amount = serializers.DecimalField(max_digits=10, decimal_places=None)
    day = serializers.DateField()
    at = serializers.TimeField()
    seen = serializers.DateTimeField(allow_null=True)
    tags = serializers.ListField(child=serializers.CharField())
    anything = serializers.ListField()
    meta = serializers.JSONField()
    status = serializers.ChoiceField(choices=[(1, "one"), (2, "two")])
    kind = serializers.ChoiceField(choices=[("a", "A"), ("b", "B")])
    label = serializers.SerializerMethodField()

    def get_label(self, obj: Any) -> str:
        return f"row {obj.name}"


class DrfRowSerializer(RowSerializer):
    pydantic_read = False


class Kind:
    def __str__(self) -> str:
        return "a"


def _row(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "name": "n",
        "email": "a@example.com",
        "url": "https://example.com",
        "slug": "s",
        "uuid": "0f8fad5b-d9cb-469f-a165-70867728950e",
        "ip": "10.1.2.3",
        "country": Country(),
        "flag": True,
        "count": 3,
        "big": 2**40,
        "ratio": 1.5,
        "price": Decimal("12345.6"),
        "amount": Decimal("1.5"),
        "day": dt.date(2026, 1, 2),
        "at": dt.time(3, 4, 5),
        "seen": NOW,
        "tags": ["x"],
        "anything": [1, "two"],
        "meta": {"k": [1]},
        "status": 2,
        "kind": Kind(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def assert_identical(serializer_class: type, drf_class: type, rows: list[Any]) -> list[dict[str, Any]]:
    expected = drf_class(rows, many=True).data
    actual = serializer_class(rows, many=True).data
    assert actual == expected
    assert [list(row) for row in actual] == [list(row) for row in expected]
    return actual


def test_matches_drf_for_every_bridged_field_type() -> None:
    serializer = RowSerializer([_row()], many=True)
    assert isinstance(serializer, PydanticListSerializer)
    rows = assert_identical(RowSerializer, DrfRowSerializer, [_row(), _row(seen=None, price=Decimal("0"))])
    assert rows[0]["price"] == "12345.60"
    assert rows[0]["seen"] == "2026-08-12T10:30:15.123456Z"
    assert rows[0]["country"] == "AE"
    assert RowSerializer(_row()).data == DrfRowSerializer(_row()).data


class ListsSerializer(PydanticReadMixin, serializers.Serializer):
    seen = serializers.ListField(child=serializers.DateTimeField())
    prices = serializers.ListField(child=serializers.DecimalField(max_digits=8, decimal_places=2))
    names = serializers.ListField(child=serializers.CharField())


def test_a_none_list_item_is_null_as_in_drf() -> None:
    row = SimpleNamespace(seen=[NOW, None], prices=[Decimal("1"), None], names=["a", None])
    assert ListsSerializer(row).data == {
        "seen": ["2026-08-12T10:30:15.123456Z", None],
        "prices": ["1.00", None],
        "names": ["a", None],
    }


def test_a_none_in_a_required_field_is_null_as_in_drf() -> None:
    assert_identical(RowSerializer, DrfRowSerializer, [_row(count=None, flag=None, name=None, price=None)])


@pytest.mark.parametrize("zone", ["UTC", "Asia/Kolkata"])
def test_datetimes_follow_the_current_timezone(zone: str) -> None:
    with timezone.override(zoneinfo.ZoneInfo(zone)):
        assert_identical(RowSerializer, DrfRowSerializer, [_row()])


def test_naive_and_missing_datetimes() -> None:
    assert_identical(RowSerializer, DrfRowSerializer, [_row(seen=None)])
    with override_settings(USE_TZ=False):
        rows = RowSerializer([_row(seen=NOW.replace(tzinfo=None))], many=True).data
        assert rows[0]["seen"] == "2026-08-12T10:30:15.123456"


class SharedSourceSerializer(PydanticReadMixin, serializers.Serializer):
    emp_id = serializers.CharField()
    staff_id = serializers.CharField(source="emp_id")


def test_two_fields_sharing_one_source_both_survive() -> None:
    assert SharedSourceSerializer(SimpleNamespace(emp_id="E-1")).data == {"emp_id": "E-1", "staff_id": "E-1"}


class DecoratingSerializer(PydanticReadMixin, serializers.Serializer):
    name = serializers.CharField()

    def to_representation(self, instance: Any) -> Any:
        return {**super().to_representation(instance), "decorated": True}


def test_a_to_representation_override_is_not_bypassed_by_batching() -> None:
    assert DecoratingSerializer([SimpleNamespace(name="a")], many=True).data == [{"name": "a", "decorated": True}]


class _SkippingField(serializers.Field):
    def get_attribute(self, instance: Any) -> Any:
        raise SkipField


class OddSerializer(PydanticReadMixin, serializers.Serializer):
    mixed = serializers.ChoiceField(choices=[(1, "one"), ("two", "two")])
    dotted = serializers.CharField(source="nested.label")
    skipped = _SkippingField()
    nothing = serializers.CharField(source="missing", allow_null=True, default=None)
    took = serializers.DurationField()
    name = serializers.CharField()


def test_unmappable_fields_stay_on_drf() -> None:
    mapped, unmapped = describe(OddSerializer)
    assert mapped == {"nothing": "missing", "name": "name"}
    assert unmapped == {
        "mixed": "choice values are not uniformly int or str",
        "dotted": "non-attribute source",
        "skipped": "_SkippingField",
        "took": "DurationField",
    }
    row = SimpleNamespace(
        mixed=1, nested=SimpleNamespace(label="l"), missing=None, took=dt.timedelta(seconds=5), name="n"
    )
    assert OddSerializer(row).data == {
        "mixed": 1,
        "dotted": "l",
        "nothing": None,
        "took": "00:00:05",
        "name": "n",
    }


class FormattedSerializer(PydanticReadMixin, serializers.Serializer):
    day = serializers.DateField(format="%d/%m/%Y")
    at = serializers.TimeField(format=None)
    seen = serializers.DateTimeField(format="%Y")
    zoned = serializers.DateTimeField(default_timezone=zoneinfo.ZoneInfo("Asia/Kolkata"), source="seen")
    number = serializers.DecimalField(max_digits=8, decimal_places=2, coerce_to_string=False, source="price")
    local = serializers.DecimalField(max_digits=8, decimal_places=2, localize=True, source="price")
    trimmed = serializers.DecimalField(max_digits=8, decimal_places=2, normalize_output=True, source="price")


def test_non_default_output_options_stay_on_drf() -> None:
    mapped, unmapped = describe(FormattedSerializer)
    assert not mapped
    assert set(unmapped) == {"day", "at", "seen", "zoned", "number", "local", "trimmed"}


class OptionalSerializer(PydanticReadMixin, serializers.Serializer):
    name = serializers.CharField()
    history = serializers.CharField(required=False)

    def get_fields(self) -> dict[str, serializers.Field]:
        fields = super().get_fields()
        if not self.context.get("history"):
            fields.pop("history")
        if self.context.get("late"):
            fields["late"] = serializers.CharField()
        return fields


def test_the_field_set_is_per_request_although_the_adapter_is_cached() -> None:
    row = SimpleNamespace(name="n", history="h", late="x")
    assert OptionalSerializer(row, context={"history": True}).data == {"name": "n", "history": "h"}
    assert OptionalSerializer(row).data == {"name": "n"}
    assert OptionalSerializer(row, context={"late": True}).data == {"name": "n", "late": "x"}
    assert build_output_adapter(OptionalSerializer) is build_output_adapter(OptionalSerializer)


class Owner(serializers.PrimaryKeyRelatedField):
    pass


class WidgetSerializer(PydanticReadMixin, serializers.ModelSerializer):
    related = Owner(source="organization", read_only=True)

    class Meta:
        model = ScopedWidget
        fields = ["id", "label", "organization_id", "related"]


def test_related_fields_read_the_id_column() -> None:
    mapped, _ = describe(WidgetSerializer)
    assert mapped["related"] == "organization_id"


class _Manager(models.Manager):
    def __init__(self, rows: list[Any]) -> None:
        super().__init__()
        self.rows = rows

    def all(self) -> Any:
        return self.rows


def test_a_manager_is_read_through_all() -> None:
    assert SharedSourceSerializer(_Manager([SimpleNamespace(emp_id="1")]), many=True).data == [
        {"emp_id": "1", "staff_id": "1"}
    ]


def test_the_opt_out_uses_drf_for_lists_and_instances() -> None:
    off = type("Off", (SharedSourceSerializer,), {"pydantic_read": False})
    row = SimpleNamespace(emp_id="1")
    assert off([row], many=True).data == [off(row).data]


def test_many_accepts_the_list_only_arguments() -> None:
    serializer = SharedSourceSerializer(data=[], many=True, allow_empty=False, max_length=2, min_length=1)
    assert not serializer.is_valid()


class Shout(serializers.DateTimeField):
    def to_representation(self, value: Any) -> str:
        return "overridden"


class ParitySerializer(PydanticReadMixin, serializers.Serializer):
    display = serializers.CharField(source="get_kind_display")
    computed = serializers.IntegerField(source="total")
    related = serializers.PrimaryKeyRelatedField(read_only=True)


class Record:
    related_id = uuid.UUID("0f8fad5b-d9cb-469f-a165-70867728950e")
    related = SimpleNamespace(pk=related_id)

    def get_kind_display(self) -> str:
        return "Kind A"

    def total(self) -> int:
        return 3


def test_a_method_source_is_called_and_a_non_integer_key_survives() -> None:
    row = ParitySerializer([Record()], many=True).data[0]
    assert row == {"display": "Kind A", "computed": 3, "related": str(Record.related_id)}


class FallbackSerializer(PydanticReadMixin, serializers.Serializer):
    subclass = Shout()
    pk_field = serializers.PrimaryKeyRelatedField(read_only=True, pk_field=serializers.CharField())
    rounded = serializers.DecimalField(max_digits=8, decimal_places=2, rounding="ROUND_UP")
    hexed = serializers.UUIDField(format="hex")
    big = serializers.BigIntegerField(coerce_to_string=True)
    binary = serializers.JSONField(binary=True)
    computed = serializers.ReadOnlyField()
    mapping = serializers.DictField()


def test_fields_drf_would_render_differently_stay_on_drf() -> None:
    mapped, unmapped = describe(FallbackSerializer)
    assert not mapped
    assert len(unmapped) == 8


def _pair(field: Any) -> tuple[type, type]:
    """The same one-field serializer with the bridge on and off."""
    on = type("One", (PydanticReadMixin, serializers.Serializer), {"x": field})
    return on, type("Off", (on,), {"pydantic_read": False})


@pytest.mark.parametrize(
    ("field", "values"),
    [
        (serializers.IntegerField(), [3.7, Decimal("3.5"), "3", True]),
        (serializers.BooleanField(), [2, "", 1.5, "yes"]),
        (serializers.BooleanField(allow_null=True), ["", "null"]),
        (serializers.ChoiceField(choices=[1, 2]), ["1", "", "gone"]),
        (serializers.ChoiceField(choices=["a", "b"]), ["", "gone", 5]),
        (serializers.DateTimeField(), [NOW.replace(tzinfo=None), "2026-01-02 03:04"]),
        (serializers.TimeField(), ["03:04", dt.time(3, 4, tzinfo=dt.UTC)]),
        (serializers.DecimalField(max_digits=10, decimal_places=2), [Decimal("NaN"), 1.005, " 2.5 "]),
        (serializers.DecimalField(max_digits=40, decimal_places=10), [Decimal("123456789012345678901234567890.5")]),
        (serializers.DecimalField(max_digits=None, decimal_places=None), [Decimal("1E+3")]),
        (serializers.JSONField(), [{"a": Decimal("1.10"), "b": dt.timedelta(seconds=90)}]),
        (serializers.ListField(child=serializers.IntegerField()), [["1", 2.5]]),
    ],
)
def test_loosely_typed_values_come_out_as_drf_renders_them(field: Any, values: list[Any]) -> None:
    assert_identical(*_pair(field), [SimpleNamespace(x=value) for value in values])


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        (serializers.CharField(read_only=True), {}),
        (serializers.CharField(default="d"), {"x": "d"}),
        (serializers.CharField(allow_null=True), {"x": None}),
    ],
)
def test_a_missing_attribute_is_left_to_drf(field: Any, expected: dict[str, Any]) -> None:
    assert assert_identical(*_pair(field), [SimpleNamespace()]) == [expected]


def test_a_missing_required_attribute_raises_the_drf_error() -> None:
    with pytest.raises(AttributeError, match="attempting to get a value for field `x`"):
        _ = _pair(serializers.CharField())[0](SimpleNamespace()).data


def test_a_relation_without_an_id_column_is_not_reported_as_null() -> None:
    """The reverse side of a one-to-one has no ``<name>_id``."""
    row = SimpleNamespace(x=SimpleNamespace(pk=4))
    assert assert_identical(*_pair(serializers.PrimaryKeyRelatedField(read_only=True)), [row]) == [{"x": 4}]


def test_a_list_serializer_named_in_meta_wins_as_in_drf() -> None:
    class Bulk(serializers.ListSerializer):
        pass

    meta = type("Meta", (), {"list_serializer_class": Bulk})
    assert isinstance(type("Custom", (SharedSourceSerializer,), {"Meta": meta})([], many=True), Bulk)
