"""Per-worker throughput counters kept in Redis only; importable without Django. Needs the ``throughput`` extra.

Keys are ``wtp_{worker}_{minute}`` hashes of ``{instance: count}`` and a ``wtp_workers`` registry hash.
Services already write this layout, so it must not change.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from typing import Any, Final

from redis.exceptions import RedisClusterException, RedisError

from netix_backend.env import env_bool

__all__ = (
    "FLUSH_INTERVAL_SECS",
    "MAX_BUFFERED_MINUTES",
    "RETENTION_MINUTES",
    "THROUGHPUT_KEY_PREFIX",
    "WORKER_REGISTRY_KEY",
    "ThroughputReader",
    "ThroughputRecorder",
    "minute_key",
    "resolve_worker_name",
)

logger = logging.getLogger(__name__)

# RedisClusterException is not a RedisError; a django-redis backend with no raw client raises the last two.
_UNAVAILABLE_ERRORS = (RedisError, RedisClusterException, OSError, NotImplementedError, AttributeError)

THROUGHPUT_KEY_PREFIX: Final = "wtp_"
WORKER_REGISTRY_KEY: Final = "wtp_workers"
# 25h: a full 24h query window plus slack for clock skew and late flushes.
RETENTION_MINUTES: Final = 25 * 60
FLUSH_INTERVAL_SECS: Final = 5
# While Redis is failing only the newest buckets are kept, so memory stays bounded.
MAX_BUFFERED_MINUTES: Final = 10
_READER_PIPELINE_CHUNK = 500


def minute_key(worker_name: str, minute: int) -> str:
    return f"{THROUGHPUT_KEY_PREFIX}{worker_name}_{minute}"


def resolve_worker_name(default: str) -> str:
    """The WORKER_NAME the deployment injects, or *default* for a worker launched without one."""
    return os.environ.get("WORKER_NAME") or default


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


class _LazyRedis:
    def __init__(self, redis_factory: Callable[[], Any]) -> None:
        self._redis_factory = redis_factory
        self._redis: Any = None

    def _get_redis(self) -> Any:
        if self._redis is None:
            self._redis = self._redis_factory()
        if self._redis is None:
            raise RedisError("Redis client is not configured")
        return self._redis


class ThroughputRecorder(_LazyRedis):
    """Buffered per-minute counter for one worker process; a Redis outage never reaches the caller.

    ``redis_factory`` is called on first use. ``enabled=None`` reads ``WORKER_THROUGHPUT_ENABLED``, which
    is on unless set to a false spelling such as ``FALSE`` or ``0``.
    """

    def __init__(
        self,
        worker_name: str,
        *,
        redis_factory: Callable[[], Any],
        organization_id: int | None = None,
        instance_id: str | None = None,
        flush_interval_secs: float = FLUSH_INTERVAL_SECS,
        enabled: bool | None = None,
    ) -> None:
        super().__init__(redis_factory)
        self.worker_name = worker_name
        self.organization_id = organization_id
        self.instance_id = instance_id or os.environ.get("HOSTNAME") or socket.gethostname()
        self.flush_interval_secs = flush_interval_secs
        if enabled is None:
            enabled = env_bool("WORKER_THROUGHPUT_ENABLED", True)
        self.enabled = enabled
        self._pending: dict[int, int] = {}
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._flush_thread: threading.Thread | None = None
        if self.enabled:
            self._flush_thread = threading.Thread(
                target=self._flush_loop, name=f"throughput-flush-{worker_name}", daemon=True
            )
            self._flush_thread.start()

    def record(self, count: int = 1) -> None:
        """Count *count* processed items against the current minute; safe to call from any thread."""
        if not self.enabled or count <= 0:
            return
        minute = int(time.time() // 60)
        with self._lock:
            self._pending[minute] = self._pending.get(minute, 0) + count

    def flush(self) -> None:
        """Push buffered counts to Redis and refresh the registry entry."""
        if not self.enabled:
            return
        with self._lock:
            drained = self._pending
            self._pending = {}
        try:
            pipe = self._get_redis().pipeline(transaction=False)
            for minute, count in drained.items():
                key = minute_key(self.worker_name, minute)
                pipe.hincrby(key, self.instance_id, count)
                pipe.expire(key, RETENTION_MINUTES * 60)
            entry = {"organization_id": self.organization_id, "last_seen": int(time.time())}
            pipe.hset(WORKER_REGISTRY_KEY, self.worker_name, json.dumps(entry))
            pipe.execute()
        except _UNAVAILABLE_ERRORS as exc:
            logger.warning("Throughput flush failed for worker %s: %s", self.worker_name, exc)
            self._requeue(drained)

    def _requeue(self, drained: dict[int, int]) -> None:
        with self._lock:
            for minute, count in drained.items():
                self._pending[minute] = self._pending.get(minute, 0) + count
            for minute in sorted(self._pending)[:-MAX_BUFFERED_MINUTES]:
                del self._pending[minute]

    def _flush_loop(self) -> None:
        while not self._stop_event.wait(self.flush_interval_secs):
            self.flush()

    def stop(self) -> None:
        """Stop the flush thread and push what is left."""
        if self._flush_thread is None:
            return
        self._stop_event.set()
        self._flush_thread.join(timeout=self.flush_interval_secs + 1)
        self.flush()


class ThroughputReader(_LazyRedis):
    """Read side: the registered workers and their per-minute buckets."""

    def __init__(self, *, redis_factory: Callable[[], Any]) -> None:
        super().__init__(redis_factory)

    def list_workers(self) -> dict[str, dict[str, Any]]:
        """``{worker: {"organization_id": ..., "last_seen": ...}}`` within the retention window."""
        try:
            raw = self._get_redis().hgetall(WORKER_REGISTRY_KEY)
        except _UNAVAILABLE_ERRORS as exc:
            logger.warning("Could not read worker throughput registry: %s", exc)
            return {}
        cutoff = int(time.time()) - RETENTION_MINUTES * 60
        workers: dict[str, dict[str, Any]] = {}
        for name, payload in raw.items():
            try:
                meta = json.loads(payload)
            except (TypeError, ValueError):
                continue
            if int(meta.get("last_seen") or 0) < cutoff:
                continue
            workers[_text(name)] = meta
        return workers

    def get_series(self, worker_name: str, start_minute: int, end_minute: int) -> dict[int, dict[str, int]]:
        """``{minute: {instance: count}}`` for the closed range; unlike list_workers, errors propagate."""
        minutes = range(start_minute, end_minute + 1)
        series: dict[int, dict[str, int]] = {}
        client = self._get_redis()
        for offset in range(0, len(minutes), _READER_PIPELINE_CHUNK):
            chunk_end = offset + _READER_PIPELINE_CHUNK
            chunk = minutes[offset:chunk_end]
            pipe = client.pipeline(transaction=False)
            for minute in chunk:
                pipe.hgetall(minute_key(worker_name, minute))
            for minute, bucket in zip(chunk, pipe.execute(), strict=False):
                if bucket:
                    series[minute] = {_text(instance): int(count) for instance, count in bucket.items()}
        return series
