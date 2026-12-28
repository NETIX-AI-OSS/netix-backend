"""Pydantic read path derived from DRF serializer declarations; unreproducible fields fall back to the DRF path.

Needs the ``pydantic`` extra. The adapter is cached per serializer class: which fields a request shows may vary, but a
field's type and options must not.
"""

import datetime as _dt
from decimal import Context, Decimal
from typing import Annotated, Any, ClassVar, cast

from django.db import models
from pydantic import BeforeValidator, ConfigDict, PlainSerializer, TypeAdapter, create_model
from pydantic import Field as PydanticField
from rest_framework import ISO_8601
from rest_framework import fields as drf_fields
from rest_framework.fields import SkipField
from rest_framework.relations import PKOnlyObject, PrimaryKeyRelatedField
from rest_framework.serializers import LIST_SERIALIZER_KWARGS, ListSerializer, Serializer
from rest_framework.settings import api_settings


def _via_drf(field: drf_fields.Field) -> Any:
    """The field's own ``to_representation``, for types that pydantic parses or rejects differently."""
    return Annotated[Any, PlainSerializer(lambda value: field.to_representation(value))]


def _drf_decimal(field: drf_fields.DecimalField) -> Any:
    """``DecimalField.to_representation``, except that a value beyond ``max_digits`` is rendered, not an error."""
    places = field.decimal_places
    context = Context(prec=max(28, field.max_digits or 0))

    def serialize(value: Any) -> str:
        value = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        if places is not None:
            value = value.quantize(Decimal(1).scaleb(-places), context=context)
        return f"{value:f}"

    return Annotated[Any, PlainSerializer(serialize, return_type=str)]


def _drf_str(value: Any) -> str | None:
    """``CharField.to_representation``: ``str(value)``, whatever the attribute actually holds."""
    return None if value is None else str(value)


# CharField coerces with str() rather than requiring one (a country object, for one).
_STR = Annotated[Any, PlainSerializer(_drf_str, return_type=str)]

_SCALARS: dict[type[drf_fields.Field], Any] = {
    drf_fields.CharField: _STR,
    drf_fields.EmailField: _STR,
    drf_fields.URLField: _STR,
    drf_fields.SlugField: _STR,
    drf_fields.UUIDField: _STR,
    drf_fields.IPAddressField: _STR,
    drf_fields.FloatField: float,
    drf_fields.DateField: _dt.date,
}

# Exact classes whose own converter is used: int() truncates, bool() accepts anything, a string stays as it is.
_CONVERTED = (drf_fields.BooleanField, drf_fields.IntegerField, drf_fields.BigIntegerField, drf_fields.TimeField)


def _call_method(value: Any) -> Any:
    """A ``source`` naming a method, such as ``get_status_display``, is called the way DRF calls it."""
    return value() if drf_fields.is_simple_callable(value) else value


class Unmappable(Exception):
    """A DRF field with no proven-equivalent pydantic counterpart."""


# Field classes matched with their subclasses; one that overrides to_representation is left to DRF.
_FAMILIES = (
    drf_fields.DecimalField,
    drf_fields.DateTimeField,
    drf_fields.ListField,
    PrimaryKeyRelatedField,
)


def _has_custom_output(field: drf_fields.Field) -> bool:
    """Whether a field asks for output that the converters here do not produce."""
    if isinstance(field, drf_fields.DecimalField):
        coerce = getattr(field, "coerce_to_string", api_settings.COERCE_DECIMAL_TO_STRING)
        return bool(not coerce or field.localize or field.normalize_output or field.rounding)
    if isinstance(field, drf_fields.BigIntegerField):
        return bool(getattr(field, "coerce_to_string", api_settings.COERCE_BIGINT_TO_STRING))
    if isinstance(field, drf_fields.UUIDField):
        return bool(field.uuid_format != "hex_verbose")
    if isinstance(field, PrimaryKeyRelatedField):
        return field.pk_field is not None
    for field_class, setting in (
        (drf_fields.DateTimeField, "DATETIME_FORMAT"),
        (drf_fields.DateField, "DATE_FORMAT"),
        (drf_fields.TimeField, "TIME_FORMAT"),
    ):
        if isinstance(field, field_class):
            output = getattr(field, "format", getattr(api_settings, setting))
            return getattr(field, "timezone", None) is not None or str(output).lower() != ISO_8601
    return False


