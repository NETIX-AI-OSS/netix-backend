"""The two test-only identity middlewares seven repos hand-roll, driven from settings instead of a local module."""

from __future__ import annotations

from typing import Any

import pytest
from django.test import RequestFactory, override_settings
from rest_framework.test import APIClient

from netix_backend.django import testing
from netix_backend.django.testing_middleware import (
    EnvoyTestAuthorizationMiddleware,
    ExplicitEnvoyIdentityMiddleware,
    configured_bearer,
    configured_header_guard,
    configured_identity,
)
from tests.models import ScopedWidget

CAFM_IDENTITY = {"organization": 0, "is_superuser": True, "permissions": ["quotation-delete"]}


def view(request: Any) -> None:
    """A stand-in for the resolved view function the middleware is handed."""


def make_request(**meta: str) -> Any:
    return RequestFactory().get("/api/widgets/", **meta)


@pytest.fixture
def stub_resolver(monkeypatch: pytest.MonkeyPatch) -> None:
    import envoy_pyauth.middleware as envoy_middleware

    monkeypatch.setattr(envoy_middleware, "_resolve", lambda header: {"organization": 7, "permissions": []})


def test_configured_helpers_defaults_overrides_and_isolation() -> None:
    assert configured_identity() == testing.DEFAULT_ENVOY_IDENTITY
    assert configured_bearer() == testing.DEFAULT_TEST_BEARER
    assert configured_header_guard() is True

    with override_settings(
        NETIX_TEST_ENVOY_IDENTITY=CAFM_IDENTITY,
        NETIX_TEST_ENVOY_BEARER="Bearer asset-service-test-platform",
        NETIX_TEST_ENVOY_HEADER_GUARD=False,
    ):
        copy = configured_identity()
        assert copy["permissions"] == ["quotation-delete"]
        copy["permissions"].append("stowaway")
        assert CAFM_IDENTITY["permissions"] == ["quotation-delete"]
        assert configured_bearer() == "Bearer asset-service-test-platform"
        assert configured_header_guard() is False

    with override_settings(NETIX_TEST_ENVOY_IDENTITY={"organization": 3}):
        assert configured_identity() == {"organization": 3, "permissions": []}


class TestEnvoyTestAuthorizationMiddleware:
    @override_settings(NETIX_TEST_ENVOY_IDENTITY=CAFM_IDENTITY)
    def test_injects_the_token_and_resolves_it_at_the_v2_seam(self) -> None:
        request = make_request()
        middleware = EnvoyTestAuthorizationMiddleware(lambda _request: None)
        assert middleware.process_view(request, view, (), {}) is None
        assert request.META["HTTP_AUTHORIZATION"] == testing.DEFAULT_TEST_BEARER
        assert request.envoy == CAFM_IDENTITY

    def test_a_request_that_brings_its_own_credential_is_resolved_for_real(self, stub_resolver: None) -> None:
        # update-service and stormbreaker use META.setdefault with no guard, so their denial tests pass vacuously.
        request = make_request(HTTP_AUTHORIZATION="Bearer someone-elses-token")
        EnvoyTestAuthorizationMiddleware(lambda _request: None).process_view(request, view, (), {})
        assert request.envoy == {"organization": 7, "permissions": []}
        assert request.META["HTTP_AUTHORIZATION"] == "Bearer someone-elses-token"

    @pytest.mark.parametrize("via_setting", [False, True])
    def test_header_guard_can_be_disabled_by_subclass_or_setting(self, stub_resolver: None, via_setting: bool) -> None:
        class UnguardedMiddleware(EnvoyTestAuthorizationMiddleware):
            header_guard = False

        mw_cls = EnvoyTestAuthorizationMiddleware if via_setting else UnguardedMiddleware
        overrides: dict[str, Any] = (
            {"NETIX_TEST_ENVOY_HEADER_GUARD": False, "NETIX_TEST_ENVOY_IDENTITY": CAFM_IDENTITY} if via_setting else {}
        )
        expected = CAFM_IDENTITY if via_setting else testing.DEFAULT_ENVOY_IDENTITY
        request = make_request(HTTP_AUTHORIZATION="Bearer someone-elses-token")
        with override_settings(**overrides):
            mw_cls(lambda _request: None).process_view(request, view, (), {})
        assert request.envoy == expected
        if via_setting:
            assert request.META["HTTP_AUTHORIZATION"] == testing.DEFAULT_TEST_BEARER


class TestExplicitEnvoyIdentityMiddleware:
    @override_settings(NETIX_TEST_ENVOY_IDENTITY=CAFM_IDENTITY)
    def test_assigns_the_identity_without_touching_the_resolver(self) -> None:
        request = make_request()
        assert ExplicitEnvoyIdentityMiddleware(lambda _request: None).process_view(request, view, (), {}) is None
        assert request.envoy == CAFM_IDENTITY
        assert "HTTP_AUTHORIZATION" not in request.META


class TestThroughTheRealStack:
    @pytest.fixture
    def widget(self, db: Any) -> ScopedWidget:
        return ScopedWidget.objects.create(label="listed", organization_id=7)

    def test_unidentified_sees_nothing_and_swapped_middleware_authenticates(self, widget: ScopedWidget) -> None:
        assert APIClient().get("/api/widgets/").json()["results"] == []
        middleware = testing.swap_auth_middleware(
            ["django.middleware.common.CommonMiddleware", testing.ENVOY_MIDDLEWARE_PATH],
            testing.EXPLICIT_MIDDLEWARE_PATH,
        )
        with override_settings(MIDDLEWARE=middleware, NETIX_TEST_ENVOY_IDENTITY=CAFM_IDENTITY):
            response = APIClient().get("/api/widgets/")
        assert response.status_code == 200
        assert [row["label"] for row in response.json()["results"]] == ["listed"]
