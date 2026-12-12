"""The DATABASES factory: the fleet's per-repo aliases reproduced as literal dicts, plus the OMIT/FromEnv contracts."""

from __future__ import annotations

import os
from typing import Any

import pytest

from netix_backend.database import (
    OMIT,
    POSTGIS_ENGINE,
    POSTGRES_ENGINE,
    REQUIRED,
    FromEnv,
    postgres_database,
    replica_of,
)

DB_ENV = {
    "POSTGRES_NAME": "netix",
    "POSTGRES_USER": "netix_user",
    "POSTGRES_PASSWORD": "hunter2",
    "POSTGRES_HOST": "db.svc",
    "POSTGRES_PORT": "5432",
}

# Cleared so every default-bearing FromEnv in the table below exercises its default rather than a stray value.
OPTIONAL_ENV = (
    "POSTGRES_CONN_MAX_AGE",
    "CONN_MAX_AGE",
    "POSTGRES_CONNECT_TIMEOUT",
    "POSTGRES_READ_HOST",
    "POSTGRES_READ_PORT",
    "POSTGRES_READONLY_HOST",
    "POSTGRES_READONLY_PORT",
    "POSTGRES_READ_REPLICA_HOST",
    "POSTGRES_READ_REPLICA_PORT",
    "DJANGO_DB_ENGINE",
)


def _base_db(**overrides: Any) -> dict[str, Any]:
    """Canonical default dict returned by postgres_database(); pass value=OMIT to drop a key."""
    base: dict[str, Any] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "netix",
        "USER": "netix_user",
        "PASSWORD": "hunter2",
        "HOST": "db.svc",
        "PORT": "5432",
        "CONN_MAX_AGE": 0,
        "ATOMIC_REQUESTS": False,
        "DISABLE_SERVER_SIDE_CURSORS": True,
        "OPTIONS": {"prepare_threshold": None},
    }
    for key, value in overrides.items():
        if value is OMIT:
            base.pop(key, None)
        else:
            base[key] = value
    return base


@pytest.fixture(autouse=True)
def db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in DB_ENV.items():
        monkeypatch.setenv(name, value)
    for name in OPTIONAL_ENV:
        monkeypatch.delenv(name, raising=False)


