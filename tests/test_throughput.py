"""Worker throughput counters: the recorder and reader over a fake Redis."""

import json
import time
from typing import Any
from unittest.mock import Mock

import pytest
from redis.exceptions import RedisClusterException, RedisError

from netix_backend.throughput import (
    MAX_BUFFERED_MINUTES,
    RETENTION_MINUTES,
    ThroughputReader,
    ThroughputRecorder,
    minute_key,
    resolve_worker_name,
)


class FakePipeline:
    def __init__(self, results: Any = None) -> None:
        self.commands: list[tuple[Any, ...]] = []
        self.results = results

    def hincrby(self, key: str, field: str, amount: int) -> None:
        self.commands.append(("hincrby", key, field, amount))

    def expire(self, key: str, ttl: int) -> None:
        self.commands.append(("expire", key, ttl))

    def hset(self, key: str, field: str, value: str) -> None:
        self.commands.append(("hset", key, field, value))

    def hgetall(self, key: str) -> None:
        self.commands.append(("hgetall", key))

    def execute(self) -> Any:
        if isinstance(self.results, Exception):
            raise self.results
        return self.results if self.results is not None else [None] * len(self.commands)


class FakeRedis:
    def __init__(self, results: Any = None) -> None:
        self.pipelines: list[FakePipeline] = []
        self.results = results

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        pipe = FakePipeline(self.results)
        self.pipelines.append(pipe)
        return pipe


def _recorder(client: Any, **kwargs: Any) -> ThroughputRecorder:
    kwargs.setdefault("instance_id", "pod-1")
    # A huge flush interval keeps the background thread inert.
    kwargs.setdefault("flush_interval_secs", 3600)
    kwargs.setdefault("enabled", True)
    return ThroughputRecorder("w", redis_factory=lambda: client, organization_id=7, **kwargs)


def test_the_key_format_is_the_one_services_already_write(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRedis()
    recorder = _recorder(fake)
    monkeypatch.setattr(time, "time", lambda: 6000 * 60 + 1)
    recorder.record()
    recorder.record(4)
    recorder.record(0)
    recorder.flush()
    recorder.stop()

    commands = fake.pipelines[0].commands
    assert commands[:2] == [("hincrby", "wtp_w_6000", "pod-1", 5), ("expire", "wtp_w_6000", 90000)]
    assert commands[2][:3] == ("hset", "wtp_workers", "w")
    assert json.loads(commands[2][3]) == {"organization_id": 7, "last_seen": 360001}


@pytest.mark.parametrize(
    "error",
    [
        RedisError("down"),
        RedisClusterException("no node"),
        OSError("down"),
        NotImplementedError("no raw client"),
        AttributeError("no raw client"),
    ],
)
def test_an_unavailable_redis_requeues_the_newest_buckets(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    fake = FakeRedis(error)
    recorder = _recorder(fake)
    now = {"value": 6000 * 60}
    monkeypatch.setattr(time, "time", lambda: now["value"])
    recorder.flush()
    for _ in range(MAX_BUFFERED_MINUTES + 5):
        recorder.record()
        recorder.flush()
        now["value"] += 60
    fake.results = None
    recorder.stop()

    written = [command[1] for command in fake.pipelines[-1].commands if command[0] == "hincrby"]
    assert written == [minute_key("w", minute) for minute in range(6005, 6015)]


def test_a_factory_without_a_client_is_reported_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    recorder = _recorder(None)
    recorder.record()
    recorder.flush()
    assert ThroughputReader(redis_factory=lambda: None).list_workers() == {}
    assert "Redis client is not configured" in caplog.text


def test_the_client_is_built_once() -> None:
    factory = Mock(return_value=FakeRedis())
    recorder = ThroughputRecorder("w", redis_factory=factory, enabled=True, flush_interval_secs=3600)
    recorder.flush()
    recorder.stop()
    factory.assert_called_once_with()


def test_a_disabled_recorder_is_inert() -> None:
    factory = Mock()
    recorder = ThroughputRecorder("idle", redis_factory=factory, enabled=False)
    recorder.record()
    recorder.flush()
    recorder.stop()
    factory.assert_not_called()


@pytest.mark.parametrize(
    ("value", "enabled"), [(None, True), ("TRUE", True), ("1", True), ("FALSE", False), ("0", False)]
)
def test_the_environment_switch_is_the_default(
    monkeypatch: pytest.MonkeyPatch, value: str | None, enabled: bool
) -> None:
    monkeypatch.delenv("WORKER_THROUGHPUT_ENABLED", raising=False)
    if value is not None:
        monkeypatch.setenv("WORKER_THROUGHPUT_ENABLED", value)
    recorder = ThroughputRecorder("w", redis_factory=FakeRedis)
    assert recorder.enabled is enabled
    recorder.stop()


def test_the_flush_thread_outlives_an_outage() -> None:
    fake = FakeRedis(RedisClusterException("no node"))
    recorder = _recorder(fake, flush_interval_secs=0.01)
    recorder.record()
    deadline = time.monotonic() + 2
    while len(fake.pipelines) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(fake.pipelines) >= 2
    fake.results = None
    recorder.stop()


def test_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WORKER_NAME", raising=False)
    assert resolve_worker_name("fallback") == "fallback"
    monkeypatch.setenv("WORKER_NAME", "injected")
    assert resolve_worker_name("fallback") == "injected"
    monkeypatch.setenv("HOSTNAME", "pod-9")
    assert ThroughputRecorder("w", redis_factory=FakeRedis, enabled=False).instance_id == "pod-9"


def test_list_workers_drops_stale_and_broken_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 10_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    client = Mock()
    client.hgetall.return_value = {
        b"fresh": json.dumps({"organization_id": 5, "last_seen": now - 60}).encode(),
        "stale": json.dumps({"organization_id": 6, "last_seen": now - RETENTION_MINUTES * 60 - 1}),
        b"broken": b"not-json",
    }
    assert list(ThroughputReader(redis_factory=lambda: client).list_workers()) == ["fresh"]
    client.hgetall.assert_called_once_with("wtp_workers")


def test_get_series_reads_in_chunks_and_decodes() -> None:
    fake = FakeRedis([{b"pod-1": b"3", "pod-2": "4"}, {}, {b"pod-1": b"1"}])
    series = ThroughputReader(redis_factory=lambda: fake).get_series("w", 100, 102)
    assert series == {100: {"pod-1": 3, "pod-2": 4}, 102: {"pod-1": 1}}
    assert fake.pipelines[0].commands == [("hgetall", f"wtp_w_{minute}") for minute in (100, 101, 102)]

    fake = FakeRedis([])
    ThroughputReader(redis_factory=lambda: fake).get_series("w", 0, 1000)
    assert [len(pipe.commands) for pipe in fake.pipelines] == [500, 500, 1]
