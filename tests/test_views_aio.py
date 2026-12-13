"""The adrf base viewset: the async handlers keep the sync scoping, pinning and soft-delete semantics."""

import json
from typing import Any

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from netix_backend.django.views_aio import AsyncBaseViewSet
from tests import urls as test_urls
from tests.models import ScopedWidget

TENANT = 7
OTHER_TENANT = 9
ENVOY = {"HTTP_X_TEST_ENVOY": json.dumps({"organization": TENANT, "permissions": []})}
PLATFORM = {"HTTP_X_TEST_ENVOY": json.dumps({"organization": 0, "permissions": []})}


class FakeSerializer:
    """Serializer stand-in for the hooks that must not touch the database."""

    def __init__(self, *, native_async: bool = True, model: Any = None) -> None:
        self.calls: list[str] = []
        if model is not None:
            self.Meta = type("Meta", (), {"model": model})
        self.instance = None
        self.validated_data: dict[str, Any] = {}
        if native_async:
            self.asave = self._asave  # type: ignore[method-assign]

    async def _asave(self, **kwargs: Any) -> None:
        self.calls.append("asave")

    def save(self, **kwargs: Any) -> None:
        self.calls.append(f"save{sorted(kwargs)}")


@pytest.fixture
def client() -> APIClient:
    return APIClient()


@pytest.fixture
def widget(db: Any) -> ScopedWidget:
    return ScopedWidget.objects.create(label="live", organization_id=TENANT)


def test_async_crud_round_trip(client: APIClient, db: Any) -> None:
    created = client.post("/api/async-widgets/", {"label": "new"}, format="json", **ENVOY)
    assert created.status_code == 201
    widget_id = created.data["id"]

    listed = client.get("/api/async-widgets/", **ENVOY)
    assert [row["id"] for row in listed.data["results"]] == [widget_id]

    fetched = client.get(f"/api/async-widgets/{widget_id}/", **ENVOY)
    assert fetched.data["label"] == "new"

    updated = client.put(f"/api/async-widgets/{widget_id}/", {"label": "changed"}, format="json", **ENVOY)
    assert updated.data["label"] == "changed"

    patched = client.patch(f"/api/async-widgets/{widget_id}/", {"label": "patched"}, format="json", **ENVOY)
    assert patched.data["label"] == "patched"


def test_async_writes_pin_to_caller_and_allow_unpinned_native_save(client: APIClient, db: Any) -> None:
    pinned = client.post("/api/async-widgets/", {"label": "x", "organization_id": OTHER_TENANT}, format="json", **ENVOY)
    assert ScopedWidget.objects.get(pk=pinned.data["id"]).organization_id == TENANT

    unpinned = client.post(
        "/api/async-unpinned/", {"label": "x", "organization_id": OTHER_TENANT}, format="json", **PLATFORM
    )
    assert unpinned.status_code == 201
    assert ScopedWidget.objects.get(pk=unpinned.data["id"]).organization_id == OTHER_TENANT

    updated = client.patch(f"/api/async-unpinned/{unpinned.data['id']}/", {"label": "y"}, format="json", **PLATFORM)
    assert updated.data["label"] == "y"


def test_async_destroy_soft_deletes_and_404s_on_repeat(client: APIClient, widget: ScopedWidget) -> None:
    assert client.delete(f"/api/async-widgets/{widget.pk}/", **ENVOY).status_code == 204
    widget.refresh_from_db()
    assert widget.is_deleted is True
    assert client.delete(f"/api/async-widgets/{widget.pk}/", **ENVOY).status_code == 404

    with override_settings(NETIX_ERRORS_CONSISTENT_ENVELOPE=True):
        response = client.delete(f"/api/async-widgets/{widget.pk}/", **ENVOY)
    assert response.status_code == 404
    assert response.json() == {"status_code": 404, "messages": ["404: Resource not found"]}


def test_async_reads_are_organization_scoped(client: APIClient, widget: ScopedWidget) -> None:
    ScopedWidget.objects.create(label="theirs", organization_id=OTHER_TENANT)
    listed = client.get("/api/async-widgets/", **ENVOY)
    assert [row["label"] for row in listed.data["results"]] == ["live"]


@pytest.mark.django_db(transaction=True)
async def test_aget_queryset_filter_scopes_rows_to_tenant() -> None:
    await ScopedWidget.objects.acreate(label="mine", organization_id=TENANT)
    await ScopedWidget.objects.acreate(label="theirs", organization_id=OTHER_TENANT)
    view = test_urls.AsyncWidgetViewSet()
    view.request = type("Request", (), {"envoy": {"organization": TENANT}})()
    queryset = await view._aget_queryset_filter(ScopedWidget, delete_filter=False)
    assert [row.label async for row in queryset] == ["mine"]


async def test_perform_acreate_prefers_a_sync_override() -> None:
    class Overridden(AsyncBaseViewSet):
        def perform_create(self, serializer: Any) -> None:
            serializer.calls.append("sync-create")

        def perform_update(self, serializer: Any) -> None:
            serializer.calls.append("sync-update")

    view = Overridden()
    view.request = None
    create_serializer = FakeSerializer()
    update_serializer = FakeSerializer()
    await view.perform_acreate(create_serializer)
    await view.perform_aupdate(update_serializer)
    assert create_serializer.calls == ["sync-create"]
    assert update_serializer.calls == ["sync-update"]


async def test_perform_acreate_saves_natively_or_falls_back_to_sync() -> None:
    view = test_urls.AsyncUnpinnedViewSet()
    view.request = None
    native = FakeSerializer()
    await view.perform_acreate(native)
    await view.perform_aupdate(native)
    assert native.calls == ["asave", "asave"]

    sync_only = FakeSerializer(native_async=False)
    await view.perform_acreate(sync_only)
    assert sync_only.calls == ["save[]"]
