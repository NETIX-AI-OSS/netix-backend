"""The shared xlsx export viewset: real spreadsheet bytes, the binary schema, and the style presets."""

import io
import json
import subprocess
import sys
from typing import Any

import openpyxl
import pytest
from rest_framework.test import APIClient

from netix_backend.django import excel as excel_module
from netix_backend.django.excel import (
    EXCEL_STYLE_APTOS,
    WRAP_ALIGNMENT,
    BaseExcelViewSet,
    DocumentedExcelViewSet,
    ExcelExportMixin,
    ExcelExportViewSet,
    ScopedExcelViewSet,
    excel_style,
)
from netix_backend.django.excel_aio import AsyncExcelViewSet
from netix_backend.django.schema import XLSX_BINARY_RESPONSE, XlsxExportAutoSchema
from tests.models import ScopedWidget

TENANT = 7
ENVOY = {"HTTP_X_TEST_ENVOY": json.dumps({"organization": TENANT, "permissions": []})}


@pytest.fixture
def client() -> APIClient:
    return APIClient()


@pytest.fixture
def widget(db: Any) -> ScopedWidget:
    return ScopedWidget.objects.create(label="exported", organization_id=TENANT)


def _sheet_values(content: bytes) -> list[tuple[Any, ...]]:
    workbook = openpyxl.load_workbook(io.BytesIO(content))
    sheet = workbook.active
    assert sheet is not None
    return list(sheet.iter_rows(values_only=True))


def _declared_responses(handler: Any) -> dict[Any, Any]:
    """The ``responses=`` extend_schema passed, which it keeps in the generated schema class's closure."""
    schema_class = handler.kwargs["schema"]
    cells = [cell.cell_contents for cell in schema_class.get_response_serializers.__closure__]
    return next(cell for cell in cells if isinstance(cell, dict))


@pytest.mark.parametrize("endpoint", ["/api/excel/", "/api/async-excel/"])
def test_sync_and_async_exports_render_spreadsheets_for_list_and_retrieve(
    client: APIClient, widget: ScopedWidget, endpoint: str
) -> None:
    listed = client.get(endpoint, **ENVOY)
    assert listed.status_code == 200
    assert listed.content[:2] == b"PK"
    assert listed["content-disposition"] == "attachment; filename=export.xlsx"

    detail = client.get(f"{endpoint}{widget.pk}/", **ENVOY)
    assert detail.status_code == 200
    assert detail.content[:2] == b"PK"


def test_exports_are_organization_scoped(client: APIClient, widget: ScopedWidget) -> None:
    other = ScopedWidget.objects.create(label="theirs", organization_id=99)
    assert client.get(f"/api/excel/{other.pk}/", **ENVOY).status_code == 404


def test_the_unscoped_core_exports_rows_across_organizations(client: APIClient, widget: ScopedWidget) -> None:
    ScopedWidget.objects.create(label="theirs", organization_id=99)
    response = client.get("/api/excel-unscoped/", **ENVOY)
    assert response.status_code == 200
    flat_cells = {cell for row in _sheet_values(response.content) for cell in row}
    assert {"exported", "theirs"}.issubset(flat_cells)


@pytest.mark.parametrize(
    ("viewset", "handlers"),
    [
        (BaseExcelViewSet, (BaseExcelViewSet.list, BaseExcelViewSet.retrieve)),
        (AsyncExcelViewSet, (AsyncExcelViewSet.list, AsyncExcelViewSet.alist, AsyncExcelViewSet.aretrieve)),
    ],
)
def test_binary_response_schema_is_declared_on_documented_viewsets(viewset: Any, handlers: tuple[Any, ...]) -> None:
    assert isinstance(viewset.schema, XlsxExportAutoSchema)
    for handler in handlers:
        assert _declared_responses(handler)[200] is XLSX_BINARY_RESPONSE


def test_wrap_adds_the_alignment_block_without_touching_the_preset() -> None:
    wrapped = excel_style(EXCEL_STYLE_APTOS, wrap=True)
    plain = excel_style(EXCEL_STYLE_APTOS)
    assert wrapped["body"]["style"]["alignment"] == WRAP_ALIGNMENT
    assert "alignment" not in plain["body"]["style"]
    assert "alignment" not in EXCEL_STYLE_APTOS["body"]["style"]


class TestCoreLayering:
    def test_layering_and_schema_boundaries(self) -> None:
        from netix_backend.django.views import EnvoyScopedQuerysetMixin

        assert BaseExcelViewSet is ScopedExcelViewSet
        assert issubclass(ScopedExcelViewSet, DocumentedExcelViewSet)
        assert issubclass(ScopedExcelViewSet, EnvoyScopedQuerysetMixin)
        # user-management scopes via request.apikey/user; core must not pull Envoy or add an OpenAPI schema.
        assert not issubclass(ExcelExportViewSet, EnvoyScopedQuerysetMixin)
        assert "schema" not in ExcelExportViewSet.__dict__ and "schema" not in ExcelExportMixin.__dict__
        assert not hasattr(ExcelExportViewSet.list, "kwargs")

    def test_an_unknown_attribute_still_raises(self) -> None:
        with pytest.raises(AttributeError, match="has no attribute 'Nope'"):
            excel_module.Nope  # noqa: B018

    def test_importing_the_core_does_not_pull_the_envoy_chain(self) -> None:
        source = (
            "import sys; import netix_backend.django.excel as excel; "
            "assert 'envoy_pyauth' not in sys.modules, sorted(sys.modules); "
            "print(excel.ExcelExportViewSet.filename)"
        )
        result = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True, check=True)
        assert result.stdout.strip() == "export.xlsx"


def test_async_sync_list_delegates_to_alist() -> None:
    # user-management keeps a sync `list` so a plain router entry still resolves.
    view = AsyncExcelViewSet()
    recorded: list[str] = []

    async def alist(request: Any, *args: Any, **kwargs: Any) -> str:
        recorded.append("alist")
        return "spreadsheet"

    view.alist = alist  # type: ignore[method-assign, assignment]
    assert view.list(None) == "spreadsheet"  # type: ignore[arg-type]
    assert recorded == ["alist"]
