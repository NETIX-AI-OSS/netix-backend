# netix-backend

Shared Django/DRF base layer for NETIX backend services: soft-delete models, tenant-scoped
viewsets, the `{"status_code": ..., "messages": ...}` error envelope, limit/offset pagination,
HTTP retry transports, a generated-client factory, static-service uploads, and env parsing.

One package, one version. Import only what you need, an unused subpackage costs nothing.

## Install

```toml
# pyproject.toml
dependencies = [
    "netix-backend @ git+https://github.com/NETIX-AI-OSS/netix-backend.git@v4.0.0",
]
```

Extras: `[spectacular]` (OpenAPI schema helpers), `[async]` (adrf viewsets), `[excel]` (xlsx export),
`[otel]` (OpenTelemetry bootstrap), `[pydantic]` (serializer read path), `[throughput]` (worker counters and their
endpoint).

## Layout

| Module | Contents |
|---|---|
| `netix_backend.env` | `env_bool`, `env_bool_strict`, `env_str`, `env_int`, `env_float`, `env_list`, `env_first`, `service_authorization`, importable without Django configured |
| `netix_backend.http` | `RetryTransport` / `AsyncRetryTransport` / `RetryTransportWrapper`, `build_client`, `request_with_retry` / `post_with_retry`, `static_upload` / `static_fetch`, healthz helpers, importable without Django configured |
| `netix_backend.asgi` | `RequestTimeoutMiddleware`, `LifespanWrapper` / `wrap`, `ServiceRegistrationASGI` / `ServiceRegistrationWSGI` / `trigger_service_registration`, `cors_headers`, `error_messages`, importable without Django configured |
| `netix_backend.discovery` | `service_url(name, fallback_env)`, `discovered_urls()`, `frontend_origins()`, `reset_discovery_cache()`, peer base URLs from update-service's live registry, importable without Django configured |
| `netix_backend.asgi.testing` | `RequestTimeoutContract` (subclass it), `slow_app`, `drive`, `ServerCycle`, `HangUpCycle`, `django_scope`, `slow_view`, the opt-in assertions |
| `netix_backend.throughput` | `ThroughputRecorder`, `ThroughputReader`, `resolve_worker_name()`, `minute_key()`, per-worker counters in Redis, importable without Django configured (requires the `throughput` extra) |
| `netix_backend.observability.otel` | `configure()`, `is_configured()`, `reset_for_tests()`, OTel bootstrap, importable without the SDK (needs the `otel` extra to actually trace) |
| `netix_backend.observability.otel_middleware` | `AsyncDjangoMiddleware`, OTel's Django middleware made async-capable; `configure()` installs it, needs the `otel` extra |
| `netix_backend.observability.logging` | `logging_config()` dictConfig factory, `CONSOLE_FORMAT`, `TRACE_ID_FIELDS`, `TRACE_ID_DEFAULTS`, `ContextFormatter`, `log_context` |
| `netix_backend.observability.sentry_filters` | `chain`, `drop_cancelled_errors`, `drop_client_errors`, `group_log_events_by_template`, `drop_matching_signatures`, `fingerprint_matching_signatures`, `fingerprint_db_infra_errors`, `fingerprint_db_statement_timeouts`, `fingerprint_asgi_executor_teardown`, `drop_asgi_executor_teardown`, `IGNORED_TELEMETRY_LOGGERS`, `DB_CONNECT_SIGNATURES` / `DB_READONLY_SIGNATURES` / `DB_STATEMENT_TIMEOUT_SIGNATURES` / `ASGI_EXECUTOR_TEARDOWN_SIGNATURES` |
| `netix_backend.cloning` | `TEMPLATE_ORG_ID`, `ORG_KEY_PREFIX`, `PROVENANCE_FIELDS`, `org_prefix`, `base_key`, `org_key`, `key_owner`, `is_org_key`, importable without Django configured |
| `netix_backend.database` | `postgres_database()`, `replica_of()`, `FromEnv`, `OMIT` / `REQUIRED`, DATABASES factories, importable without Django configured (alias: `netix_backend.django.database`) |
| `netix_backend.observability.sentry` | `configure_sentry()`, the shared `sentry_sdk.init` wrapper; `sentry_sdk` imported lazily, `environment` always explicit; `is_interactive_shell()`, `INTERACTIVE_SHELL_COMMANDS`, `BARE_INTERPRETER_ARGV0` |
| `netix_backend.django.org_scope` | `SuperuserOrgScopeMixin`, runtime `?organization=<id>` cross-org scoping for superusers, schema-free |
| `netix_backend.django.org_scope_schema` | the four OpenAPI advertising helpers (`..._parameter`, `..._schema`, `..._autoschema`, `..._parameter_dict`), `description` always required |
| `netix_backend.django.test_settings` | `apply_test_env()`, `load_base_settings()`, `test_overrides()`, `EnvoySpec`, the two-phase test-settings bootstrap |
| `prospector_profile_netix` | the shared prospector profile: `inherits: [netix]` (or `[netix:django]`) in a repo's prospector.yaml |
| `netix_backend.django.models` | `BaseModel`, `NamedBaseModel`, `SluggedNamedBaseModel`, `CompactNamedBaseModel`, `BaseManager`, `CloneProvenanceMixin`, `organization_scoped()` |
| `netix_backend.django.change_history` | `ChangeHistoryModel`, `ChangeActor`, `ChangeHistoryActorMiddleware`, `actor_context` / `get_actor` / `set_actor` / `reset_actor`, `reason_context` / `reason_from_query` / `normalize_reason`, `history_requested`, `json_safe`, the `SOURCE_*` constants, the on-row audit trail, runtime only |
| `netix_backend.django.change_history_schema` | `HISTORY_PARAMETER`, `history_parameter()`, `HISTORY_DESCRIPTION`, `REASON_PARAMETER`, `reason_parameter()`, `REASON_DESCRIPTION` (requires the `spectacular` extra) |
| `netix_backend.django.db_resilience` | `is_transient_db_error()`, `TRANSIENT_DB_ERRORS`, `close_stale_connections()`, for worker loops |
| `netix_backend.django.pydantic_bridge` | `PydanticReadMixin`, `PydanticListSerializer`, `describe()`, pydantic read path for DRF serializers (requires the `pydantic` extra) |
| `netix_backend.django.throughput` | `build_worker_throughput_view()`, `ThroughputWording`, `worker_throughput_serializer()` (requires the `throughput` extra) |
| `netix_backend.django.views` | `BaseViewSet` and its mixins (scoping, tenant write pinning, atomic writes, soft delete, permissions); `include_deleted_schema()` needs the `spectacular` extra |
| `netix_backend.django.views_aio` | `AsyncBaseViewSet` (requires the `async` extra) |
| `netix_backend.django.exceptions` | `custom_exception_handler`, `consistent_messages()`, the opt-in `NETIX_ERRORS_DB_UNAVAILABLE_503` setting |
| `netix_backend.django.pagination` | `limit_offset_pagination()` factory, `BaseLimitOffsetPagination`, `BigLimitOffsetPagination` |
| `netix_backend.django.serializers` | `BASE_FIELDS`, `NAMED_BASE_FIELDS`, `NamedBaseSerializer`, `ChangeHistorySerializerMixin`, `ChangeHistoryEntrySerializer`, `ChangeHistoryChangeSerializer` |
| `netix_backend.django.filters` | `CharArrayFilter`, `CharInFilter`, `NumberInFilter`, `IntArrayFilter`, `NumberArrayFilter`, `BASE_FILTERS` (requires the `spectacular` extra) |
| `netix_backend.django.schema` | `AsyncActionAutoSchema`, `XlsxExportAutoSchema`, `XLSX_BINARY_RESPONSE`, `aggregation_query_parameters()` (requires the `spectacular` extra) |
| `netix_backend.django.excel` | envoy-free, list-only export core: style presets, `ExcelExportViewSet`, `DocumentedExcelViewSet` (requires the `excel` extra) |
| `netix_backend.django.excel_envoy` | `ScopedExcelViewSet` (= `BaseExcelViewSet`), scoping on top of the excel core |
| `netix_backend.django.excel_aio` | `AsyncExcelViewSet` (requires the `excel` and `async` extras) |
| `netix_backend.django.db_timeout` | `install()` / `statement_timeout_ms()`, per-connection Postgres `statement_timeout` |
| `netix_backend.django.cache` | `redis_caches()`, `cache_ttls()`, the Redis/Sentinel `CACHES` block and the TTL names |
| `netix_backend.django.cache_serializer` | `CacheSerializer` (named by `cache.CACHE_SERIALIZER`), `CACHE_FORMAT_VERSION`, `UncacheableValueError`, `UndecodableValueError`: the pickle-free cache wire format |
| `netix_backend.django.cache_client` | `DefaultClient`, `SentinelClient`: `django_redis` clients that treat an unreadable entry as a miss |
| `netix_backend.django.cache_upgrade` | `python -m netix_backend.django.cache_upgrade PREFIX...`: copies old-format sessions and similar state to the current key version |
| `netix_backend.django.org_bootstrap` | `build_org_bootstrap_view()`, `CloneError`, the `ClonePrimitives` / `TeardownPrimitives` protocols |
| `netix_backend.django.testing` | `unscoped_envoy` / `explicit_envoy_identity` / `netix_envoy_identity` / `no_unmocked_http` fixtures, `envoy_api_client()`, `block_http()`, `swap_auth_middleware()`, `platform_test_identity()`, `assert_timeout_invariant()`, `ErrorEnvelopeContract` (subclass it), the two test middlewares (`NETIX_TEST_ENVOY_HEADER_GUARD`) |

