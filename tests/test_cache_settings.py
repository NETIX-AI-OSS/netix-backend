"""The Redis/Sentinel CACHES factory: both branches, the django_redis knobs, and the strict/lenient env fork."""

from __future__ import annotations

import pytest
from django.core.exceptions import ImproperlyConfigured

from netix_backend.django.cache import (
    DEFAULT_CLIENT,
    DEFAULT_CONNECTION_FACTORY,
    SENTINEL_CLIENT,
    SENTINEL_CONNECTION_FACTORY,
    SENTINEL_CONNECTION_POOL,
    cache_ttls,
    redis_caches,
)
from netix_backend.env import ConfigurationError

REDIS_ENV = {
    "SENTINEL_ENABLED": "FALSE",
    "REDIS_HOST": "redis.svc",
    "REDIS_PORT": "6379",
    "REDIS_DB": "3",
    "REDIS_PASSWORD": "hunter2",
    "SENTINEL_HOST": "sentinel-0",
    "SENTINEL_PORT": "26379",
    "SENTINEL_SERVICE": "mymaster",
    "CACHE_TTL": "120",
    "CACHE_ENABLED": "TRUE",
}


@pytest.fixture(autouse=True)
def redis_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in REDIS_ENV.items():
        monkeypatch.setenv(name, value)


def options(**kwargs: object) -> dict:
    return redis_caches(**kwargs).caches["default"]["OPTIONS"]  # type: ignore[arg-type]


