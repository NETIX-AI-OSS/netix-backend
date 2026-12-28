"""Tests for the shared drf-spectacular schema classes."""

from __future__ import annotations

import types
from typing import Any

import pytest
from drf_spectacular.openapi import AutoSchema
from rest_framework import serializers
from rest_framework.generics import GenericAPIView

from netix_backend.django.schema import AsyncActionAutoSchema, XlsxExportAutoSchema


class WidgetSerializer(serializers.Serializer):
    name = serializers.CharField()


class WidgetView(GenericAPIView):
    serializer_class = WidgetSerializer

    def alist(self) -> None:
        """List every widget."""

    def list(self) -> None:
        pass

    def aexport(self) -> None:
        pass

    def export(self) -> None:
        pass


# Deliberately docstring-free: spectacular falls back to the view docstring for descriptions.
class FakeView:
    pass


def make_view(**attrs: Any) -> WidgetView:
    view = WidgetView()
    # APIRequestFactory is not involved, so the attributes spectacular reads must be supplied.
    view.request = None  # type: ignore[assignment]
    view.format_kwarg = None
    for name, value in attrs.items():
        setattr(view, name, value)
    return view


def make_schema(
    view: Any,
    schema_class: type[AsyncActionAutoSchema] = AsyncActionAutoSchema,
    method: str = "GET",
    path: str = "/api/v1/widgets/",
) -> AsyncActionAutoSchema:
    schema = schema_class()
    schema.view = view
    schema.method = method
    schema.path = path
    schema.path_prefix = "/api/v1"
    schema.path_regex = path
    return schema


def make_closure_holder(*cells: types.CellType) -> type:
    """A stand-in for an extend_schema-generated class whose override closes over parameters."""

    class _Fn:
        __closure__ = cells

    class _SchemaOverride:
        get_override_parameters = _Fn()

    return _SchemaOverride


@pytest.mark.parametrize(
    ("view", "expected"),
    [
        (make_view(action="alist"), "alist"),
        (make_view(action_map={"get": "alist"}), "alist"),
        (make_view(action_map={"post": "acreate"}), None),
        (make_view(action_map={"get": 5}), None),
        (make_view(action_map="nonsense"), None),
        (FakeView(), None),
    ],
)
def test_get_action(view: Any, expected: str | None) -> None:
    assert make_schema(view)._get_action() == expected


@pytest.mark.parametrize(
    ("view", "expected"),
    [
        (make_view(action="apartial_update"), "partial_update"),
        (make_view(action="export"), "export"),
        (FakeView(), None),
    ],
)
def test_get_normalized_action(view: Any, expected: str | None) -> None:
    assert make_schema(view)._get_normalized_action() == expected


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("alist", True),
        ("list", True),
        ("retrieve", False),
    ],
)
def test_is_list_view(action: str, expected: bool) -> None:
    assert make_schema(make_view(action=action))._is_list_view() is expected


@pytest.mark.parametrize(
    ("view", "method", "expected_id", "preserved_action"),
    [
        (make_view(action="alist"), "GET", "widgets_list", "alist"),
        (make_view(action="retrieve"), "GET", "widgets_retrieve", "retrieve"),
        (FakeView(), "POST", "widgets_create", None),
    ],
)
def test_get_operation_id(view: Any, method: str, expected_id: str, preserved_action: str | None) -> None:
    assert make_schema(view, method=method).get_operation_id() == expected_id
    if preserved_action is not None:
        assert view.action == preserved_action