`BaseViewSet` scopes reads through `model_queryset` (or an explicit `_get_queryset_filter()` call in a
`get_queryset` override). A plain DRF `queryset = …` attribute is handed back unscoped, exactly as in the
services today, declare `model_queryset` to get organization scoping.

Behavioral knobs default to what the fleet ships today; behavior changes are opt-in per service.
See `CHANGELOG.md` for migration notes per release.

`custom_exception_handler` always answers `{"status_code": number, "messages": string[]}`
for validation, authentication, permission and missing-resource errors. Nested validation errors
include their field path, such as `"members[0].email: bad address"`; when the body itself is a list, the
path starts at the row, such as `"[1].email: bad address"`. Set `NETIX_ERRORS_DB_UNAVAILABLE_503 = True`
to answer an unhandled database error with a 503 in the same shape; by default it propagates.
`RequestTimeoutMiddleware` answers outside DRF, and there `messages` is a single string.

## ASGI entrypoints

```python
# app/asgi.py
from netix_backend.asgi import LifespanWrapper, RequestTimeoutMiddleware, ServiceRegistrationASGI

application = get_asgi_application()
if settings.DEBUG or os.environ.get("DJANGO_SERVE_STATIC", "TRUE") == "TRUE":
    application = ASGIStaticFilesHandler(application)

# Lifespan outermost: ASGIStaticFilesHandler hands every non-http scope straight to ASGIHandler.
# Ceiling outside the Django handler: an entry in MIDDLEWARE stalls the event loop instead of protecting it.
application = LifespanWrapper(ServiceRegistrationASGI(RequestTimeoutMiddleware(application)))
```