def _annotation_for(field: drf_fields.Field) -> Any:
    family = next((base for base in _FAMILIES if isinstance(field, base)), None)
    if family is not None and type(field).to_representation is not family.to_representation:
        raise Unmappable(type(field).__name__)
    if _has_custom_output(field):
        raise Unmappable(f"{type(field).__name__} with non-default output options")
    if isinstance(field, drf_fields.DecimalField):
        return _drf_decimal(field)
    if isinstance(field, drf_fields.DateTimeField):
        return _via_drf(field)
    if isinstance(field, drf_fields.ListField):
        # DRF passes a None item through, so an item is nullable too.
        return list[_annotation_for(field.child) | None]  # type: ignore[misc]
    # A key column is an int or a UUID; either comes out as DRF renders it.
    if isinstance(field, PrimaryKeyRelatedField):
        return Any
    return _scalar_for(field)


def _scalar_for(field: drf_fields.Field) -> Any:
    """Exact class match only, a subclass may override ``to_representation``."""
    field_type = type(field)
    if field_type is drf_fields.ChoiceField:
        return _choice_annotation(cast(drf_fields.ChoiceField, field))
    if field_type in _CONVERTED:
        return _via_drf(field)
    mapped = _SCALARS.get(field_type)
    if mapped is None:
        raise Unmappable(field_type.__name__)
    return mapped


def _choice_annotation(field: drf_fields.ChoiceField) -> Any:
    """Mapped only for int or str keys, which come out of the dump as they went in."""
    if {type(key) for key in field.choices} in ({int}, {str}):
        return _via_drf(field)
    raise Unmappable("choice values are not uniformly int or str")


def _source_for(name: str, field: drf_fields.Field) -> str:
    source = field.source or name
    if source == "*" or "." in source:
        raise Unmappable("non-attribute source")
    return f"{source}_id" if isinstance(field, PrimaryKeyRelatedField) else source


def describe(serializer_class: type[Serializer]) -> tuple[dict[str, str], dict[str, str]]:
    """Split read fields into ``(mappable name -> attribute, unmapped name -> reason)``."""
    mapped: dict[str, str] = {}
    unmapped: dict[str, str] = {}
    for name, field in serializer_class().fields.items():
        if field.write_only:
            continue
        if isinstance(field, (drf_fields.SerializerMethodField, drf_fields.HiddenField)):
            unmapped[name] = "method field"
            continue
        try:
            _annotation_for(field)
            mapped[name] = _source_for(name, field)
        except Unmappable as exc:
            unmapped[name] = str(exc)
    return mapped, unmapped


class OutputAdapter:
    """Dumps the pydantic-owned fields of a serializer."""

    def __init__(self, serializer_class: type[Serializer]) -> None:
        self.mapped, self.unmapped = describe(serializer_class)
        instance = serializer_class()
        self.field_order = [name for name, field in instance.fields.items() if not field.write_only]
        definitions: dict[str, Any] = {}
        for name, attr in self.mapped.items():
            field = instance.fields[name]
            annotation = _annotation_for(field)
            # Keyed by field name, not attribute: two fields may share one source. Never required: dump() leaves
            # out what the instance lacks, and DRF then applies the default, skips the field or raises.
            default = PydanticField(default=None, validation_alias=attr)
            # Nullable even when required: DRF renders a None attribute as null without consulting the field.
            definitions[name] = (Annotated[annotation | None, BeforeValidator(_call_method)], default)
        model = create_model(
            f"{serializer_class.__name__}Out",
            __config__=ConfigDict(from_attributes=True, arbitrary_types_allowed=True),
            **definitions,
        )
        self.adapter: TypeAdapter = TypeAdapter(list[model])  # type: ignore[valid-type]

    def dump(self, instances: list[Any]) -> list[dict[str, Any]]:
        """Validate then dump, without the attributes an instance lacks.

        The validate pass is what reads model *properties*, not just ``__dict__``.
        """
        validated = self.adapter.validate_python(instances, from_attributes=True)
        return cast(list[dict[str, Any]], self.adapter.dump_python(validated, mode="json", exclude_unset=True))