class TestPerRepoAliases:
    """Each expected dict is what the named settings.py binds, with v1.5.0's prepare_threshold default applied."""

    @pytest.mark.parametrize(
        ("kwargs", "expected"),
        [
            ({"conn_max_age": 0}, _base_db()),
            ({"conn_max_age": 0, "conn_health_checks": True}, _base_db(CONN_HEALTH_CHECKS=True)),
            ({"conn_max_age": OMIT}, _base_db(CONN_MAX_AGE=OMIT)),
            (
                {
                    "host": FromEnv("POSTGRES_HOST", "historian.platform"),
                    "port": FromEnv("POSTGRES_PORT", "5432"),
                    "conn_max_age": 60,
                    "conn_health_checks": True,
                    "prepare_threshold": None,
                    "connect_timeout": 5,
                },
                _base_db(
                    CONN_MAX_AGE=60,
                    CONN_HEALTH_CHECKS=True,
                    OPTIONS={"prepare_threshold": None, "connect_timeout": 5},
                ),
            ),
            (
                {
                    "host": FromEnv("POSTGRES_READONLY_HOST", "historian.platform"),
                    "port": FromEnv("POSTGRES_READONLY_PORT", "5433"),
                    "conn_max_age": 0,
                    "conn_health_checks": True,
                    "prepare_threshold": None,
                    "test": {"NAME": "postgres"},
                },
                _base_db(
                    HOST="historian.platform",
                    PORT="5433",
                    CONN_HEALTH_CHECKS=True,
                    TEST={"NAME": "postgres"},
                ),
            ),
        ],
    )
    def test_single_alias_repos(self, kwargs: dict[str, Any], expected: dict[str, Any]) -> None:
        assert postgres_database(**kwargs) == expected

    def test_asset_service_default_and_conditional_read_replica(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("POSTGRES_CONN_MAX_AGE", "60")
        conn_max_age = int(os.environ.get("POSTGRES_CONN_MAX_AGE", 60))
        default = postgres_database(
            engine=POSTGIS_ENGINE,
            conn_max_age=conn_max_age,
            conn_health_checks=True,
            prepare_threshold=None,
        )
        assert default == _base_db(ENGINE=POSTGIS_ENGINE, CONN_MAX_AGE=60, CONN_HEALTH_CHECKS=True)
        replica = postgres_database(
            engine=default["ENGINE"],
            name=default["NAME"],
            user=default["USER"],
            password=default["PASSWORD"],
            host="replica.svc",
            port="5433",
            conn_max_age=conn_max_age,
            conn_health_checks=True,
            prepare_threshold=None,
            test={"MIRROR": "default"},
        )
        assert replica == {**default, "HOST": "replica.svc", "PORT": "5433", "TEST": {"MIRROR": "default"}}
        # H4: the two aliases must not share one OPTIONS object the way the hand-written _DB_OPTIONS did.
        assert replica["OPTIONS"] is not default["OPTIONS"]

    def test_cafm_and_user_management_replicas(self) -> None:
        default = postgres_database(
            name=FromEnv("POSTGRES_NAME", "cafm"),
            user=FromEnv("POSTGRES_USER", "postgres"),
            password=FromEnv("POSTGRES_PASSWORD", "postgres"),
            host=FromEnv("POSTGRES_HOST", "historian.platform"),
            port=FromEnv("POSTGRES_PORT", "5432"),
            conn_max_age=FromEnv("POSTGRES_CONN_MAX_AGE", 0, cast=int),
            conn_health_checks=False,
            prepare_threshold=None,
        )
        assert default == _base_db(CONN_HEALTH_CHECKS=False)
        assert replica_of(default, host="replica.platform", port="5433", test={"MIRROR": "default"}) == {
            **default,
            "HOST": "replica.platform",
            "PORT": "5433",
            "TEST": {"MIRROR": "default"},
        }
        bare_replica = replica_of(default, host="historian.platform", port="5433")
        assert bare_replica == {**default, "HOST": "historian.platform", "PORT": "5433"}
        assert "TEST" not in bare_replica

    def test_data_service_default_and_strict_readonly(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("POSTGRES_READ_HOST", "readonly.svc")
        monkeypatch.setenv("POSTGRES_READ_PORT", "5433")
        common = {"conn_max_age": 60, "conn_health_checks": True, "prepare_threshold": None}
        expected = _base_db(CONN_MAX_AGE=60, CONN_HEALTH_CHECKS=True)
        assert postgres_database(**common) == expected
        readonly = postgres_database(host=FromEnv("POSTGRES_READ_HOST"), port=FromEnv("POSTGRES_READ_PORT"), **common)
        assert readonly == {**expected, "HOST": "readonly.svc", "PORT": "5433"}

    def test_tag_service_default_and_readonly_without_atomic_requests(self) -> None:
        common = {
            "conn_max_age": FromEnv("CONN_MAX_AGE", "0", cast=int),
            "prepare_threshold": None,
            "connect_timeout": 5,
        }
        expected_opts = {"prepare_threshold": None, "connect_timeout": 5}
        assert postgres_database(atomic_requests=True, **common) == _base_db(
            ATOMIC_REQUESTS=True, OPTIONS=expected_opts
        )
        # The readonly alias is the only one in the fleet that drops ATOMIC_REQUESTS while the default sets it.
        assert postgres_database(
            atomic_requests=OMIT,
            host=FromEnv("POSTGRES_READONLY_HOST", "historian.platform"),
            port=FromEnv("POSTGRES_READONLY_PORT", "5433"),
            **common,
        ) == _base_db(
            HOST="historian.platform",
            PORT="5433",
            ATOMIC_REQUESTS=OMIT,
            OPTIONS=expected_opts,
        )

    def test_vision_ai_service_needs_three_omits(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # H14: the only repo where the proposed defaults would *add* keys, so all three are dropped explicitly.
        for name in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST", "POSTGRES_PORT"):
            monkeypatch.delenv(name)
        assert postgres_database(
            atomic_requests=OMIT,
            disable_server_side_cursors=OMIT,
            user=FromEnv("POSTGRES_USER", "postgres"),
            password=FromEnv("POSTGRES_PASSWORD", ""),
            host=FromEnv("POSTGRES_HOST", "localhost"),
            port=FromEnv("POSTGRES_PORT", "5432"),
            conn_max_age=0,
            conn_health_checks=True,
        ) == _base_db(
            USER="postgres",
            PASSWORD="",
            HOST="localhost",
            CONN_HEALTH_CHECKS=True,
            ATOMIC_REQUESTS=OMIT,
            DISABLE_SERVER_SIDE_CURSORS=OMIT,
        )


class TestOptionsEmission:
    @pytest.mark.parametrize(
        ("kwargs", "expected_options"),
        [
            ({}, {"prepare_threshold": None}),
            ({"prepare_threshold": OMIT}, None),
            ({"prepare_threshold": None}, {"prepare_threshold": None}),
            ({"prepare_threshold": 5}, {"prepare_threshold": 5}),
            ({"prepare_threshold": OMIT, "connect_timeout": 5}, {"connect_timeout": 5}),
            (
                {"prepare_threshold": None, "options": {"sslmode": "require"}},
                {"prepare_threshold": None, "sslmode": "require"},
            ),
        ],
    )
    def test_options_matrix(self, kwargs: dict[str, Any], expected_options: dict[str, Any] | None) -> None:
        entry = postgres_database(**kwargs)
        if expected_options is None:
            assert "OPTIONS" not in entry
        else:
            assert entry["OPTIONS"] == expected_options

    def test_connect_timeout_reads_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("POSTGRES_CONNECT_TIMEOUT", "7")
        options = postgres_database(connect_timeout=FromEnv("POSTGRES_CONNECT_TIMEOUT", "5", cast=int))["OPTIONS"]
        assert options == {"prepare_threshold": None, "connect_timeout": 7}


class TestOmitAndExtras:
    def test_omit_drops_core_keys_and_extra_appends(self) -> None:
        assert set(postgres_database(engine=OMIT, name=OMIT, user=OMIT, password=OMIT, port=OMIT)) == {
            "HOST",
            "CONN_MAX_AGE",
            "ATOMIC_REQUESTS",
            "DISABLE_SERVER_SIDE_CURSORS",
            "OPTIONS",
        }
        assert postgres_database(extra={"TIME_ZONE": "UTC"})["TIME_ZONE"] == "UTC"

    def test_key_order_defaults_and_override(self) -> None:
        assert list(postgres_database(conn_health_checks=True, prepare_threshold=None, test={})) == [
            "ENGINE",
            "NAME",
            "USER",
            "PASSWORD",
            "HOST",
            "PORT",
            "CONN_MAX_AGE",
            "CONN_HEALTH_CHECKS",
            "ATOMIC_REQUESTS",
            "DISABLE_SERVER_SIDE_CURSORS",
            "OPTIONS",
            "TEST",
        ]
        # H1: Django reads DATABASES by key, so custom key_order ignores missing keys.
        entry = postgres_database(prepare_threshold=OMIT, key_order=("NAME", "OPTIONS", "ENGINE"))
        assert list(entry)[:2] == ["NAME", "ENGINE"]

    def test_the_sentinels_repr_as_their_names(self) -> None:
        assert repr(OMIT) == "OMIT"
        assert repr(REQUIRED) == "REQUIRED"


class TestFromEnv:
    def test_a_required_default_reproduces_os_environ_indexing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("POSTGRES_NAME")
        with pytest.raises(KeyError, match="POSTGRES_NAME"):
            postgres_database()

    @pytest.mark.parametrize(
        ("env_name", "env_value", "spec", "expected"),
        [
            ("POSTGRES_HOST", None, FromEnv("POSTGRES_HOST", "historian.platform"), "historian.platform"),
            # H2: empty and whitespace strings stay verbatim instead of falling back to defaults.
            ("POSTGRES_HOST", "", FromEnv("POSTGRES_HOST", "historian.platform"), ""),
            ("POSTGRES_HOST", "  ", FromEnv("POSTGRES_HOST"), "  "),
            ("CONN_MAX_AGE", "45", FromEnv("CONN_MAX_AGE", "0", cast=int), 45),
            ("CONN_MAX_AGE", None, FromEnv("CONN_MAX_AGE", "0", cast=int), 0),
            ("POSTGRES_CONN_MAX_AGE", None, FromEnv("POSTGRES_CONN_MAX_AGE", 0, cast=int), 0),
        ],
    )
    def test_resolution_and_casting(
        self, monkeypatch: pytest.MonkeyPatch, env_name: str, env_value: str | None, spec: FromEnv, expected: Any
    ) -> None:
        if env_value is None:
            monkeypatch.delenv(env_name, raising=False)
        else:
            monkeypatch.setenv(env_name, env_value)
        assert spec.resolve() == expected


class TestReplicaOf:
    def test_preserves_order_does_not_mutate_primary_and_omits_test_by_default(self) -> None:
        primary = {"ENGINE": "e", "NAME": "n", "HOST": "h", "PORT": "p", "CONN_MAX_AGE": 0}
        snapshot = dict(primary)
        replica = replica_of(primary, host="replica", port="5433")
        assert list(replica) == ["ENGINE", "NAME", "HOST", "PORT", "CONN_MAX_AGE"]
        assert (replica["HOST"], replica["PORT"]) == ("replica", "5433")
        assert "TEST" not in replica
        assert primary == snapshot

    def test_overrides_uppercase_resolve_env_and_support_omit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("POSTGRES_READ_HOST", "readonly.svc")
        primary = {"HOST": "h", "PORT": "p", "CONN_MAX_AGE": 60, "ATOMIC_REQUESTS": True}
        replica = replica_of(
            primary,
            host=FromEnv("POSTGRES_READ_HOST"),
            port="5433",
            conn_max_age=0,
            atomic_requests=OMIT,
        )
        assert replica["HOST"] == "readonly.svc"
        assert replica["CONN_MAX_AGE"] == 0
        assert "ATOMIC_REQUESTS" not in replica


def test_the_django_subpackage_re_export_is_the_same_object() -> None:
    from netix_backend.django import database as shim

    assert shim.postgres_database is postgres_database
    assert shim.replica_of is replica_of
    assert shim.OMIT is OMIT
    assert shim.POSTGRES_ENGINE == POSTGRES_ENGINE