`LifespanWrapper` answers the lifespan handshake and refuses every websocket upgrade with
`websocket.close` code 1008 (HTTP 403 to the client), since Django's `ASGIHandler` raises on websocket
scopes. A service that serves websockets uses `wrap()` instead, which answers lifespan and forwards
websockets untouched.

The ceiling reads `REQUEST_TIMEOUT_SECONDS` (default 120) and `MAX_ABANDONED_REQUESTS` (default 50)
at import, and resolves them per instance in `__init__`, so both stay patchable in tests. Only
`GET` / `HEAD` / `OPTIONS` are capped by default, a 504 is retryable, so answering one mid-write
turns one write into two. Pass `safe_methods=None` to cap every method, `frozenset()` to cap none.
Registration is env-driven (`SERVICE_REGISTRATION_ENABLED`, `SERVICE_NAME`, …,
`UPDATE_SERVICE_REGISTRATION_URL`, `SERVICE_REGISTRATION_TOKEN`) and starts once per process. After it,
a daemon heartbeat thread re-sends the registration every `SERVICE_REGISTRATION_HEARTBEAT_SECONDS` (default 60,
`0` disables) so update-service keeps the entry live; it drops an entry 24h after its last heartbeat.

## Service discovery

```python
from netix_backend.discovery import service_url
from netix_backend.http import build_client

tag_url = service_url("tag-service", "TAG_SVC_URL")  # registry name, then the legacy env variable
client = build_client(AssetClient, service="ASSET", registry_name="asset-service")
```