class TestGetOverrideParameters:
    def test_spectacular_parameters_win(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(AutoSchema, "get_override_parameters", lambda self: ["from-super"])
        assert make_schema(make_view(action="list")).get_override_parameters() == ["from-super"]

    @pytest.mark.parametrize(
        ("action", "target_method", "params", "expected"),
        [
            ("list", "alist", ["q"], ["q"]),
            ("alist", "list", ["q"], ["q"]),
            ("list", "alist", [], []),
        ],
    )
    def test_resolves_alternate_variant_parameters(
        self, monkeypatch: pytest.MonkeyPatch, action: str, target_method: str, params: list[str], expected: list[str]
    ) -> None:
        monkeypatch.setattr(
            getattr(WidgetView, target_method), "kwargs", {"schema": {"parameters": params}}, raising=False
        )
        assert make_schema(make_view(action=action)).get_override_parameters() == expected

    @pytest.mark.parametrize("view", [FakeView(), make_view(action="list"), make_view(action="ghost")])
    def test_missing_or_plain_methods_return_empty(self, view: Any) -> None:
        assert make_schema(view).get_override_parameters() == []


class _NoOverride:
    pass


class _NoClosure:
    def get_override_parameters(self) -> list[str]:
        return []


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        (None, None),
        ({"parameters": ["q"]}, ["q"]),
        ({"other": 1}, None),
        (make_closure_holder(types.CellType(["q"])), ["q"]),
        (make_closure_holder(types.CellType(3)), None),
        (make_closure_holder(types.CellType()), None),
        (_NoOverride, None),
        (_NoClosure, None),
    ],
)
def test_extract_extend_schema_parameters(override: Any, expected: Any) -> None:
    assert AsyncActionAutoSchema._extract_extend_schema_parameters(override) == expected


@pytest.mark.parametrize(
    ("view", "expected"),
    [
        (make_view(action="alist"), "List every widget."),
        (make_view(action="list"), "List every widget."),
        (FakeView(), ""),
        (make_view(action="export"), ""),
        (make_view(action="aexport"), ""),
        (make_view(action="ghost"), ""),
    ],
)
def test_get_description(view: Any, expected: str) -> None:
    assert make_schema(view).get_description() == expected


@pytest.mark.parametrize(("serializer", "expected"), [(WidgetSerializer(), False), (None, True)])
def test_xlsx_export_autoschema_is_list_view(serializer: Any, expected: bool) -> None:
    schema = make_schema(make_view(action="alist"), XlsxExportAutoSchema)
    assert schema._is_list_view(serializer) is expected


def test_no_view_mro_class_carries_a_docstring() -> None:
    # Order-proof form of the leak test: a docstring on ANY of these classes reaches consumers' schemas.
    from netix_backend.django import excel, excel_aio, excel_envoy, org_bootstrap, org_scope, views, views_aio

    for cls in (
        org_scope.SuperuserOrgScopeMixin,
        views.BaseViewSet,
        views.EnvoyPermissionMixin,
        views.EnvoyScopedQuerysetMixin,
        views.TenantWriteScopeMixin,
        views.AtomicWriteMixin,
        views.SoftDeleteMixin,
        views.ListErrorMappingMixin,
        views.CreateListModelMixin,
        views.UpdateListModelMixin,
        views.IncludeDeletedMixin,
        views_aio.AsyncSoftDeleteMixin,
        views_aio.AsyncBaseViewSet,
        excel.ExcelExportMixin,
        excel.ExcelExportViewSet,
        excel.DocumentedExcelViewSet,
        excel_envoy.ScopedExcelViewSet,
        excel.BaseExcelViewSet,
        excel_aio.AsyncExcelViewSet,
        org_bootstrap.OrgBootstrapBaseView,
        org_bootstrap.build_org_bootstrap_view(clone=lambda target_org, **_: {}, teardown=lambda target_org: {}),
    ):
        assert cls.__dict__.get("__doc__") is None, f"{cls.__name__} docstring leaks into OpenAPI descriptions"


def test_aggregation_query_parameters_are_fresh_and_in_publishing_order() -> None:
    from netix_backend.django.schema import aggregation_query_parameters

    parameters = aggregation_query_parameters()
    assert [(item["name"], item["required"], item["schema"]["type"]) for item in parameters] == [
        ("aggregation", True, "string"),
        ("groupBy", False, "string"),
        ("organization_id", False, "integer"),
        ("organization_id__in", False, "string"),
    ]
    assert {item["in"] for item in parameters} == {"query"}
    parameters[0]["schema"]["type"] = "changed"
    assert aggregation_query_parameters()[0]["schema"] == {"type": "string"}
