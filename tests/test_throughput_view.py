"""The shared worker-throughput endpoint: scoping, validation, aggregation and its published wording."""

import time
from typing import Any

import pytest
from django.urls import path
from drf_spectacular.generators import SchemaGenerator
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory

from netix_backend.django.throughput import (
    ThroughputWording,
    build_worker_throughput_view,
    worker_throughput_serializer,
)


class Reader:
    def list_workers(self) -> dict[str, dict[str, Any]]:
        return {
            "b": {"organization_id": 9, "last_seen": 60},
            "a": {"organization_id": 7, "last_seen": 0},
        }

    def get_series(self, worker: str, start_minute: int, end_minute: int) -> dict[int, dict[str, int]]:
        return {end_minute: {"pod-1": 2, "pod-2": 1}, start_minute: {"pod-1": 4}}


View = build_worker_throughput_view(Reader(), permission_classes=(AllowAny,))


def _get(params: dict[str, Any] | None = None, envoy: Any = ...) -> Any:
    request = APIRequestFactory().get("/worker-throughput/", params or {})
    if envoy is not None:
        request.envoy = {"organization": 0, "permissions": []} if envoy is ... else envoy
    return View.as_view()(request)


def test_platform_callers_see_every_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "time", lambda: 6000 * 60)
    body = _get({"minutes": 3}).data
    assert [entry["worker"] for entry in body["workers"]] == ["a", "b"]
    first = body["workers"][0]
    assert first["total"] == 7
    assert first["per_minute_avg"] == 2.33
    assert first["instances"] == {"pod-1": 6, "pod-2": 1}
    assert [point["count"] for point in first["series"]] == [4, 0, 3]
    assert first["last_seen"] is None
    assert body["workers"][1]["last_seen"] == "1970-01-01T00:01:00Z"
    assert body["window_minutes"] == 3


def test_tenants_see_only_their_own_workers() -> None:
    body = _get({"minutes": 1}, envoy={"organization": "9"}).data
    assert [entry["worker"] for entry in body["workers"]] == ["b"]


def test_a_negative_organization_is_a_tenant_not_the_platform() -> None:
    assert _get({"minutes": 1}, envoy={"organization": -1}).data["workers"] == []


def test_the_worker_filter() -> None:
    assert [entry["worker"] for entry in _get({"worker": "a"}).data["workers"]] == ["a"]


@pytest.mark.parametrize("envoy", [None, {}, {"organization": ""}, {"organization": "bogus"}, {"organization": "x"}])
def test_an_unresolved_caller_sees_nothing(envoy: Any) -> None:
    assert _get(envoy=envoy).status_code == 403


@pytest.mark.parametrize(
    ("minutes", "message"),
    [("x", "'minutes' must be an integer."), ("0", "'minutes' must be between 1 and 1440.")],
)
def test_bad_windows(minutes: str, message: str) -> None:
    response = _get({"minutes": minutes})
    assert response.status_code == 400
    assert response.data == {"message": message}


def test_the_default_permissions_are_the_settings_ones() -> None:
    assert "permission_classes" not in vars(build_worker_throughput_view(Reader()))


def test_the_wording_is_published_and_the_components_keep_their_names() -> None:
    wording = ThroughputWording(
        summary="S",
        description="D",
        worker="W",
        organization_id="O",
        total="T",
        per_minute_avg="A",
        minute_count="C",
    )
    view = build_worker_throughput_view(Reader(), wording=wording)
    assert view.__doc__ is None
    schema = SchemaGenerator(patterns=[path("worker-throughput/", view.as_view())]).get_schema(public=True)
    operation = schema["paths"]["/worker-throughput/"]["get"]
    assert operation["operationId"] == "worker_throughput_list"
    assert (operation["summary"], operation["description"]) == ("S", "D")
    assert operation["tags"] == ["worker-throughput"]
    assert [parameter["name"] for parameter in operation["parameters"]] == ["minutes", "worker"]
    components = schema["components"]["schemas"]
    assert set(components) == {"WorkerThroughputEntry", "WorkerThroughputMinute", "WorkerThroughputResponse"}
    entry = components["WorkerThroughputEntry"]["properties"]
    assert [entry[name]["description"] for name in ("worker", "organization_id", "total")] == ["W", "O", "T"]
    assert components["WorkerThroughputMinute"]["properties"]["count"]["description"] == "C"
    assert worker_throughput_serializer(wording) is worker_throughput_serializer(wording)