`service_url` reads update-service's `GET /api/registry/discovery/` (the registration URL's sibling,
same token, filtered by `SERVICE_REGISTRATION_ENVIRONMENT`). Only the first lookup in a process blocks;
after that the answer is refreshed every 60s on a background thread and kept through an update-service
outage. `frontend_origins()` returns the public origins of the registered frontends, for CORS and CSRF. A registry override wins over a registration;
an unknown name falls back to the env variable. `build_client` with `registry_name` keys its cache on
the resolved URL, so a moved or overridden service gets a fresh client without a restart.
`build_static_client` always tries `static-service` first.

Guard the ceiling with the shared contract suite:

```python
# service/tests/test_request_timeout.py
from django.urls import path
from netix_backend.asgi.testing import RequestTimeoutContract, slow_view

urlpatterns = [path("slow/", slow_view)]


class TestRequestTimeout(RequestTimeoutContract):
    urlconf = __name__  # opt in to the event-loop check
    forbid_middleware_entry = True  # opt in to "no timeout entry in settings.MIDDLEWARE"
    db_statement_timeout_ms = db_timeout.DB_STATEMENT_TIMEOUT_MS  # only where db_timeout is adopted
```

## Observability

Extras: `[otel]` (the seven `opentelemetry-*` packages). `netix_backend.observability` imports
cleanly without Django configured and without OpenTelemetry or `sentry_sdk` installed: outside
`otel_middleware` every `opentelemetry` import is function-local, and `sentry_sdk` is imported only
inside `configure_sentry()`. The filters are plain functions over the event/hint dicts.

```python
# manage.py and app/asgi.py, before django.setup()
from netix_backend.observability.otel import configure

configure("my-service")
```

```python
# app/settings.py
from netix_backend.observability.logging import ContextFormatter, logging_config
from netix_backend.observability.sentry_filters import (
    chain,
    drop_cancelled_errors,
    drop_matching_signatures,
    group_log_events_by_template,
)

LOGGING = logging_config(
    root_level=os.getenv("DJANGO_LOG_LEVEL", "WARN"),
    loggers={"django": os.getenv("DJANGO_LOG_LEVEL", "INFO"), "django.template": "INFO"},
    formatter_class=ContextFormatter,  # opt-in; omit for a plain logging.Formatter
)

_TRANSIENT_INFRA_SIGNATURES = ("No master found for",)  # keep service-specific lists local
before_send = chain(
    drop_cancelled_errors,
    drop_matching_signatures(_TRANSIENT_INFRA_SIGNATURES),
    group_log_events_by_template,
)
```