class TestPlainRedisBranch:
    def test_defaults_location_client_factory_and_ignore_exceptions(self) -> None:
        settings = redis_caches(sentinel_enabled=False)
        default = settings.caches["default"]
        assert default["LOCATION"] == "redis://redis.svc:6379/3"
        assert default["BACKEND"] == "django_redis.cache.RedisCache"
        assert default["OPTIONS"]["CLIENT_CLASS"] == DEFAULT_CLIENT
        assert default["OPTIONS"]["IGNORE_EXCEPTIONS"] is False
        assert settings.ignore_exceptions is False
        # django_redis' own default, bound unconditionally so settings.py never has to guard the else branch.
        assert settings.connection_factory == DEFAULT_CONNECTION_FACTORY
        assert settings.sentinels == []
        assert settings.sentinel_hosts == []

    def test_env_flag_explicit_overrides_and_custom_alias(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SENTINEL_ENABLED", "TRUE")
        assert redis_caches().connection_factory == SENTINEL_CONNECTION_FACTORY

        settings = redis_caches(sentinel_enabled=False, host="localhost", port=6380, db=9, password="")
        assert settings.caches["default"]["LOCATION"] == "redis://localhost:6380/9"
        assert settings.caches["default"]["OPTIONS"]["PASSWORD"] == ""
        assert set(redis_caches(sentinel_enabled=False, alias="sessions").caches) == {"sessions"}


class TestSentinelBranch:
    def test_defaults_location_hosts_and_options(self) -> None:
        settings = redis_caches(sentinel_enabled=True)
        resolved = settings.caches["default"]["OPTIONS"]
        assert settings.caches["default"]["LOCATION"] == "redis://mymaster/3"
        assert settings.connection_factory == SENTINEL_CONNECTION_FACTORY
        assert settings.sentinels == [("sentinel-0", "26379")]
        assert settings.sentinel_hosts == ["sentinel-0"]
        assert resolved["CLIENT_CLASS"] == SENTINEL_CLIENT
        assert resolved["CONNECTION_POOL_CLASS"] == SENTINEL_CONNECTION_POOL
        assert resolved["SENTINELS"] == [("sentinel-0", "26379")]
        assert resolved["SENTINEL_KWARGS"] == {"password": "hunter2"}

    @pytest.mark.parametrize("raw_hosts", [["s-0", "s-1"], "s-0, s-1 ,"])
    def test_multi_host_list_and_comma_string(self, raw_hosts: list[str] | str) -> None:
        settings = redis_caches(sentinel_enabled=True, sentinel_hosts=raw_hosts)
        assert settings.sentinel_hosts == ["s-0", "s-1"]
        assert settings.sentinels == [("s-0", "26379"), ("s-1", "26379")]

    def test_no_resolved_host_is_a_configuration_failure(self) -> None:
        with pytest.raises(ImproperlyConfigured, match="resolved to no hosts"):
            redis_caches(sentinel_enabled=True, sentinel_hosts=" , ")


class TestUsername:
    def test_without_one_the_password_goes_to_the_default_user(self) -> None:
        assert "USERNAME" not in options(sentinel_enabled=True)

    @pytest.mark.parametrize("sentinel", [True, False])
    def test_env_and_argument_reach_redis_and_sentinel(self, monkeypatch: pytest.MonkeyPatch, sentinel: bool) -> None:
        monkeypatch.setenv("REDIS_USERNAME", "svc_app")
        resolved = options(sentinel_enabled=sentinel)
        assert resolved["USERNAME"] == "svc_app"
        assert resolved.get("SENTINEL_KWARGS") == ({"username": "svc_app", "password": "hunter2"} if sentinel else None)
        assert options(sentinel_enabled=sentinel, username="other")["USERNAME"] == "other"


class TestEnvStyle:
    @pytest.mark.parametrize(
        ("missing_var", "kwargs"),
        [
            ("REDIS_HOST", {"sentinel_enabled": False}),
            ("SENTINEL_ENABLED", {}),
        ],
    )
    def test_strict_raises_on_missing_variable(
        self, monkeypatch: pytest.MonkeyPatch, missing_var: str, kwargs: dict[str, object]
    ) -> None:
        monkeypatch.delenv(missing_var)
        with pytest.raises(ConfigurationError, match=missing_var):
            redis_caches(**kwargs)  # type: ignore[arg-type]

    def test_lenient_falls_back_to_local_and_sentinel_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in (
            "REDIS_HOST",
            "REDIS_PORT",
            "REDIS_DB",
            "REDIS_PASSWORD",
            "SENTINEL_HOST",
            "SENTINEL_PORT",
            "SENTINEL_SERVICE",
        ):
            monkeypatch.delenv(name)
        plain = redis_caches(sentinel_enabled=False, strict=False)
        assert plain.caches["default"]["LOCATION"] == "redis://localhost:6379/0"
        assert plain.caches["default"]["OPTIONS"]["PASSWORD"] == ""

        sentinel = redis_caches(sentinel_enabled=True, strict=False)
        assert sentinel.sentinels == [("localhost", "26379")]
        assert sentinel.caches["default"]["LOCATION"] == "redis://mymaster/0"

    @pytest.mark.parametrize(
        ("strict", "expected_factory"),
        [
            (True, DEFAULT_CONNECTION_FACTORY),
            (False, SENTINEL_CONNECTION_FACTORY),
        ],
    )
    def test_sentinel_flag_case_sensitivity_follows_strictness(
        self, monkeypatch: pytest.MonkeyPatch, strict: bool, expected_factory: str
    ) -> None:
        monkeypatch.setenv("SENTINEL_ENABLED", "true")
        assert redis_caches(strict=strict).connection_factory == expected_factory

    def test_an_empty_password_is_not_treated_as_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("REDIS_PASSWORD", "")
        assert options(sentinel_enabled=False)["PASSWORD"] == ""


def test_ignore_exceptions_and_logging_knobs() -> None:
    settings = redis_caches(sentinel_enabled=True, ignore_exceptions=True, logger_name="cache")
    assert settings.ignore_exceptions is True
    assert settings.log_ignored_exceptions is True
    assert settings.logger_name == "cache"
    # OPTIONS is read before the module-level name, so both have to agree.
    assert settings.caches["default"]["OPTIONS"]["IGNORE_EXCEPTIONS"] is True
    assert redis_caches(sentinel_enabled=False, log_ignored_exceptions=False).log_ignored_exceptions is False


@pytest.mark.parametrize(
    ("unset_ttl", "kwargs", "expected"),
    [
        (False, {}, (120, None, True)),
        (True, {}, (3600, None, True)),
        (False, {"ttl": 300}, (300, None, True)),
        (True, {"default_ttl": 300}, (300, None, True)),
        (False, {"long_ttl_factor": 24}, (120, 120 * 24, True)),
        (False, {"long_ttl": 3600, "long_ttl_factor": 24}, (120, 3600, True)),
        (False, {"enabled": False}, (120, None, False)),
    ],
)
def test_cache_ttls(
    monkeypatch: pytest.MonkeyPatch,
    unset_ttl: bool,
    kwargs: dict[str, object],
    expected: tuple[int, int | None, bool],
) -> None:
    if unset_ttl:
        monkeypatch.delenv("CACHE_TTL")
    resolved = cache_ttls(**kwargs)  # type: ignore[arg-type]
    assert (resolved.ttl, resolved.long_ttl, resolved.enabled) == expected
