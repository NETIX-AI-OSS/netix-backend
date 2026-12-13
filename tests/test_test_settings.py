"""Tests for the two-phase test-settings recipe: env application, base import, and the override dict."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from netix_backend.django import test_settings, testing
from netix_backend.django.test_settings import (
    DisableMigrations,
    EnvoySpec,
    apply_test_env,
    load_base_settings,
    test_overrides,
)

SQLITE = "django.db.backends.sqlite3"
LOCMEM = "django.core.cache.backends.locmem.LocMemCache"


@pytest.fixture
def clean_env() -> Iterator[None]:
    """apply_test_env writes straight to os.environ, so the whole mapping is snapshotted and put back."""
    original = dict(os.environ)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(original)


@pytest.fixture
def base_module() -> Iterator[ModuleType]:
    """A stand-in for `app.settings`: the only attribute test_overrides reads from it is MIDDLEWARE."""
    module = ModuleType("netix_fake_settings")
    module.MIDDLEWARE = [  # type: ignore[attr-defined]
        "django.middleware.common.CommonMiddleware",
        testing.ENVOY_MIDDLEWARE_PATH,
        "app.middleware.RequestLog",
    ]
    module.ALLOWED_HOSTS = ["from-the-base"]  # type: ignore[attr-defined]
    module.lowercase_helper = "ignored"  # type: ignore[attr-defined]
    sys.modules["netix_fake_settings"] = module
    try:
        yield module
    finally:
        del sys.modules["netix_fake_settings"]


class TestApplyTestEnv:
    def test_setdefault_baseline_respects_exported_and_keyword_overrides(self, clean_env: None) -> None:
        os.environ.pop("POSTGRES_NAME", None)
        os.environ.pop("CSRF_TRUSTED_ORIGINS", None)
        os.environ.pop("SESSION_CUSTOMER_FILTER", None)
        os.environ["REDIS_HOST"] = "redis-prod.internal"

        applied = apply_test_env(
            CSRF_TRUSTED_ORIGINS="http://testserver",
            USER_SVC_URL="http://user",
            SESSION_CUSTOMER_FILTER="TRUE",
        )
        assert os.environ["POSTGRES_NAME"] == applied["POSTGRES_NAME"] == "test"
        assert os.environ["REDIS_HOST"] == applied["REDIS_HOST"] == "redis-prod.internal"
        assert os.environ["CSRF_TRUSTED_ORIGINS"] == "http://testserver"
        assert applied["USER_SVC_URL"] == "http://user"
        assert applied["SESSION_CUSTOMER_FILTER"] == "TRUE"

    def test_force_beats_exported_and_exclude_beats_both(self, clean_env: None) -> None:
        # Hazard 1 & 2: cafm forces REDIS_HOST; user-management excludes DJANGO_SECRET.
        os.environ["REDIS_HOST"] = "redis-prod.internal"
        os.environ.pop("DJANGO_SECRET", None)
        applied = apply_test_env(
            force={"REDIS_HOST": "localhost", "SENTINEL_SERVICE": "mymaster"},
            exclude=("DJANGO_SECRET",),
        )
        assert os.environ["REDIS_HOST"] == applied["REDIS_HOST"] == "localhost"
        assert applied["SENTINEL_SERVICE"] == "mymaster"
        assert "DJANGO_SECRET" not in os.environ and "DJANGO_SECRET" not in applied

        os.environ.pop("REDIS_HOST", None)
        excluded_force = apply_test_env(force={"REDIS_HOST": "localhost"}, exclude=("REDIS_HOST",))
        assert "REDIS_HOST" not in os.environ and "REDIS_HOST" not in excluded_force


class TestLoadBaseSettings:
    def test_copies_uppercase_and_honours_skip_existing(self, base_module: ModuleType) -> None:
        namespace: dict[str, Any] = {"ALLOWED_HOSTS": ["already-here"]}
        assert load_base_settings(namespace, "netix_fake_settings") is base_module
        assert namespace["ALLOWED_HOSTS"] == ["from-the-base"]
        assert "lowercase_helper" not in namespace

        preserved: dict[str, Any] = {"ALLOWED_HOSTS": ["already-here"]}
        load_base_settings(preserved, "netix_fake_settings", skip_existing=True)
        assert preserved["ALLOWED_HOSTS"] == ["already-here"]
        assert preserved["MIDDLEWARE"] == base_module.MIDDLEWARE


class TestDatabasesAndCaches:
    def test_defaults_emit_only_databases_caches_and_empty_routers(self) -> None:
        overrides = test_overrides()
        assert overrides == {
            "DATABASES": {"default": {"ENGINE": SQLITE, "NAME": ":memory:"}},
            "CACHES": {"default": {"BACKEND": LOCMEM}},
            "DATABASE_ROUTERS": [],
        }

    def test_database_path_engine_mapping_and_routers(self, tmp_path: Path) -> None:
        name = tmp_path / "test.sqlite3"
        assert test_overrides(database=name)["DATABASES"]["default"]["NAME"] == name
        gis = "django.contrib.gis.db.backends.spatialite"
        assert test_overrides(engine=gis)["DATABASES"]["default"]["ENGINE"] == gis
        verbatim = {"ENGINE": "django.contrib.gis.db.backends.postgis", "NAME": "asset", "HOST": "postgis"}
        assert test_overrides(database=verbatim)["DATABASES"]["default"] == verbatim
        assert "DATABASE_ROUTERS" not in test_overrides(clear_routers=False)

    def test_aliases_mirror_and_atomic_requests(self) -> None:
        cloned = test_overrides(aliases=("readonly",))["DATABASES"]
        assert cloned["readonly"] == cloned["default"] and cloned["readonly"] is not cloned["default"]

        mirrored = test_overrides(database="test.sqlite3", aliases=("readonly",), alias_mirror=True)["DATABASES"]
        assert mirrored["readonly"]["TEST"] == {"MIRROR": "default"}
        assert "TEST" not in mirrored["default"]

        non_atomic = test_overrides(aliases=("readonly",), atomic_requests=False)["DATABASES"]
        assert non_atomic["default"]["ATOMIC_REQUESTS"] is False
        assert non_atomic["readonly"]["ATOMIC_REQUESTS"] is False

    @pytest.mark.parametrize(
        ("kwargs", "key", "expected"),
        [
            ({"cache_location": "tag-tests"}, "CACHES", {"default": {"BACKEND": LOCMEM, "LOCATION": "tag-tests"}}),
            ({"session_backend": "cache"}, "SESSION_ENGINE", "django.contrib.sessions.backends.cache"),
            (
                {"session_backend": "signed_cookies"},
                "SESSION_ENGINE",
                "django.contrib.sessions.backends.signed_cookies",
            ),
            ({"fast_hashers": True}, "PASSWORD_HASHERS", ["django.contrib.auth.hashers.MD5PasswordHasher"]),
            ({"disable_migrations": ["tag"]}, "MIGRATION_MODULES", {"tag": None}),
            ({"email_locmem": True}, "EMAIL_BACKEND", "django.core.mail.backends.locmem.EmailBackend"),
        ],
    )
    def test_cache_session_and_speed_knobs(self, kwargs: dict[str, Any], key: str, expected: Any) -> None:
        assert test_overrides(**kwargs)[key] == expected

    def test_disable_migrations_everywhere_and_empty_list(self) -> None:
        modules = test_overrides(disable_migrations=True)["MIGRATION_MODULES"]
        assert isinstance(modules, DisableMigrations)
        assert "any_app_label" in modules
        assert modules["any_app_label"] is None
        assert "MIGRATION_MODULES" not in test_overrides(disable_migrations=[])

    def test_static_root_modes(self, tmp_path: Path) -> None:
        throwaway = test_overrides(static_root=True)["STATIC_ROOT"]
        assert os.path.isdir(throwaway) and os.listdir(throwaway) == []

        target = str(tmp_path / "staticfiles")
        assert test_overrides(static_root=target)["STATIC_ROOT"] == target
        assert os.path.isdir(target)
        # Idempotent when directory already exists.
        assert test_overrides(static_root=target)["STATIC_ROOT"] == target

    def test_celery_and_quiet_db_logging_are_fresh_copies(self) -> None:
        celery = test_overrides(celery_eager=True)
        assert celery["CELERY_TASK_ALWAYS_EAGER"] is True
        assert celery["CELERY_TASK_EAGER_PROPAGATES"] is False
        assert celery["CELERY_BROKER_URL"] == "memory://"
        assert celery["CELERY_RESULT_BACKEND"] == "cache+memory://"
        celery["CELERY_BROKER_URL"] = "stowaway"
        assert test_settings.CELERY_EAGER_SETTINGS["CELERY_BROKER_URL"] == "memory://"

        first = test_overrides(quiet_db_logging=True)["LOGGING"]
        assert first["handlers"]["console"]["class"] == "logging.NullHandler"
        assert first["loggers"]["django.db.backends"]["level"] == "ERROR"
        first["loggers"]["django.db.backends"]["level"] = "DEBUG"
        assert test_overrides(quiet_db_logging=True)["LOGGING"]["loggers"]["django.db.backends"]["level"] == "ERROR"


class TestEnvoyOverrides:
    def test_no_envoy_keys_unless_a_spec_is_given(self, base_module: ModuleType) -> None:
        assert "NETIX_TEST_ENVOY_IDENTITY" not in test_overrides(base_module)

    @pytest.mark.parametrize(
        ("spec", "expected_middleware"),
        [
            (EnvoySpec(permissions=["tag-view"]), testing.TEST_MIDDLEWARE_PATH),
            (EnvoySpec(mode="explicit"), testing.EXPLICIT_MIDDLEWARE_PATH),
            (
                EnvoySpec(middleware="app.test_auth_middleware.TestAuthorizationMiddleware"),
                "app.test_auth_middleware.TestAuthorizationMiddleware",
            ),
            (EnvoySpec(mode="none"), None),
        ],
    )
    def test_middleware_modes(self, base_module: ModuleType, spec: EnvoySpec, expected_middleware: str | None) -> None:
        overrides = test_overrides(base_module, envoy=spec)
        if expected_middleware is None:
            assert "MIDDLEWARE" not in overrides
        else:
            assert overrides["MIDDLEWARE"][1] == expected_middleware

    def test_standalone_username_bearer_and_verbatim_identity(self, base_module: ModuleType) -> None:
        standalone = test_overrides(envoy=EnvoySpec(permissions=["ai-report-view"]))
        assert "MIDDLEWARE" not in standalone
        assert standalone["NETIX_TEST_ENVOY_IDENTITY"]["permissions"] == ["ai-report-view"]

        named = test_overrides(base_module, envoy=EnvoySpec(username="tag-service-test-platform"))
        assert named["NETIX_TEST_ENVOY_IDENTITY"]["username"] == "tag-service-test-platform"
        assert named["NETIX_TEST_ENVOY_BEARER"] == "Bearer tag-service-test-platform"

        explicit = test_overrides(
            base_module, envoy=EnvoySpec(username="stormbreaker-test-platform", bearer="api stormbreaker-key")
        )
        assert explicit["NETIX_TEST_ENVOY_BEARER"] == "api stormbreaker-key"

        identity = {"organization": 0, "is_superuser": True, "permissions": ["quotation-delete"]}
        verbatim = test_overrides(base_module, envoy=EnvoySpec(identity=identity))
        assert verbatim["NETIX_TEST_ENVOY_IDENTITY"] == identity
        assert verbatim["NETIX_TEST_ENVOY_IDENTITY"] is not identity


class TestRepoCollapse:
    """Each call reproduces one repo's current effective override block, key for key."""

    def test_tag_service(self, base_module: ModuleType, tmp_path: Path) -> None:
        name = tmp_path / "test.sqlite3"
        overrides = test_overrides(
            base_module,
            database=name,
            aliases=("readonly",),
            cache_location="tag-tests",
            session_backend="signed_cookies",
            disable_migrations=["tag"],
            envoy=EnvoySpec(
                permissions=["tag-view", "tag-edit", "tag-delete", "control-tag-write", "tagging-rule-configure"],
                username="tag-service-test-platform",
            ),
        )
        assert overrides == {
            "DATABASES": {
                "default": {"ENGINE": SQLITE, "NAME": name},
                "readonly": {"ENGINE": SQLITE, "NAME": name},
            },
            "DATABASE_ROUTERS": [],
            "CACHES": {"default": {"BACKEND": LOCMEM, "LOCATION": "tag-tests"}},
            "SESSION_ENGINE": "django.contrib.sessions.backends.signed_cookies",
            "MIGRATION_MODULES": {"tag": None},
            "NETIX_TEST_ENVOY_IDENTITY": {
                "username": "tag-service-test-platform",
                "user_id": 0,
                "organization": 0,
                "is_superuser": True,
                "is_platform_internal": True,
                "user_type": "service",
                "permissions": [
                    "tag-view",
                    "tag-edit",
                    "tag-delete",
                    "control-tag-write",
                    "tagging-rule-configure",
                ],
                "groups": [],
                "feature_flags": [],
            },
            "NETIX_TEST_ENVOY_BEARER": "Bearer tag-service-test-platform",
            "MIDDLEWARE": [
                "django.middleware.common.CommonMiddleware",
                testing.TEST_MIDDLEWARE_PATH,
                "app.middleware.RequestLog",
            ],
        }

    def test_stormbreaker_backend(self, base_module: ModuleType, tmp_path: Path) -> None:
        static_root = str(tmp_path / "stormbreaker-staticfiles")
        overrides = test_overrides(
            base_module,
            aliases=("readonly",),
            fast_hashers=True,
            static_root=static_root,
            envoy=EnvoySpec(
                username="stormbreaker-test-platform",
                middleware="app.test_auth_middleware.TestAuthorizationMiddleware",
            ),
        )
        assert overrides["MIDDLEWARE"][1] == "app.test_auth_middleware.TestAuthorizationMiddleware"
        assert overrides["PASSWORD_HASHERS"] == ["django.contrib.auth.hashers.MD5PasswordHasher"]
        assert overrides["STATIC_ROOT"] == static_root
        assert overrides["NETIX_TEST_ENVOY_IDENTITY"]["username"] == "stormbreaker-test-platform"
        assert overrides["NETIX_TEST_ENVOY_BEARER"] == "Bearer stormbreaker-test-platform"
        assert os.path.isdir(static_root)


class TestLegacyApiStillWorks:
    def test_v1_helpers(self) -> None:
        assert testing.netix_test_settings()["POSTGRES_NAME"] == "test"
        assert testing.sqlite_databases() == {"default": {"ENGINE": SQLITE, "NAME": ":memory:"}}
        assert testing.sqlite_databases("/tmp/db.sqlite3")["default"]["NAME"] == "/tmp/db.sqlite3"