`configure()` is idempotent and env-driven: it no-ops unless a collector endpoint is
configured, honours `OTEL_SDK_DISABLED`, and lets `OTEL_SERVICE_NAME` from the ConfigMap win
over the code argument. Call it from both `manage.py` and `app/asgi.py`, post-fork, the
`BatchSpanProcessor` export thread must be created in the worker. Tests reset the process
latch with `reset_for_tests()`, never `importlib.reload`.

`configure()` swaps OpenTelemetry's own Django middleware for `AsyncDjangoMiddleware`. Upstream's
is sync-only, so Django ran it on a worker thread and bridged everything below it back onto the
event loop with `async_to_sync`, a sync island at the top of every async chain. A request
cancelled mid-island (a probe timing out) is how user-management-auth wedged on 2026-08-23 and
2026-10-15. The subclass keeps upstream's sync path for WSGI and `manage.py`, awaits the chain
directly under ASGI, and closes the span as `499` when a hang-up cancels the request. Any other
sync-only middleware still builds an island; `HangUpCycle` in `netix_backend.asgi.testing` drives
the hang-up a service's own stack should survive.

`logging_config()` keeps the `defaults={"otelTraceID": "0", "otelSpanID": "0"}` that stops the
formatter raising on every record when tracing is off; without it Loki loses the line entirely
and cannot join to Tempo.

## Shared helpers for workers and tests

```python
# tests/test_error_envelope.py: sends real DRF requests through the service's settings.
class TestErrorEnvelope(ErrorEnvelopeContract):
    database_errors_answer_503 = True  # only with NETIX_ERRORS_DB_UNAVAILABLE_503


# A worker loop.
try:
    close_stale_connections()
    poll()
except TRANSIENT_DB_ERRORS as exc:
    if not is_transient_db_error(exc):
        raise
    close_stale_connections(force=True)

# Throughput: pass the client in, as a factory that is called on first use.
recorder = ThroughputRecorder(resolve_worker_name("ingest"), redis_factory=get_client)
view = build_worker_throughput_view(ThroughputReader(redis_factory=get_client))
```

A test settings module that replaces `REST_FRAMEWORK["EXCEPTION_HANDLER"]` returns production's value from
`ErrorEnvelopeContract.rest_framework_settings()`.

## Statement timeout

```python
# app/settings.py: first thing, before DATABASES
from netix_backend.django import db_timeout

DB_STATEMENT_TIMEOUT_MS = db_timeout.statement_timeout_ms()
db_timeout.install()  # or from your AppConfig.ready()
```

`statement_timeout_ms()` reads `DB_STATEMENT_TIMEOUT_MS` (default 30000) at call time, and returns
`0` while `sys.argv[1]` is a migration command. Every new Postgres connection is `SET` explicitly,
including to 0, because PgBouncer leaks a prior client's ceiling onto a pooled connection. Keep
`REQUEST_TIMEOUT_SECONDS > DB_STATEMENT_TIMEOUT_MS / 1000`; assert it with
`netix_backend.django.testing.assert_timeout_invariant()`.

## Cache settings

```python
# app/settings.py
from netix_backend.django.cache import cache_ttls, redis_caches

_redis = redis_caches(ignore_exceptions=env_bool("REDIS_IGNORE_EXCEPTIONS"))
CACHES = _redis.caches
SENTINELS = _redis.sentinels
DJANGO_REDIS_CONNECTION_FACTORY = _redis.connection_factory
DJANGO_REDIS_IGNORE_EXCEPTIONS = _redis.ignore_exceptions
DJANGO_REDIS_LOG_IGNORED_EXCEPTIONS = _redis.log_ignored_exceptions
DJANGO_REDIS_LOGGER = _redis.logger_name

_ttls = cache_ttls(long_ttl_factor=24)
CACHE_TTL, CACHE_LONG_TTL, CACHE_ENABLED = _ttls.ttl, _ttls.long_ttl, _ttls.enabled
```

