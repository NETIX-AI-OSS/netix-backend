"""Tests for the pytest plugin: env defaults and the two Envoy scoping fixtures."""

from __future__ import annotations

import importlib
import sys
import types
from typing import Any

import pytest

import netix_backend
from netix_backend.django import testing

# The pytest11 entry point imports these before coverage starts, so re-execute them under measurement.
importlib.reload(netix_backend)
importlib.reload(testing)


class FakeQuerySet:
    """Records the queryset calls the real EnvoyQueryFilter makes, so no database is needed."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def _record(self, name: str, *args: Any, **kwargs: Any) -> FakeQuerySet:
        self.calls.append((name, args, kwargs))
        return self

    def all(self) -> FakeQuerySet:
        return self._record("all")

    def none(self) -> FakeQuerySet:
        return self._record("none")

    def filter(self, *args: Any, **kwargs: Any) -> FakeQuerySet:
        return self._record("filter", *args, **kwargs)

    def order_by(self, *args: Any) -> FakeQuerySet:
        return self._record("order_by", *args)


class FakeModel:
    objects = FakeQuerySet()


class FakeRequest:
    def __init__(self, organization: int) -> None:
        self.envoy = {"organization": organization}


@pytest.fixture
def fake_model() -> type[FakeModel]:
    FakeModel.objects = FakeQuerySet()
    return FakeModel


def call_names(queryset: FakeQuerySet) -> list[str]:
    return [call[0] for call in queryset.calls]


def envoy_filter() -> Any:
    from envoy_pyauth.utils import EnvoyQueryFilter

    return EnvoyQueryFilter


class TestModuleScopeIsImportLight:
    def test_pytest_is_the_only_module_bound_at_module_scope(self) -> None:
        # pytest >=9.2 injects @py_builtins/@pytest_ar into every assertion-rewritten module's
        # globals; those are pytest internals, not imports made by the plugin.
        bound = {
            name
            for name, value in vars(testing).items()
            if isinstance(value, types.ModuleType) and not name.startswith("@")
        }
        assert bound == {"pytest"}

    def test_plugin_is_loaded_without_a_conftest(self, pytestconfig: pytest.Config) -> None:
        assert pytestconfig.pluginmanager.hasplugin("netix_backend")
        assert sys.modules["netix_backend.django.testing"] is testing


def test_netix_test_settings_merges_overrides_without_mutating_defaults() -> None:
    env = testing.netix_test_settings()
    assert env["DJANGO_SECRET"] == "test-secret-key-not-for-production"
    assert env["SESSION_CUSTOMER_FILTER"] == "FALSE"
    assert set(env) == set(testing.TEST_ENV_DEFAULTS)

    merged = testing.netix_test_settings(extra_env={"REDIS_DB": "3", "USER_SVC_URL": "http://user"})
    assert merged["REDIS_DB"] == "3"
    assert merged["USER_SVC_URL"] == "http://user"

    env["REDIS_DB"] = "9"
    assert testing.TEST_ENV_DEFAULTS["REDIS_DB"] == "0"


class TestUnscopedEnvoy:
    def test_get_queryset_returns_every_row_for_real_signature(
        self, unscoped_envoy: None, fake_model: type[FakeModel]
    ) -> None:
        result = envoy_filter().get_queryset(None, fake_model, True, "organization_id", delete_filter=False)
        assert call_names(fake_model.objects) == ["all"]
        assert result is fake_model.objects

    def test_filter_queryset_is_the_identity(self, unscoped_envoy: None) -> None:
        queryset = FakeQuerySet()
        assert envoy_filter().filter_queryset(None, queryset, True, include_shared=True) is queryset
        assert queryset.calls == []


class TestExplicitEnvoyIdentity:
    def test_default_identity_delegates_to_the_real_implementation(
        self, explicit_envoy_identity: None, fake_model: type[FakeModel]
    ) -> None:
        envoy_filter().get_queryset(None, fake_model, True)
        # Organization 0 is the platform view, so the real filter runs its unscoped branch.
        assert call_names(fake_model.objects) == ["filter", "order_by"]

    def test_existing_request_and_filter_queryset_delegate(
        self, explicit_envoy_identity: None, fake_model: type[FakeModel]
    ) -> None:
        envoy_filter().get_queryset(FakeRequest(7), fake_model, True)
        name, args, _ = fake_model.objects.calls[0]
        assert name == "filter"
        assert "organization_id__in" in str(args[0])

        queryset = FakeQuerySet()
        envoy_filter().filter_queryset(FakeRequest(7), queryset, True)
        assert call_names(queryset) == ["filter", "order_by"]


class TestScopedEnvoy:
    def test_scopes_to_supplied_organization(self, fake_model: type[FakeModel]) -> None:
        with testing.scoped_envoy({"organization": 7}):
            envoy_filter().get_queryset(None, fake_model, True)
        name, args, _ = fake_model.objects.calls[0]
        assert name == "filter"
        assert "7" in str(args[0])

    def test_defaults_to_shared_identity_and_restores_classmethods(self, fake_model: type[FakeModel]) -> None:
        with testing.scoped_envoy():
            assert not isinstance(envoy_filter().__dict__["get_queryset"], classmethod)
            envoy_filter().get_queryset(None, fake_model, True)
        assert call_names(fake_model.objects) == ["filter", "order_by"]
        assert isinstance(envoy_filter().__dict__["get_queryset"], classmethod)


def test_platform_test_identity_overrides_and_isolates_constant() -> None:
    identity = testing.platform_test_identity(permissions=["asset-map-write"], organization=7)
    assert identity["permissions"] == ["asset-map-write"]
    assert identity["username"] == "platform_internal"
    assert identity["organization"] == 7

    testing.platform_test_identity()["permissions"].append("x")
    assert testing.DEFAULT_TEST_PLATFORM_IDENTITY["permissions"] == []


BASE_MW = ["django.middleware.common.CommonMiddleware", testing.ENVOY_MIDDLEWARE_PATH, "app.other.Middleware"]


@pytest.mark.parametrize(
    ("middleware", "args", "kwargs", "expected"),
    [
        (BASE_MW, (), {}, [BASE_MW[0], testing.TEST_MIDDLEWARE_PATH, BASE_MW[2]]),
        (BASE_MW, (testing.EXPLICIT_MIDDLEWARE_PATH,), {}, [BASE_MW[0], testing.EXPLICIT_MIDDLEWARE_PATH, BASE_MW[2]]),
        (["a", "b"], (), {}, ["a", "b"]),
        (["app.Auth"], ("x",), {"target": "app.Auth"}, ["x"]),
    ],
)
def test_swap_auth_middleware(
    middleware: list[str], args: tuple[Any, ...], kwargs: dict[str, Any], expected: list[str]
) -> None:
    assert testing.swap_auth_middleware(middleware, *args, **kwargs) == expected


class TestLazyMiddlewareAttributes:
    def test_the_dotted_paths_resolve_the_way_django_resolves_middleware(self) -> None:
        from django.utils.module_loading import import_string

        from netix_backend.django import testing_middleware

        assert import_string(testing.TEST_MIDDLEWARE_PATH) is testing_middleware.EnvoyTestAuthorizationMiddleware
        assert import_string(testing.EXPLICIT_MIDDLEWARE_PATH) is testing_middleware.ExplicitEnvoyIdentityMiddleware

    def test_an_unknown_attribute_still_raises(self) -> None:
        with pytest.raises(AttributeError, match="has no attribute 'Nope'"):
            testing.Nope  # noqa: B018
