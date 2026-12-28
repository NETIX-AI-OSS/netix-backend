"""The worker-throughput endpoint and its serializers over netix_backend.throughput (``throughput`` extra)."""

# No ``from __future__ import annotations``: DRF and drf-spectacular read these classes at runtime.

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from typing import Any, ClassVar, Final

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from netix_backend.throughput import RETENTION_MINUTES, ThroughputReader

__all__ = (
    "DEFAULT_WINDOW_MINUTES",
    "MAX_WINDOW_MINUTES",
    "ThroughputWording",
    "WorkerThroughputBaseView",
    "build_worker_throughput_view",
    "worker_throughput_serializer",
)

DEFAULT_WINDOW_MINUTES: Final = 60
# Inside the Redis retention, so every bucket asked for can still exist.
MAX_WINDOW_MINUTES: Final = 24 * 60


@dataclass(frozen=True)
class ThroughputWording:
    """The OpenAPI text that differs between services; the rest is fixed."""

    summary: str = "Per-worker throughput (items processed per minute)"
    description: str = (
        "Returns, for each known worker, the number of items it processed per minute over the requested "
        f"window, aggregated across worker instances (pods).  Counters live only in Redis with a "
        f"{RETENTION_MINUTES // 60}h rolling retention.  Tenant callers see only their organization's "
        "workers; platform callers see all workers including platform-wide singletons."
    )
    worker: str = "Worker identifier."
    organization_id: str = "Organization the worker serves, or null for platform-wide workers."
    total: str = "Total items processed in the requested window."
    per_minute_avg: str = "Average items per minute over the requested window."
    minute_count: str = "Items processed by all instances of the worker in this minute."


# The class names and docstrings below are the published OpenAPI component names and descriptions.
@cache
def worker_throughput_serializer(wording: ThroughputWording) -> type[serializers.Serializer[Any]]:
    """The response serializer carrying *wording*; one class per wording, so a schema never sees two."""

    class WorkerThroughputMinuteSerializer(serializers.Serializer):  # pylint: disable=abstract-method
        """One minute bucket of a worker's throughput series."""

        minute = serializers.DateTimeField(help_text="Start of the minute bucket (UTC, minute resolution).")
        count = serializers.IntegerField(help_text=wording.minute_count)

    class WorkerThroughputEntrySerializer(serializers.Serializer):  # pylint: disable=abstract-method
        """Throughput summary for one worker over the requested window."""

        worker = serializers.CharField(help_text=wording.worker)
        organization_id = serializers.IntegerField(allow_null=True, help_text=wording.organization_id)
        last_seen = serializers.DateTimeField(
            allow_null=True, help_text="Last time the worker flushed metrics to Redis (UTC)."
        )
        total = serializers.IntegerField(help_text=wording.total)
        per_minute_avg = serializers.FloatField(help_text=wording.per_minute_avg)
        instances = serializers.DictField(
            child=serializers.IntegerField(),
            help_text="Window totals broken down by worker instance (pod hostname).",
        )
        series = WorkerThroughputMinuteSerializer(
            many=True, help_text="Zero-filled per-minute series covering the requested window."
        )

    class WorkerThroughputResponseSerializer(serializers.Serializer):  # pylint: disable=abstract-method
        """Response body for GET /worker-throughput/."""

        window_minutes = serializers.IntegerField(help_text="Length of the reported window in minutes.")
        generated_at = serializers.DateTimeField(help_text="Server time the report was generated (UTC).")
        workers = WorkerThroughputEntrySerializer(many=True, help_text="Per-worker throughput, sorted by worker name.")

    return WorkerThroughputResponseSerializer


def _iso(epoch_seconds: float) -> str:
    return datetime.fromtimestamp(epoch_seconds, tz=UTC).isoformat()