Entries are tagged msgpack, never pickle: plain data, dates, `Decimal`, `UUID`, sets, tuples and the models of generated
`clients.*` packages. Cache ids or `.values()` rather than querysets. Set `REDIS_USERNAME` to sign in to Redis and
Sentinel as an ACL user.

Bind by name, never `globals().update(...)`. `strict=True` (the default) mirrors
`os.environ[...]`; `strict=False` mirrors the `env()`-with-defaults style.

## Test identity

```python
# app/settings_test.py
from netix_backend.django.testing import platform_test_identity, swap_auth_middleware

from . import settings as base_settings

NETIX_TEST_ENVOY_IDENTITY = platform_test_identity(permissions=["asset-map-write"])
NETIX_TEST_ENVOY_BEARER = "Bearer asset-service-test-platform"
MIDDLEWARE = swap_auth_middleware(base_settings.MIDDLEWARE)
```

`swap_auth_middleware()` defaults to `EnvoyTestAuthorizationMiddleware`, which injects the bearer and
resolves it at envoy-pyauth's `_resolve` seam; pass `EXPLICIT_MIDDLEWARE_PATH` for the variant that
assigns `request.envoy` directly. A request that already carries an `Authorization` header is
resolved for real, so permission-denial tests stay honest; subclass with `header_guard = False` to
keep the old unguarded behaviour.

## Cloned primitives

```python
from netix_backend.cloning import base_key, key_owner, org_key

org_key("fire_alarm", 5)  # "nc5_fire_alarm"
org_key("nc3_fire_alarm", 5)  # "nc5_fire_alarm", re-homing replaces, never nests
base_key("nc3_fire_alarm")  # "fire_alarm"
key_owner("fire_alarm")  # None
```

Display columns are never prefixed: a clone keeps its template's `display_name` byte-identical,
because that is the cross-service name contract.

## Databases

```python
# app/settings.py: no Django required at this point
from netix_backend.database import OMIT, FromEnv, postgres_database, replica_of

DATABASES = {"default": postgres_database(conn_max_age=0)}
DATABASES["read_replica"] = replica_of(
    DATABASES["default"],
    host=os.environ.get("POSTGRES_READ_REPLICA_HOST", "historian.platform"),
    port=os.environ.get("POSTGRES_READ_REPLICA_PORT", "5433"),
    test={"MIRROR": "default"},
)
```

`FromEnv("POSTGRES_HOST", "historian.platform")` reproduces `os.environ.get(...)` exactly, an
empty string stays an empty string, never the default. `OMIT` drops a key entirely. Since
v1.5.0 `prepare_threshold` defaults to `None`, so every alias carries
`OPTIONS = {"prepare_threshold": None}`, the setting pgbouncer's transaction pooling mode
requires. An alias that talks to Postgres directly opts out with `prepare_threshold=OMIT`,
which drops the key and, with no `connect_timeout` / `options` set, the whole `OPTIONS` dict.

## Sentry init

`configure_sentry()` disables Sentry's Redis integration to prevent Redis errors retaining an
unbounded span chain. This protection also applies to callers supplying other disabled
integrations or an empty list. Redis client tracing is owned by OpenTelemetry; Sentry error
reporting remains enabled. The Redis client package is not required to configure Sentry.

```python
# app/settings.py
from netix_backend.observability.sentry import configure_sentry

configure_sentry(
    enabled=SENTRY_ENABLED,
    dsn=os.environ["SENTRY_URL"],
    environment="main",
    before_send=chain(drop_cancelled_errors),
    ignore_loggers=IGNORED_TELEMETRY_LOGGERS,
)
```

`environment` has no default on purpose. `enabled` is computed by the caller, so gating
spellings stay per-repo. `sentry_sdk` is imported only when `enabled` is true.

