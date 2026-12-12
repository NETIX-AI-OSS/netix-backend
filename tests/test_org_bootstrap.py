"""The internal org-bootstrap endpoint factory: driver binding, the caller's own CloneError, and the 401/403 guard."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from rest_framework.test import APIRequestFactory

from netix_backend.django.org_bootstrap import (
    CloneError,
    OrgBootstrapBaseView,
    build_org_bootstrap_view,
)

PLATFORM = {"organization": 0, "is_superuser": True, "is_platform_internal": True, "permissions": []}
TENANT = {"organization": 7, "is_superuser": False, "permissions": ["anything"]}


class ServiceCloneError(RuntimeError):
    """A service's own CloneError; six repos define one and the factory has to catch that type."""


class Driver:
    """Records the calls the view makes, and raises on the organization the test asks it to refuse."""

    def __init__(self, refuse: int | None = None, error: type[Exception] = ServiceCloneError) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.refuse = refuse
        self.error = error

    def clone(self, target_org: int, source_org: int = 0, run_id: str | None = None) -> dict[str, int]:
        self.calls.append(("clone", target_org, source_org, run_id))
        if target_org == self.refuse:
            raise self.error("an inverted-ownership edge blocks the clone")
        return {"widgets": 2}

    def teardown(self, target_org: int) -> dict[str, int]:
        self.calls.append(("teardown", target_org))
        if target_org == self.refuse:
            raise self.error("rows outside the catalog still reference it")
        return {"widgets": 2}


def call(view_class: type[OrgBootstrapBaseView], method: str, body: dict[str, Any], envoy: Any = PLATFORM) -> Any:
    factory = APIRequestFactory()
    request = getattr(factory, method)("/api/internal/org-bootstrap/", body, format="json")
    request.envoy = envoy
    return view_class.as_view()(request)


@pytest.fixture
def driver() -> Driver:
    return Driver(refuse=409)


@pytest.fixture
def view(driver: Driver) -> type[OrgBootstrapBaseView]:
    return build_org_bootstrap_view(clone=driver.clone, teardown=driver.teardown, error=ServiceCloneError)


def test_factory_names_class_and_binds_drivers_as_staticmethods(
    view: type[OrgBootstrapBaseView], driver: Driver
) -> None:
    assert view.__name__ == "OrgBootstrapView"
    # A plain function attribute would arrive with the view as its target_org.
    assert view().clone_primitives == driver.clone
    assert view().teardown_primitives == driver.teardown

    named = build_org_bootstrap_view(clone=driver.clone, teardown=driver.teardown, name="AssetOrgBootstrapView")
    assert named.__name__ == "AssetOrgBootstrapView"
    assert issubclass(named, OrgBootstrapBaseView)


class TestPost:
    def test_clones_and_normalizes_blank_run_id_to_none(self, view: type[OrgBootstrapBaseView], driver: Driver) -> None:
        response = call(view, "post", {"organization_id": 7, "source_organization_id": 0, "run_id": "r1"})
        assert response.status_code == 200
        assert response.data == {"organization_id": 7, "stats": {"widgets": 2}}

        call(view, "post", {"organization_id": 7})
        assert driver.calls == [("clone", 7, 0, "r1"), ("clone", 7, 0, None)]

    def test_organization_zero_is_rejected_by_the_serializer(self, view: type[OrgBootstrapBaseView]) -> None:
        assert call(view, "post", {"organization_id": 0}).status_code == 400

    def test_service_and_default_clone_errors_become_409_and_log(
        self, view: type[OrgBootstrapBaseView], driver: Driver, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            response = call(view, "post", {"organization_id": 409})
        assert response.status_code == 409
        assert response.data == {"detail": "an inverted-ownership edge blocks the clone"}
        assert "org-bootstrap refused for org 409: " in caplog.text

        driver.error = CloneError
        default_view = build_org_bootstrap_view(clone=driver.clone, teardown=driver.teardown)
        assert call(default_view, "post", {"organization_id": 409}).status_code == 409

    def test_catalog_qualifies_refusal_log(self, driver: Driver, caplog: pytest.LogCaptureFixture) -> None:
        built = build_org_bootstrap_view(
            clone=driver.clone, teardown=driver.teardown, error=ServiceCloneError, catalog="alarm-template"
        )
        with caplog.at_level(logging.WARNING):
            call(built, "post", {"organization_id": 409})
        assert "org-bootstrap refused for org 409 (alarm-template)" in caplog.text


class TestDelete:
    def test_tears_down_ignoring_wire_run_id(self, view: type[OrgBootstrapBaseView], driver: Driver) -> None:
        response = call(view, "delete", {"organization_id": 7})
        assert response.status_code == 200
        assert response.data == {"organization_id": 7, "stats": {"widgets": 2}}
        assert call(view, "delete", {"organization_id": 7, "run_id": "r1"}).status_code == 200
        assert driver.calls == [("teardown", 7), ("teardown", 7)]

    def test_refused_teardown_is_409_and_logged_and_missing_org_is_400(
        self, view: type[OrgBootstrapBaseView], caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            assert call(view, "delete", {"organization_id": 409}).status_code == 409
        assert "org-bootstrap refused for org 409" in caplog.text
        assert call(view, "delete", {}).status_code == 400


@pytest.mark.parametrize(
    ("method", "envoy", "expected_status"),
    [
        # Since envoy-pyauth v2.0.0 absent identity is 401.
        ("post", None, 401),
        ("post", TENANT, 403),
        ("delete", TENANT, 403),
    ],
)
def test_internal_guard_enforces_401_and_403(
    view: type[OrgBootstrapBaseView], method: str, envoy: Any, expected_status: int
) -> None:
    assert call(view, method, {"organization_id": 7}, envoy=envoy).status_code == expected_status