_ADAPTERS: dict[type[Serializer], OutputAdapter] = {}


def build_output_adapter(serializer_class: type[Serializer]) -> OutputAdapter:
    """Cached :class:`OutputAdapter` for ``serializer_class``."""
    if serializer_class not in _ADAPTERS:
        _ADAPTERS[serializer_class] = OutputAdapter(serializer_class)
    return _ADAPTERS[serializer_class]


class PydanticListSerializer(ListSerializer):  # pylint: disable=abstract-method
    """Dumps a whole page in one pydantic call instead of one DRF pass per row."""

    def to_representation(self, data: Any) -> Any:
        child_class = type(cast(Any, self.child))
        if not getattr(child_class, "pydantic_read", False):
            return super().to_representation(data)
        if child_class.to_representation is not PydanticReadMixin.to_representation:
            # Batching would skip the subclass's row post-processing; take the per-row path.
            return super().to_representation(data)
        return cast(Any, self.child).dump_many(
            list(data.all() if isinstance(data, models.manager.BaseManager) else data)
        )


# No docstring on purpose: first in the MRO, so drf-spectacular would publish it as the schema description.
class PydanticReadMixin:
    pydantic_read: ClassVar[bool] = True

    @classmethod
    def many_init(cls, *args: Any, **kwargs: Any) -> ListSerializer:
        """Default to our list serializer; a ``Meta.list_serializer_class`` still wins, as in DRF."""
        # The child does not take the list-only arguments, so they are held back from it as DRF does.
        list_only: dict[str, Any] = {
            key: kwargs.pop(key) for key in ("allow_empty", "max_length", "min_length") if key in kwargs
        }
        child = cls(*args, **kwargs)
        list_kwargs: dict[str, Any] = {"child": child, **list_only}
        list_kwargs.update({key: value for key, value in kwargs.items() if key in LIST_SERIALIZER_KWARGS})
        list_class = getattr(getattr(cls, "Meta", None), "list_serializer_class", PydanticListSerializer)
        return cast(ListSerializer, list_class(*args, **list_kwargs))

    def _drf_value(self, field_name: str, instance: Any) -> Any:
        field = cast(Any, self).fields[field_name]
        attribute = field.get_attribute(instance)
        check = attribute.pk if isinstance(attribute, PKOnlyObject) else attribute
        return None if check is None else field.to_representation(attribute)

    def dump_many(self, items: list[Any]) -> list[dict[str, Any]]:
        adapter = build_output_adapter(cast(Any, type(self)))
        # Field set is per request, so derive it from this instance, not the cached adapter.
        live_fields = {name: field for name, field in cast(Any, self).fields.items() if not field.write_only}
        order = [name for name in adapter.field_order if name in live_fields]
        order += [name for name in live_fields if name not in adapter.field_order]
        out: list[dict[str, Any]] = []
        for row, instance in zip(adapter.dump(items), items, strict=True):
            for name in live_fields:
                if name in row:
                    continue
                try:
                    row[name] = self._drf_value(name, instance)
                except SkipField:
                    continue
            out.append({name: row[name] for name in order if name in row})
        return out

    def to_representation(self, instance: Any) -> Any:
        if not cast(Any, type(self)).pydantic_read:
            return super().to_representation(instance)  # type: ignore[misc]
        return self.dump_many([instance])[0]


__all__ = ["OutputAdapter", "PydanticListSerializer", "PydanticReadMixin", "build_output_adapter", "describe"]