Since v1.5.0 the call is also skipped when the process is an interactive shell, `manage.py
shell` / `shell_plus` / `dbshell`, and any bare-interpreter run (`python -c …`, the REPL, a
script on stdin). An operator's typo at a prompt is not a service fault, and it accounted for
86 of the fleet's 351 unresolved issues while the guard lived in only three repos. Nothing to
write at the call site; a service that genuinely wants shell tracebacks reported passes
`suppress_interactive_shell=False`, and the predicate is importable on its own:

```python
from netix_backend.observability.sentry import is_interactive_shell

SENTRY_ENABLED = os.environ.get("SENTRY_ENABLED") == "TRUE" and not is_interactive_shell()
```

## DB-infra fingerprints

```python
from netix_backend.observability.sentry_filters import chain, fingerprint_db_infra_errors

before_send = chain(drop_cancelled_errors, fingerprint_db_infra_errors)
```

One shared-Postgres restart used to mint ~15 separate GlitchTip issues across the fleet, one
per service, view and message variant. `fingerprint_db_infra_errors` pins every PgBouncer/libpq
connect failure to `("db-infra", "postgres-connection-failure")` and a post-failover standby
write to `("db-infra", "postgres-read-only-transaction")`, so the same outage arrives as one
issue per failure mode. Events are never dropped, and a fingerprint the event already carries
always wins.

`canceling statement due to statement timeout` is deliberately **not** in the default list: it
is as often one slow application query as it is infrastructure. A service whose
`statement_timeout` is short enough to be purely an infra circuit-breaker opts in with
`fingerprint_db_statement_timeouts`, which uses its own
`("db-infra", "postgres-statement-timeout")` fingerprint rather than merging into the
connection-failure issue.

## ASGI executor-teardown filter

```python
from netix_backend.observability.sentry_filters import (
    chain,
    drop_asgi_executor_teardown,
    drop_cancelled_errors,
    fingerprint_db_infra_errors,
    group_log_events_by_template,
)

before_send = chain(
    drop_cancelled_errors,
    fingerprint_db_infra_errors,
    drop_asgi_executor_teardown,
    group_log_events_by_template,  # last, or it claims the uvicorn log form first
)
```