# Bound by build_worker_throughput_view(), which adds the schema. No docstring: it would be published.
class WorkerThroughputBaseView(APIView):
    reader: ClassVar[ThroughputReader]
    response_serializer: ClassVar[type[serializers.Serializer[Any]]]

    def organization_id(self, request: Request) -> int:
        """The caller's organization, 0 for the platform; a caller without one is refused, not shown all."""
        envoy = getattr(request, "envoy", None)
        caller = envoy.get("organization") if isinstance(envoy, dict) else None
        try:
            return int(caller)  # type: ignore[arg-type]
        except (TypeError, ValueError) as error:
            raise PermissionDenied("The authenticated organization is invalid.") from error

    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        try:
            window = int(request.query_params.get("minutes", DEFAULT_WINDOW_MINUTES))
        except (TypeError, ValueError):
            return Response({"message": "'minutes' must be an integer."}, status=status.HTTP_400_BAD_REQUEST)
        if not 1 <= window <= MAX_WINDOW_MINUTES:
            return Response(
                {"message": f"'minutes' must be between 1 and {MAX_WINDOW_MINUTES}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        organization_id = self.organization_id(request)
        worker_filter = request.query_params.get("worker")
        end_minute = int(time.time()) // 60
        start_minute = end_minute - window + 1

        workers = self.reader.list_workers()
        if worker_filter is not None:
            workers = {name: meta for name, meta in workers.items() if name == worker_filter}
        if organization_id != 0:
            workers = {name: meta for name, meta in workers.items() if meta.get("organization_id") == organization_id}

        serializer = self.response_serializer(
            data={
                "window_minutes": window,
                "generated_at": datetime.now(tz=UTC).isoformat(),
                "workers": [
                    self._build_entry(name, meta, start_minute, end_minute) for name, meta in sorted(workers.items())
                ],
            }
        )
        serializer.is_valid(raise_exception=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def _build_entry(self, name: str, meta: dict[str, Any], start_minute: int, end_minute: int) -> dict[str, Any]:
        buckets = self.reader.get_series(name, start_minute, end_minute)
        instances: dict[str, int] = {}
        series = []
        for minute in range(start_minute, end_minute + 1):
            bucket = buckets.get(minute, {})
            for instance, count in bucket.items():
                instances[instance] = instances.get(instance, 0) + count
            series.append({"minute": _iso(minute * 60), "count": sum(bucket.values())})
        total = sum(instances.values())
        last_seen = meta.get("last_seen")
        return {
            "worker": name,
            "organization_id": meta.get("organization_id"),
            "last_seen": _iso(last_seen) if last_seen else None,
            "total": total,
            "per_minute_avg": round(total / (end_minute - start_minute + 1), 2),
            "instances": instances,
            "series": series,
        }


def build_worker_throughput_view(
    reader: ThroughputReader,
    *,
    wording: ThroughputWording = ThroughputWording(),
    permission_classes: Sequence[Any] | None = None,
) -> type[WorkerThroughputBaseView]:
    """``GET /worker-throughput/`` over *reader*; ``permission_classes=None`` keeps the DRF settings' default."""
    response_serializer = worker_throughput_serializer(wording)
    attributes: dict[str, Any] = {"reader": reader, "response_serializer": response_serializer}
    if permission_classes is not None:
        attributes["permission_classes"] = tuple(permission_classes)
    view = type("WorkerThroughputView", (WorkerThroughputBaseView,), attributes)

    schema = extend_schema(
        operation_id="worker_throughput_list",
        summary=wording.summary,
        description=wording.description,
        parameters=[
            OpenApiParameter(
                name="minutes",
                type=int,
                required=False,
                description=f"Window length in minutes (default {DEFAULT_WINDOW_MINUTES}, max {MAX_WINDOW_MINUTES}).",
            ),
            OpenApiParameter(
                name="worker", type=str, required=False, description="Return only the worker with this exact name."
            ),
        ],
        responses={status.HTTP_200_OK: response_serializer},
        tags=["worker-throughput"],
    )

    def get(self: WorkerThroughputBaseView, request: Request, *args: Any, **kwargs: Any) -> Response:
        return WorkerThroughputBaseView.get(self, request, *args, **kwargs)

    # A function of this view's own, so one view's schema is never written onto another's.
    view.get = schema(get)  # type: ignore[attr-defined]
    return view
