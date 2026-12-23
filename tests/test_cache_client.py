"""redis_caches() against a fake server: entries, misses, refused values and the one-time upgrade of old entries."""

from __future__ import annotations

import pickle
from collections import OrderedDict
from datetime import UTC, date, datetime, time
from typing import Any

import fakeredis
import pytest
from django.core.cache import caches
from django.test import override_settings
from django.utils.safestring import mark_safe

from netix_backend.django.cache import redis_caches
from netix_backend.django.cache_client import DefaultClient
from netix_backend.django.cache_upgrade import main, upgrade


class Executed:
    """Unpickling this would set ``ran``."""

    ran = False

    def __reduce__(self) -> Any:
        return (setattr, (Executed, "ran", True))


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(DefaultClient, "connect", lambda *args, **kwargs: fake)
    settings = redis_caches(sentinel_enabled=False, host="redis.svc", port=6379, db=0, password="")
    with override_settings(CACHES=settings.caches):
        yield fake


def test_values_and_counters_use_the_versioned_key(server: Any) -> None:
    cache = caches["default"]
    cache.set("row", {"day": date(2026, 12, 23)}, 60)
    cache.set("count", 1)
    assert cache.incr("count") == 2
    assert cache.get("row") == {"day": date(2026, 12, 23)}
    assert cache.get_many(["row", "count", "none"]) == {"row": {"day": date(2026, 12, 23)}, "count": 2}
    assert set(server.keys()) == {b":2:row", b":2:count"}


def test_a_planted_pickle_is_a_miss_and_never_runs(server: Any) -> None:
    cache = caches["default"]
    cache.set("good", "kept")
    server.set(":2:bad", pickle.dumps(Executed()))
    assert cache.get("bad", "default") == "default"
    assert cache.get_many(["good", "bad"]) == {"good": "kept"}
    assert Executed.ran is False


def test_an_uncacheable_value_is_not_stored(server: Any) -> None:
    cache = caches["default"]
    odd = object()
    assert cache.set("odd", odd) is False
    assert cache.add("odd", odd) is None
    assert cache.get_or_set("odd", odd) is odd
    assert server.keys() == []


def test_upgrade_copies_named_plain_entries_once_and_keeps_their_ttl(server: Any) -> None:
    server.set(":1:session:a", pickle.dumps({"user": 1, "seen": date(2026, 12, 23)}), ex=100)
    server.set(":1:session:n", 5)
    server.set(":1:session:bad", pickle.dumps(Executed()))
    server.set(":1:session:zone", pickle.dumps(UTC))
    server.set(":1:other", pickle.dumps("left alone"))
    server.sadd(":1:session:set", "x")

    assert upgrade(["session:"]) == {"copied": 2, "skipped": 2}
    assert Executed.ran is False
    cache = caches["default"]
    assert cache.get("session:a") == {"user": 1, "seen": date(2026, 12, 23)}
    assert 0 < server.ttl(":2:session:a") <= 100
    assert cache.get("session:n") == 5
    assert server.ttl(":2:session:n") == -1
    assert cache.get("other") is None

    cache.set("session:a", {"user": 2})
    assert upgrade(["session:"]) == {"present": 2, "skipped": 2}
    assert cache.get("session:a") == {"user": 2}


@pytest.mark.parametrize(
    "value",
    [
        datetime(2026, 12, 23, tzinfo=UTC),
        time(4, 5, 6),
        OrderedDict(a=1),
        mark_safe("<b>"),
    ],
)
def test_upgrade_reads_the_plain_types_a_session_may_hold(server: Any, value: Any) -> None:
    server.set(":1:session:a", pickle.dumps(value))
    assert upgrade(["session:"]) == {"copied": 1}
    assert caches["default"].get("session:a") == value


def test_upgrade_passes_over_a_key_that_expired_after_the_scan(server: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    del server
    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(fake, "scan_iter", lambda **kwargs: iter([b":1:session:gone"]))
    monkeypatch.setattr(DefaultClient, "connect", lambda *args, **kwargs: fake)
    assert not upgrade(["session:"])


def test_upgrade_command(server: Any, capsys: pytest.CaptureFixture[str]) -> None:
    server.set(":1:session:n", 5)
    main(["session:"])
    assert "1 copied" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="usage"):
        main([])