When a client disconnects before a response exists, Django's ASGI handler still sends
`request_finished`, and its sync receivers hit an already-quit asgiref executor
(asgiref#526): `RuntimeError: CurrentThreadExecutor already quit or is broken`. It is harmless
per request, but it is reported twice, DjangoIntegration's capture and uvicorn's
"Exception in ASGI application" log, and fragments into a new issue per view and logger.
`fingerprint_asgi_executor_teardown` pins both shapes to
`("asgi-shutdown", "current-thread-executor-quit")`, the fingerprint `user-management` already
uses. It fingerprints rather than drops: the same text also covers a genuinely broken executor,
which the message alone cannot distinguish.

`drop_asgi_executor_teardown` drops instead, because a fingerprinted issue still reopens on every
release. It also drops the same hang-up seen from the view thread,
`ValueError: I/O operation on closed file.` raised from `django/http/request.py` while the view
reads a body the disconnect closed; the same error from any other frame is kept.

## Test settings

```python
# app/test_settings.py
from netix_backend.django.test_settings import EnvoySpec, apply_test_env, test_overrides

apply_test_env()

from . import settings as base_settings  # noqa: E402
from .settings import *  # noqa: E402,F401,F403

globals().update(
    test_overrides(
        base_settings,
        static_root=True,
        envoy=EnvoySpec(permissions=["asset-map-write"], username="asset-service-test-platform"),
    )
)
```

`apply_test_env(force=...)` assigns unconditionally (for keys where an inherited value is
harmful); `exclude=(...)` keeps a key unset (user-management's `DJANGO_SECRET`-derived MFA
keys depend on this).

## Superuser org scoping

```python
from netix_backend.django.org_scope import SuperuserOrgScopeMixin
from netix_backend.django.org_scope_schema import superuser_org_scope_parameter

SUPERUSER_ORG_PARAM = superuser_org_scope_parameter(description="...your contract prose...")


# One-line comment, no docstring: spectacular surfaces MRO docstrings into every operation.
class OrganizationConfigViewSet(SuperuserOrgScopeMixin, BaseViewSet):
    superuser_org_scope_model = OrganizationConfig
```

The mixin is runtime-only. OpenAPI advertising stays in the repo through one of the four
helpers, `description` is required, so the published contract text never moves silently.

## Change history

```python
# service/models.py: the mixin sits alongside the repo's own base
from netix_backend.django.change_history import ChangeHistoryModel
from netix_backend.django.models import BaseModel


class Attendance(BaseModel, ChangeHistoryModel):
    history_fields = ("status", "check_in_time", "remarks", "is_deleted")


# service/serializers.py
from netix_backend.django.serializers import ChangeHistorySerializerMixin


class AttendanceSerializer(ChangeHistorySerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = Attendance
        fields = base_fields("status", "remarks", "change_history", "change_reason")
```

Every save diffs `history_fields` against the values the row was loaded with and appends one
`created` / `updated` / `deleted` / `restored` entry to a `change_history` JSON column (capped at
`history_max_entries`, default 50). The field is serialized only for a request carrying
`?include_history=true`; advertise it with
`extend_schema(parameters=[HISTORY_PARAMETER])` from `change_history_schema`.

### Why the change was made

The mixin also accepts a write-only `change_reason` (capped at `MAX_REASON_LENGTH`), folded onto
the actor for that one save so it lands as `reason` on the entry the write produces. It is never a
model field, the mixin pops it before `validated_data` reaches the model. An explicit
`Meta.fields` list has to name it; `fields = "__all__"` picks it up on its own.

A delete carries no body, so its reason arrives as a query parameter instead:

```python
# the viewset, where the actor is bound anyway
reason = reason_from_query(request) if request.method == "DELETE" else ""
set_actor(ChangeActor.from_user(request.user, source=SOURCE_API, reason=reason))


# and the advertising for it
@extend_schema_view(destroy=extend_schema(parameters=[REASON_PARAMETER]))
class AttendanceViewSet(BaseViewSet): ...
```

`reason` is written on every entry, empty when none was stated; entries recorded before the field
existed carry no key at all and are served as `null`.

Who the actor is stays the adopter's decision. `ChangeHistoryActorMiddleware` only *resets* the
binding around each request (sync and async); bind it from wherever the identity actually resolves:

```python
# a viewset, once DRF authentication has run
def initial(self, request, *args, **kwargs):
    super().initial(request, *args, **kwargs)
    self._token = set_actor(ChangeActor.from_user(request.user, source=SOURCE_API))


# or in the middleware, for a repo whose identity arrives on the request itself
class EnvoyActorMiddleware(ChangeHistoryActorMiddleware):
    def resolve_actor(self, request) -> ChangeActor | None:
        return ChangeActor(user_id=request.envoy["user_id"], source=SOURCE_API)
```

Non-request writes (sheet imports, commands, tasks) wrap instead:
`with actor_context(submitter, source=SOURCE_UPLOAD): ...`.

## Shared lint profile

```yaml
# prospector.yaml
inherits:
  - netix

ignore-paths:
  - service/migrations
```

The profile ships inside this wheel as `prospector_profile_netix`. The pin bump that first
delivers it and the `inherits:` switch must land in the same commit.

## Development

```bash
uv sync --all-groups --all-extras
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy netix_backend
uv run prospector --without-tool pylint --max-line-length 120
```

Releases are 3-component tags (`vX.Y.Z`) matching `[project].version`; tags are
immutable via repo ruleset. Consumers are kept current by `netix deps check` in the
NETIX-AI/monorepo workspace tooling.
