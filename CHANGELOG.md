# Changelog

## v4.1.3: 2027-01-02

This version needs Python 3.15. Runtime code, public names and dependency floors are unchanged. There is no v4.1.2
release: its tag was pushed before the version changed, so nothing was published.

### Changed

- **The minimum supported Python is 3.15** (was 3.14), and CI tests only that version.
- The release build runs on Python 3.15, and the release workflow uses `softprops/action-gh-release` v3.1.1.

### Consumer follow-ups

- Set `requires-python` to `>=3.15` before moving the pin: with a lower minimum, `uv lock` cannot resolve this version.
- A service that still runs Python 3.14 stays on v4.1.1.

## v4.1.1: 2026-12-30

Test helper only: runtime code, public names and dependency floors are unchanged.

### Changed

- **`asgi.testing.RequestTimeoutContract`** runs about four times faster: `SLOW_VIEW_SECONDS` is 0.25 s (was 1 s), the
  other delays are shorter, and the per-method checks run together. The stalled event loop limit stays at half of
  `SLOW_VIEW_SECONDS`, so it is now 0.125 s.

### Consumer follow-ups

- A subclass that overrides a contract method only to shorten its delays can drop the override.

## v4.1.0: 2026-12-28

Additive: pieces that services have carried as their own copies. No existing name, default or dependency floor changes.

### Added

- **`django.testing.ErrorEnvelopeContract`**: subclass it to check the error envelope through the service's own DRF
  settings, including the opt-in database 503 and that unhandled errors still reach Django.
- **`django.pydantic_bridge`**, with the new `pydantic` extra: `PydanticReadMixin` dumps serializer reads through
  pydantic and leaves whatever it cannot reproduce on DRF.
- **`django.db_resilience`**: `is_transient_db_error()`, `TRANSIENT_DB_ERRORS`, `close_stale_connections()`.
  `match_read_only_message=True` also retries an `InternalError` that only says "read-only transaction".
- **`throughput` and `django.throughput`**, with the new `throughput` extra: the Redis recorder and reader (key format
  `wtp_{worker}_{minute}` and `wtp_workers`), and `build_worker_throughput_view()` with its serializers.
- **`django.schema.aggregation_query_parameters()`**.

### Consumer follow-ups

A local copy can differ from the shared version. Check these before deleting it.

- Pydantic bridge: `CharField` and string choices are converted with `str()`; a subclass that overrides
  `to_representation` is serialized row by row; two fields may share one source; the field set is per request; a `None`
  attribute or list item is `null`; an attribute the instance lacks gets DRF's default, omission or error, not `null`; a
  method `source` is called; datetimes, naive ones included, follow the current timezone; integers, booleans, choices
  and times are converted by DRF's own field, so loosely typed values no longer fail; `JSONField`, `ReadOnlyField`,
  `DictField`, fields with non-default output options and field subclasses that override `to_representation` stay on
  DRF; `Meta.list_serializer_class` is used; `many=True` accepts `allow_empty`, `max_length` and `min_length`.
- Throughput: the client is a `redis_factory`; a service that switches it from a Django setting passes `enabled=`;
  `WORKER_THROUGHPUT_ENABLED` is read with `env_bool`, so `1` and `yes` now mean on and only false spellings turn it
  off. The endpoint answers 403 to a caller with no resolved organization, where a copy could list every worker. Pass
  `wording=ThroughputWording(...)` to keep a published schema unchanged.

## v4.0.0: 2026-12-26

### Changed (breaking)

- **`custom_exception_handler` always answers `{"status_code": number, "messages": string[]}`.** This is the shape
  `NETIX_ERRORS_CONSISTENT_ENVELOPE = True` already gave. The library default was `False`, so the wire shape changes for
  a consumer that never set the flag: `messages` was a stringified Python list for validation errors and 404, and a bare
  string for other errors. It is now a JSON array for every error the handler answers, and a nested validation error
  carries its field path, such as `"members[0].email: bad address"`. The replies of `RequestTimeoutMiddleware` do not
  pass through the handler and are unchanged: `messages` is a single string there.
- **List positions in a message are always written `[index]`.** This changes messages for a consumer that already set
  `NETIX_ERRORS_CONSISTENT_ENVELOPE = True`. A `many=True` body gives `"[1].email: bad address"`; it was
  `"1.email: ..."`, or `"email: ..."` with no row when DRF reports errors as a list. A `ListField` item gives
  `"tags[0]: ..."`; it was `"tags.0: ..."`. A plain list of messages, such as `ValidationError(["a", "b"])`, gets no
  index.
- **`NETIX_ERRORS_DB_UNAVAILABLE_503` still defaults to `False`**; its 503 body is now an array as well.
- **Soft delete no longer answers an empty 404.** `SoftDeleteMixin.destroy` and `AsyncSoftDeleteMixin.adestroy` let
  `Http404` reach the exception handler, so a missing or already deleted row gets the envelope.
- **Excel exports are list-only.** `ExcelExportViewSet`, `DocumentedExcelViewSet`, `ScopedExcelViewSet`
  (`BaseExcelViewSet`) and `AsyncExcelViewSet` no longer provide `retrieve` / `aretrieve`, so no `/{id}/` route is
  registered. The list route is unchanged.
- **The `envoy-pyauth` floor is `>=4.0.0`** (was `>=2.0.0`). From 4.0.0 a safe method on a viewset with a
  `permission_module` needs `<module>-view`; older versions leave those reads open, so `EnvoyPermissionMixin` no longer
  accepts them. `include_shared` is passed straight through when it is set, and still left out when it is `None`.
- **Tenant reads no longer include organization 0 for a consumer coming from `envoy-pyauth` 2.0.0.** That version added
  organization 0's shared rows to every scoped queryset; since 3.0.0 a tenant sees only its own rows unless the call
  passes `include_shared=True`. The new floor rules 2.0.0 out. Nothing changes for a consumer already on 3.0.0 or later.

### Removed

| Removed | Use instead |
|---|---|
| `exceptions.flatten_template`, `flatten_keyed`, `flatten_first_error`, `flatten_nested`, `flatten_sequence`, `first_error`, `FLATTENERS`, `Flattener`, `DEFAULT_FLATTENER`, `resolve_flattener`, `build_messages`, `render_messages` | `exceptions.consistent_messages(exc)` |
| Settings `NETIX_ERRORS_CONSISTENT_ENVELOPE`, `NETIX_ERRORS_FLATTENER`, `NETIX_ERRORS_STRINGIFIED`, `NETIX_ERRORS_HTTP404_AS_LIST`, `NETIX_ERRORS_NON_VALIDATION_AS_LIST` | nothing; they are ignored, not an error |
| `http.bind_django_settings`, `http.unbind_django_settings` (also in `http.retry`) | the `NETIX_HTTP_RETRIES` and `NETIX_HTTP_RETRY_BACKOFF` environment variables |
| `http.healthz_view` (also in `http.health`) | `http.healthz_asgi`; under WSGI, a view returning `JsonResponse({"status": "ok"})` |
| `netix_backend.registration` | the same names from `netix_backend.asgi.registration` |
| `database.postgres_database(key_order=...)` | nothing; Django reads the alias by key |
| `views.IncludeDeletedMixin.include_deleted_live_first` | an `order_by("is_deleted", ...)` in the viewset |
| `filters.named_base_filters()` | `[*NAMED_BASE_FILTERS, ...]` |
| `testing.ClientResponse`, `client_response()`, the `client_response_factory` fixture | `types.SimpleNamespace` |
| The `envoy_client` fixture | `testing.envoy_api_client(monkeypatch, identity=...)` |
| The `envoy_request_factory` fixture | A DRF `APIRequestFactory`: pass `HTTP_AUTHORIZATION` when building the request, then set `request.envoy` on it. `testing.envoy_api_client` is not a drop-in replacement, because it sends the request and returns the response |
| The `clear_envoy_cache` fixture | `django.core.cache.cache.clear()` |
| `testing.SQLITE_MEMORY_DATABASES`, `testing.LOCMEM_CACHES` | `test_settings.test_overrides()` |

### Added

- **`env.env_list(name, default=(), *, required=False)`** reads a comma-separated variable: items are stripped, blanks are
  dropped and the result is always a fresh list. An unset or blank variable, or one holding only commas, gives the
  default, or raises `ConfigurationError` with `required=True`.

### Consumer follow-ups

- Before the bump, check that every client reads `messages` as a JSON array, and still accepts a string where the
  service runs `RequestTimeoutMiddleware`. For a consumer that already sets `NETIX_ERRORS_CONSISTENT_ENVELOPE = True`,
  only the list positions in messages change; check clients that match on the start of a message. Then delete the
  removed settings, any branch on the flag, and tests that override it to `False`.
- Remove `bind_django_settings()` before or together with the bump: the import fails at startup afterwards. Set
  `NETIX_HTTP_RETRIES` (and `NETIX_HTTP_RETRY_BACKOFF`) to the value the Django setting held, also in test settings that
  rely on `0` retries. Both steps work on v3.0.0 already.
- Delete `retrieve` / `aretrieve` overrides on Excel viewsets. An override that calls `super()` keeps its route
  registered and raises `AttributeError` on every request. Then regenerate the OpenAPI schema, which loses the
  `/{id}/` operation of each export, and the clients built from it.
- A consumer still on `envoy-pyauth` below 4.0.0 must first grant each `<module>-view` codename to the intended roles, or
  set `allow_ungated_safe_methods = True` on a viewset whose reads are meant to stay open.
- A consumer still on `envoy-pyauth` 2.0.0 must also check each scoped model for rows that exist only under
  organization 0: they disappear from tenant reads without an error. Copy them to the tenants, or pass
  `include_shared=True` where a view is meant to show them.
- A test double that replaces `EnvoyQueryFilter.get_queryset` or `filter_queryset` must accept `include_shared` when the
  code under test passes it.

## v3.0.0: 2026-12-23

### Changed (breaking)

- **`redis_caches()` stores entries as tagged msgpack instead of pickle** (`netix_backend.django.cache_serializer`).
  Reading an entry only builds data. Carried types: the JSON types, `datetime`/`date`/`time`/`timedelta`, `Decimal`,
  `UUID`, `tuple`, `set`, `frozenset`, `bytes`, and the attrs models, enums and `UNSET` of generated `clients.*`
  packages. Subclasses such as DRF's `ReturnDict` or `SafeString` come back as their plain base type. Entries over
  1 KB are zstd-compressed.
- **The cache key version is now `2`.** Old and new pods never read each other's entries, so a deploy starts with a
  cold cache. Copy state that cannot be rebuilt with `python -m netix_backend.django.cache_upgrade PREFIX...` in the
  migration Job and once more after the rollout.
- **`DEFAULT_CLIENT` and `SENTINEL_CLIENT` name this package's subclasses of the `django_redis` clients.** An entry the
  serializer refuses is a miss with a warning; `set()` with a type it does not carry logs an error and stores nothing,
  and `add()` then answers `None`, as it does when a write fails.

### Added

- **`REDIS_USERNAME`** (or `redis_caches(username=...)`) signs in to Redis and Sentinel as that ACL user. Unset, the
  password authenticates as the default user, as before.
- `msgpack` is a dependency.

### Consumer follow-ups

- Querysets, model instances and private sentinel objects are no longer cacheable: cache `.values()`, ids or `None`.
- Settings that pin `VERSION` on an alias must move to `2` in every service sharing that alias.

## v2.0.1: 2026-12-21

### Fixed

- **Optional OTel instrumentors no longer emit `DependencyConflict` errors when the target package is absent.**
  Services on v2.0.0 drop `httpx` in favour of `httpx2`, which made `HTTPXClientInstrumentor().instrument()` log an
  `ERROR`-level `DependencyConflict` on every worker boot (and alert GlitchTip). `_instrument_optional()` now checks
  `importlib.util.find_spec(package)` first, logging at `DEBUG` and skipping when the target library is not installed
  while still letting real version conflicts surface when it is.
- **`configure_sentry()` suppresses error events for `ignore_loggers` on `sentry-sdk>=3`.** Sentry SDK v3 narrowed
  `ignore_logger` to Sentry Logs and split error-event suppression into `ignore_logger_for_events`; `configure_sentry()`
  now calls `ignore_logger_for_events` alongside `ignore_logger` when present while remaining compatible with
  `sentry-sdk<3`.
- **`DB_CONNECT_SIGNATURES` now includes `"failed to resolve host"` and `"invalid server parameter"`**, pinning DNS
  resolution failures and PgBouncer server-parameter connect errors into the shared `postgres-connection-failure`
  fingerprint instead of fanning out per service.

## v2.0.0: 2026-12-18

### Changed (breaking)

- **The HTTP layer moves from `httpx` to `httpx2`.** openapi-python-client 0.30 generates clients on `httpx2`, and
  `httpx` and `httpx2` objects do not mix: an `httpx.Timeout` handed to an `httpx2` client raises `TypeError`, and an
  `httpx.MockTransport` behind one fails `assert isinstance(response.stream, SyncByteStream)`. `RetryTransport`,
  `AsyncRetryTransport`, `RetryTransportWrapper`, `build_client`, `request_with_retry`, `post_with_retry` and the
  static-service helpers now take and return `httpx2` types, and `RETRYABLE_EXC` holds `httpx2` exceptions. Names and
  signatures are unchanged.
- **TLS verification uses the OS trust store.** `httpx2` verifies through `truststore` instead of `certifi`;
  `SSL_CERT_FILE` and `SSL_CERT_DIR` still win. Every NETIX runtime image already installs `ca-certificates`.
- **`[otel]` needs `opentelemetry-instrumentation-httpx>=0.67b1`** and instruments both `httpx2` (inter-service
  clients) and `httpx` (third-party SDKs such as litellm, anthropic and Stripe).

### Changed

- **`block_http` guards `httpx2` and, when installed, `httpx`**, so an unmocked third-party SDK call fails the test
  too.

### Consumer follow-ups

- Every consumer moving to v2.0.0 bumps `openapi-python-client` to `>=0.30,<0.31`, replaces its `httpx` runtime
  dependency with `httpx2`, and builds every object it passes to a generated client or to this library from `httpx2`
  (`Timeout`, `Client`, `MockTransport`, `Response`, exceptions in `except` clauses). Objects passed to a third-party
  SDK stay `httpx`.

## v1.8.0: 2026-12-12

### Fixed

- **`LifespanWrapper` refuses websocket scopes.** Every NETIX service behind it is HTTP-only, but
  websocket scopes were forwarded to Django's `ASGIHandler`, which raises
  `ValueError: Django can only handle ASGI/HTTP connections, not websocket.` A research scanner probing
  `/socket.io/`, `/ws`, `/websocket` and friends on 2026-11-26 minted one GlitchTip issue per path
  (LICENSE-SERVER-3..7, REDIRECT-SERVICE-U/V/10/11/12). The wrapper now answers `websocket.connect` with
  `websocket.close` code 1008 (policy violation), which the server sends to the client as HTTP 403. `wrap()`
  still forwards websockets untouched, because tag-service serves Channels websockets through it.

### Added

- **`drop_asgi_executor_teardown`**: drops the asgiref#526 client-disconnect race instead of fingerprinting it.
  Fingerprinting still opened a fresh consolidated issue on each release (ML-ENGINE-8C, UPDATE-SERVICE-2I). It
  also drops the same hang-up seen from the sync view thread: `ValueError: I/O operation on closed file.` raised
  from `django/http/request.py` while the view reads a body the disconnect already closed (UPDATE-SERVICE-1J). The
  closed-file text only matches with a `django/http/request.py` frame, so the same error elsewhere still reports.
  `fingerprint_asgi_executor_teardown` is unchanged for services that want a broken executor kept visible.

### Consumer follow-ups

- Bump the `netix-backend` pin to v1.8.0 in `license-server`, `redirect-service`, `ml-engine` and `update-service`
  (the websocket fix needs no code change), and swap `fingerprint_asgi_executor_teardown` for
  `drop_asgi_executor_teardown` in the `ml-engine` and `update-service` `before_send` chains.

## v1.7.1: 2026-10-27

### Fixed

- Keep OpenTelemetry's view metadata hook synchronous for compatibility with Sentry DjangoIntegration. ASGI requests retain the asynchronous middleware chain and cancellation cleanup without returning a coroutine as a response.


- Require patched DRF 3.18.2 and Certifi 2026.10.19 or newer; the development toolchain also requires Pylint 4.0.9 or newer.

## v1.7.0: 2026-10-15

### Fixed

- **`configure()` no longer puts a sync island at the top of every ASGI chain.** OpenTelemetry's
  `_DjangoMiddleware` (0.65b0, unchanged in 0.66b1) has only a sync `__call__` and no
  `async_capable`, so Django ran it on a worker thread and bridged the whole chain below it back
  onto the loop with `async_to_sync`. A stage user-management-auth pod (527dr, 2026-10-15) logged
  `CancelledError exception in shielded future` from inside that island right after a probe
  timeout and never answered another probe. `configure()` now swaps in
  `netix_backend.observability.otel_middleware.AsyncDjangoMiddleware` right after
  `DjangoInstrumentor().instrument()`. It keeps upstream's sync path for WSGI and `manage.py`. Under
  ASGI it marks itself a coroutine function, awaits the chain directly in one task and one context,
  and runs `process_view` on the loop instead of through `sync_to_async`.
- **A cancelled request now closes its span.** Upstream left the span open forever and the
  active-request gauge one higher for every hang-up. Under the island it was worse: the hang-up
  never reached the view, the abandoned view ran to completion on the thread, and the span recorded
  a `200` that was never sent. The span now ends with `http.status_code` `499` (nginx's "client
  closed request") and the cancellation re-raises.
- **`asgiref>=3.12.1` is now a direct requirement.** asgiref 3.12.0 stopped
  `ThreadSensitiveContext.__aexit__` from joining its executor on the event loop (asgiref#535).
  That join is the deadlock py-spy caught on user-management-auth on 2026-08-23: the loop was
  parked in `executor.shutdown()` while the island thread waited on the loop. The fix covers any
  sync-only middleware a service still runs, not just OTel's. 3.12.1 restores the `SyncToAsync`
  shape that APM agents patch. Consumers still on asgiref 3.11.0 (user-management) move up with
  this bump.

### Added

- `netix_backend.asgi.testing.HangUpCycle(after)`: a client that sends its request and hangs up
  after `after` seconds, as kubelet does at a probe's `timeoutSeconds`. Drive a service's own
  Django application with it to check the stack survives the cancellation.

## v1.6.1: 2026-10-12

### Fixed

- `configure_sentry()` always disables the Sentry Redis integration, preserving caller-supplied disabled integrations. The synchronous SDK wrapper retains entered spans when a Redis command raises; this leaks even with zero or omitted transaction sampling. NETIX Redis tracing remains owned by OpenTelemetry, and Sentry error reporting is unchanged.

## v1.6.0: 2026-10-09

### Added

- **Registration heartbeat.** After the startup registration, a daemon heartbeat thread
  (`start_heartbeat()`) re-sends the same `PUT` every `SERVICE_REGISTRATION_HEARTBEAT_SECONDS`
  (default 60, `0` disables). It is bound to the real `threading.Thread` at import, so consumer tests
  that swap `threading.Thread` for an inline fake keep returning instead of blocking on it. update-service
  treats an entry as live for 24h after its last heartbeat, so a long-running pod no longer ages out
  and a decommissioned service drops out by itself. Heartbeat failures log at WARNING only, so an
  update-service outage never raises an error event from every pod once a minute.
- **`netix_backend.discovery`**: `service_url(name, fallback_env)` resolves a peer's internal base URL
  from update-service's `/api/registry/discovery/` (override, else live registration), falling back to the
  legacy `*_SVC_URL` variable. `frontend_origins()` returns the public origins of registered frontends.
  Only a process's first lookup blocks; the cache then refreshes every 60s on a background thread
  (CORS checks call it from the event loop) and keeps its last answer through a failed fetch.
- **`build_client(..., registry_name=...)`** prefers the discovered URL and includes the resolved URL in
  its cache key, so an operator override reaches a running process without a restart.
  `build_static_client` resolves `static-service` the same way before `STATIC_SVC_URL`.

## v1.5.0: 2026-09-27

### Added

Both halves of this come from the fleet-wide GlitchTip RCA across 18 backends, which found the
two most valuable Sentry-hygiene controls living inside individual services rather than here.

- **`netix_backend.observability.sentry.is_interactive_shell(argv=None)`**: true when the
  process is a human at a prompt rather than a server or a worker, so an operator's typo never
  alerts. Promoted from `user-management`, whose copy `ml-engine` and `data-service` had each
  duplicated verbatim; the other 15 services had nothing. Missing shell guards accounted for
  **86 of the fleet's 351 unresolved issues**, 50 of them in `cafm-backend` alone.

  Also `INTERACTIVE_SHELL_COMMANDS` (`shell`, `shell_plus`, `dbshell`, unchanged) and
  `BARE_INTERPRETER_ARGV0` (`"-c"`, `""`, `"-"`).

  **The promoted version is broader than the three copies.** They tested `argv[1]` only, so a
  bare `python -c "..."`, where `sys.argv` is just `["-c"]` and `len(argv) > 1` is already
  False, could not be caught structurally. Five operator-typo issues leaked into
  `data-service` through exactly that path, ten days after its own guard merged. Matching
  `argv[0]` against `BARE_INTERPRETER_ARGV0` closes it and also covers the REPL and a script on
  stdin. An empty `argv` stays False on purpose: muting Sentry for a real server process is the
  worse failure, so an argv we cannot read is never assumed interactive.

- **`netix_backend.observability.sentry_filters.fingerprint_db_infra_errors`**: a ready-made
  `before_send` pinning every PgBouncer/libpq connect failure to
  `("db-infra", "postgres-connection-failure")` and a post-failover standby write to
  `("db-infra", "postgres-read-only-transaction")`. Promoted from `user-management`, the only
  service that had it: it absorbed 246 events into a single issue while eight other services
  fragmented the same four incidents into 15. Nothing is ever dropped, and a fingerprint the
  event already carries always wins.

  The signature lists ship alongside it as `DB_CONNECT_SIGNATURES` and `DB_READONLY_SIGNATURES`
  so a service can extend rather than fork them. `DB_CONNECT_SIGNATURES` adds
  `"terminating connection due to administrator command"`, Postgres' wording for
  `pg_terminate_backend`, a restart or a failover, seen in `gateway-service` and absent from
  every existing copy.

- **`DB_STATEMENT_TIMEOUT_SIGNATURES` and `fingerprint_db_statement_timeouts`**: opt-in, and
  deliberately **not** part of `fingerprint_db_infra_errors`.
  `"canceling statement due to statement timeout"` is as often one slow application query, a
  missing index, an N+1, an unbounded report, as it is infrastructure, and folding it into the
  connection-failure issue would bury a real performance regression where nobody looks for it.
  A service whose `statement_timeout` is short enough to be purely an infra circuit-breaker
  opts in; the filter still uses its own `("db-infra", "postgres-statement-timeout")`
  fingerprint rather than merging into the connection-failure one.

- **`fingerprint_asgi_executor_teardown` and `ASGI_EXECUTOR_TEARDOWN_SIGNATURES`**: a
  ready-made `before_send` pinning asgiref#526's
  `RuntimeError: CurrentThreadExecutor already quit or is broken` to
  `("asgi-shutdown", "current-thread-executor-quit")`. A client that disconnects before a
  response exists makes Django's ASGI handler run `request_finished`, whose sync receivers hit
  an already-quit executor. Harmless per request, but reported twice, DjangoIntegration's
  capture and uvicorn's "Exception in ASGI application" log, and fragmented into a new
  GlitchTip issue per view and logger (`ml-engine` ML-ENGINE-4M/4N, `asset-service`
  ASSET-SERVICE-OVN/OVO). Promoted from `user-management`, whose fingerprint it reuses verbatim
  so its existing issue keeps absorbing the events.

  **Fingerprinted, not dropped.** Following `fingerprint_db_infra_errors`: library-shipped
  signature lists only ever regroup, and dropping by signature stays a service-local decision
  (`drop_matching_signatures`). The same message also covers a genuinely *broken* executor,
  which text alone cannot tell apart from the teardown race, so one visible issue is the safer
  default. Chain it **before** `group_log_events_by_template`, or the uvicorn log form lands
  in the generic `["uvicorn.error", "Exception in ASGI application", "RuntimeError"]` issue.

### Changed

- **`configure_sentry(...)` now applies the shell guard itself**, via a new
  `suppress_interactive_shell: bool = True` keyword. A suppressed call returns `False` and
  short-circuits before the `sentry_sdk` import, exactly as `enabled=False` does.

  **Why default-on.** The whole point of the promotion is that 15 services acquire the guard by
  bumping the pin rather than by copying a predicate; an opt-in parameter would reproduce the
  3-of-18 split the RCA found. This is the same reasoning as `prepare_threshold` below, the
  safe value should be the one a service gets for free.

  **Who is affected.** `user-management`, `ml-engine` and `data-service` already fold
  `IS_INTERACTIVE_SHELL` into their own `SENTRY_ENABLED`; double-applying it is a no-op and
  their behaviour is unchanged. The other 15 stop reporting from `manage.py shell` /
  `shell_plus` / `dbshell` and from bare-interpreter runs on their next bump. No server, worker
  or management-command process is affected, `runserver`, a uvicorn/gunicorn invocation,
  `migrate`, `collectstatic` and a `manage.py run_worker`-style worker are covered by tests
  precisely because muting one of those would be a serious regression.

  **Opting out.** `suppress_interactive_shell=False` restores the v1.4.0 behaviour for a caller
  that genuinely wants shell tracebacks reported. The signature is otherwise unchanged and
  every existing keyword keeps its meaning, so a consumer that upgrades without editing its
  settings keeps working.

- **`netix_backend.database.postgres_database(...)`: `prepare_threshold` now defaults to `None`
  instead of `OMIT`.** Every alias the factory builds therefore carries
  `OPTIONS = {"prepare_threshold": None}`, which disables psycopg's prepared statements, the
  setting pgbouncer needs in transaction pooling mode, where a prepared statement is prepared on
  one server connection and executed on another.

  **Why the default moved.** v1.2.0 deliberately preserved the fleet's 9-present / 9-absent
  split so adoption could not change behaviour. That left the pgbouncer fix as an opt-in nine
  services never opted into: `backend-template`, `gateway-service`, `license-server`,
  `ml-engine`, `notification-service`, `report-engine`, `static-service`, `update-service` and
  `vision-ai-service` emitted no `prepare_threshold` at all. Defaulting it to `None` makes the
  safe value the one a service gets for free, and the split disappears.

  **Who is affected.** The nine services that state `prepare_threshold=None` explicitly are
  unaffected, the argument they already pass is what the default now produces, and their
  `DATABASES` dict is byte-identical on v1.5.0. The nine that stated nothing gain the
  `OPTIONS` key on their next bump; behind pgbouncer that is the fix, and against a direct
  Postgres connection it only forgoes server-side statement caching.

  **Opting out.** An alias that must keep prepared statements, or must keep having no
  `OPTIONS` key at all, passes `prepare_threshold=OMIT`, which drops the key and, with no
  `connect_timeout` / `options` set, the whole `OPTIONS` dict.

### Migration notes

- `user-management`, `ml-engine` and `data-service` delete their local `INTERACTIVE_SHELL_COMMANDS`,
  `is_interactive_shell` and `IS_INTERACTIVE_SHELL` from `app/settings.py`. Either drop the
  `and not IS_INTERACTIVE_SHELL` clause entirely and let `configure_sentry` do it, or keep the
  explicit spelling as
  `SENTRY_ENABLED = os.environ.get("SENTRY_ENABLED") == "TRUE" and not is_interactive_shell()`.
- `user-management` deletes its local `_DB_CONNECT_SIGNATURES`, `_DB_READONLY_SIGNATURES` and
  `fingerprint_db_infra_errors` and imports the last name from
  `netix_backend.observability.sentry_filters`; the composed filter is equivalent, with the one
  added signature. Its `sentry_before_send` chain is otherwise untouched.
- The other 15 services add `fingerprint_db_infra_errors` to their `before_send` chain; the
  shell guard needs no edit at all.
- `user-management` deletes its local `_ASGI_EXECUTOR_TEARDOWN_SIGNATURES` and
  `fingerprint_asgi_executor_teardown` and imports the latter from
  `netix_backend.observability.sentry_filters`; the fingerprint is identical. Every other
  service (notably `ml-engine` and `asset-service`) adds it to its `before_send` chain ahead of
  `group_log_events_by_template`.

## v1.4.0: 2026-09-11

*Why* a change was made, alongside the *what*, *when* and *by whom* v1.3.0 already recorded.
Ported from `user-management` issue #840, which extended its own copy of the trail while the
promotion was in flight; only the generic half comes across, re-resolving actor names against a
repo's own user records stays in the repo that has them.

Backward compatible: every new parameter is optional, `ChangeActor()` still constructs with no
arguments and `reason` is declared **last** so positional construction keeps its old meaning. A
consumer that never mentions a reason behaves exactly as it does on v1.3.0, with one observable
difference, below.

### Added

- `netix_backend.django.change_history`:
  - `ChangeActor.reason` (default `""`) and `ChangeActor.from_user(..., reason="")`: free text,
    stated per write, never inferred.
  - `reason_context(reason)`: a context manager that folds a reason onto the **already-bound**
    actor for one write and restores it afterwards. The actor is bound per request; only the
    reason varies per save, so this replaces rather than rebuilds it.
  - `actor_context(..., reason="")` for the non-request write paths.
  - `normalize_reason(value)`: trims, caps at `MAX_REASON_LENGTH`, collapses anything falsy to
    `""`, so a reason never reaches the trail as `null` or as untrimmed free text.
  - `reason_from_query(request)`: the reason a body-less write (`DELETE`) states in its query
    string. Reads `query_params`, falls back to `GET`, tolerates `None`; the request body is
    deliberately never parsed.
  - `REASON_FIELD` (`change_reason`) and `MAX_REASON_LENGTH` (`256`).
- `netix_backend.django.serializers`:
  - `ChangeHistorySerializerMixin.change_reason`: write-only, not required, blank allowed, capped
    at `MAX_REASON_LENGTH`. `validate()` pops it onto `self._change_reason` rather than leaving it
    in `validated_data`, where `ModelSerializer` would hand it to `Model(**validated_data)` and
    fail on a field the model does not have; `save()` then wraps `super().save()` in
    `reason_context` when one was stated.
  - `ChangeHistoryEntrySerializer.reason`: read-only, blank and null both allowed.
- `netix_backend.django.change_history_schema`: `REASON_PARAMETER`, the ready-made
  `OpenApiParameter` for a `destroy` action, plus `reason_parameter(description=…, name=…)` and
  `REASON_DESCRIPTION`, mirroring the `HISTORY_PARAMETER` trio.

### Changed

- **Every entry now carries a `reason` key**, empty when the write stated none. This is the one
  observable difference for a consumer that never mentions a reason: entries written from v1.4.0
  on have `"reason": ""` where v1.3.0's had no key at all. Nothing else about the entry moves, no
  migration is generated, and entries recorded before the key existed stay as they are,
  `ChangeHistoryEntrySerializer` serves those as `null`, which is how a client tells "no reason
  was asked for" from "none was given".

### Migration notes

- `user-management` deletes its local `REASON_FIELD`, `MAX_REASON_LENGTH`, `normalize_reason`,
  `reason_context` and `reason_from_query` from `base/utils/change_history.py`, the `reason` field
  and the `change_reason` / `validate()` / `save()` block from `base/serializers.py`, and
  `base/serializers.REASON_PARAMETER`. Re-point the imports:
  `base.utils.change_history` → `netix_backend.django.change_history`;
  `base.serializers.REASON_PARAMETER` → `netix_backend.django.change_history_schema`. The
  `reason` key `ChangeHistoryModel` writes is byte-identical, so no data migration is needed.
- `staff_management/utils/history_actors.py` and the `ResolvedHistoryActorsMixin` in
  `staff_management/views.py` stay in `user-management`: they re-resolve trail actors against that
  repo's own staff records, which the library has no model for.
- Binding a delete's reason stays the consumer's job, as binding the actor already was:
  `ChangeActor.from_user(request.user, source=SOURCE_API, reason=reason_from_query(request))` in
  the viewset's `initial()`, and `extend_schema(parameters=[REASON_PARAMETER])` on `destroy` to
  advertise it.
- A serializer whose `Meta.fields` is an explicit list must add `"change_reason"` to it for the
  field to be accepted; one on `fields = "__all__"` picks the mixin's declared fields up itself.

## v1.3.0: 2026-09-11

The on-row change trail, promoted out of `user-management` (issue #815) so `cafm-backend` adopts
one implementation instead of a second fork. Behavior-preserving: this is the `user-management`
code, and the entries it writes are byte-identical. The one addition is a documented
`resolve_actor()` hook, so a repo that binds its actor somewhere other than `request.user`
subclasses the middleware rather than forking it.

### Added

- `netix_backend.django.change_history`: runtime only, no drf-spectacular import anywhere, so a
  repo without the `spectacular` extra can still mix the model in:
  - `ChangeHistoryModel`, an abstract mixin carrying a `change_history` JSONField. Declare
    `history_fields` (nothing is recorded while it is empty) and every save diffs those fields
    against the values the row was loaded with, appending one `created` / `updated` / `deleted` /
    `restored` entry. `from_db` takes the baseline snapshot at load time so the diff costs no extra
    query, `refresh_from_db` re-baselines it, a partial `update_fields` write records only what it
    actually persists (the rest stays pending for the save that does write it), choice fields carry
    `old_display` / `new_display`, and `history_max_entries` (default 50) caps the trail.
  - `ChangeActor` + the `contextvars` binding (`get_actor`, `set_actor`, `reset_actor`,
    `actor_context`). `ChangeActor.from_user()` is duck-typed on `pk` / `get_full_name()` /
    `username`, nothing here imports `django.contrib.auth`, and a non-integer `pk` degrades to
    `user_id=None` rather than writing an unqueryable id into the trail.
  - `ChangeHistoryActorMiddleware` (sync + async), which **resets** the actor around each request
    and binds nobody by default. Overriding `resolve_actor(request) -> ChangeActor | None` is the
    supported way to bind from something the middleware layer can already see (an Envoy identity);
    with no override its behaviour is exactly user-management's of today.
  - `json_safe()`, `history_requested()`, `HISTORY_QUERY_PARAM` (`include_history`),
    `TRUTHY_PARAM_VALUES`, and the `SOURCE_API` / `SOURCE_UPLOAD` / `SOURCE_SYSTEM` /
    `SOURCE_MOBILE` constants.
- `netix_backend.django.serializers` gained `ChangeHistorySerializerMixin`,
  `ChangeHistoryEntrySerializer` and `ChangeHistoryChangeSerializer`. The mixin drops
  `change_history` in `__init__` (not after `to_representation`, which would serialize the whole
  trail and then throw it away) for any request that did not pass `?include_history=true`, and
  keeps the field declared for schema generation (`swagger_fake_view`).
- `netix_backend.django.change_history_schema`: `HISTORY_PARAMETER` (the ready-made
  `OpenApiParameter`, same prose as today), `history_parameter(description=…, name=…)` for a repo
  that wants its own, and `HISTORY_DESCRIPTION`. Split from the runtime module for the same reason
  `org_scope_schema` is split from `org_scope`: drf-spectacular stays optional.

### Migration notes

- Adopting repos delete `base/models.py`'s `ChangeHistoryModel` + `json_safe`,
  `base/utils/change_history.py`, `base/middleware/change_history.py` and the change-history block
  of `base/serializers.py`, then re-point their imports:
  `base.utils.change_history` → `netix_backend.django.change_history`;
  `base.serializers` (`ChangeHistorySerializerMixin`) → `netix_backend.django.serializers`;
  `base.serializers.HISTORY_PARAMETER` → `netix_backend.django.change_history_schema`. The
  `MIDDLEWARE` entry becomes
  `netix_backend.django.change_history.ChangeHistoryActorMiddleware`. No migration is generated:
  the column, its default and its `help_text` are unchanged.
- **Binding the actor is now explicitly the consumer's job**, because it always was: the
  middleware never bound one. user-management keeps binding from `request.user` in its
  `BaseViewSet.initial()`; a repo behind Envoy with no Django user subclasses the middleware and
  overrides `resolve_actor()` instead of rewriting it.
- `ChangeHistoryEntrySerializer.by`'s help text now reads "Acting user id" rather than naming
  `OrganizationUser`, since the library has no such model. It is prose in the generated schema
  only; regenerate the OpenAPI contract when adopting.

## v1.2.0: 2026-08-25

Third wave: the Tier-1/Tier-3 reuse candidates, verified by a six-survey research pass over the
18 services. Everything ships behavior-preserving; per-repo call sites reproduce today's
settings byte-identical.

### Added

- `netix_backend.database` (Django-free; also importable as `netix_backend.django.database`):
  `postgres_database(...)` and `replica_of(...)` DATABASES factories with `FromEnv` (raw
  `os.environ` semantics: an empty string stays an empty string) and the `OMIT` / `REQUIRED`
  sentinels (now homed in `netix_backend.env`). `OPTIONS` is emitted only when a member is
  set, so the fleet's 9-present / 9-absent `prepare_threshold` split survives adoption
  unchanged; flipping it is a visible one-argument diff per repo.
- `netix_backend.observability.sentry.configure_sentry(...)`: the `sentry_sdk.init`
  boilerplate 17 services repeat. `environment` is required with no default (a hardcoded
  "main" stays a visible argument; unification remains a separate reviewable change);
  `enabled` is computed at the call site so all five fleet `SENTRY_ENABLED` spellings survive
  verbatim; `sentry_sdk` is imported only inside the function; an empty `dsn` passes through
  (simulator-service relies on that path); `traces_sample_rate=OMIT` omits the kwarg
  (user-management), `logging_event_level=None` sends `LoggingIntegration(event_level=None)`
  (backend-template).
- `netix_backend.django.test_settings`: the two-phase test-settings bootstrap:
  `apply_test_env(force=..., exclude=..., **overrides)` (applies, unlike v1.1.0's dead
  `netix_test_settings()`; `force=` for cafm's hard-set Redis keys, `exclude=` so
  user-management's `DJANGO_SECRET`-derived MFA keys stay untouched), `load_base_settings()`,
  `test_overrides(...)` and `EnvoySpec`. `TEST_ENV_DEFAULTS` gained
  `CSRF_TRUSTED_ORIGINS="http://localhost:8000"`.
- Test-double kit in `netix_backend.django.testing`: `client_response()` (+
  `client_response_factory` fixture) replacing the DummyResponse stubs nine repos hand-roll,
  `envoy_api_client()` (+ `envoy_client` fixture), `block_http()` (+ `no_unmocked_http`
  fixture), `clear_envoy_cache`, `envoy_request_factory`. None autouse. The test middlewares
  now honor a `NETIX_TEST_ENVOY_HEADER_GUARD` setting (default True), so the two repos pinning
  `header_guard = False` can delete their subclass files.
- `netix_backend.django.org_scope.SuperuserOrgScopeMixin`: the superuser `?organization=<id>`
  cross-org mechanism four repos fork, runtime only: the mixin never defines `schema`, never
  imports drf-spectacular, never emits a parameter. Knobs cover every measured divergence
  (blank-param handling, invalid-message text, scope field, ordering, extra filter) and both
  entry surfaces ship (`get_queryset` and `get_org_scoped_queryset` for cafm's shape). The
  four advertising helpers live in `netix_backend.django.org_scope_schema`
  (`..._parameter` / `..._schema` / `..._autoschema` / `..._parameter_dict`); `description`
  is required on all four so the library can never rewrite a repo's contract prose.
- `prospector_profile_netix`: a second package in the same wheel carrying the shared
  prospector profile; consume with `inherits: [netix]` (Django variant: `[netix:django]`).
  The top-level `max-line-length: 120` is the only key that also raises pylint's threshold;
  `test-warnings` is deliberately unset (setting it strips prospector's default
  test-exclusion patterns). This library's own prospector.yaml now inherits it.

### Migration notes

- The pin bump to v1.2.0 and a repo's `prospector.yaml` switch to `inherits: [netix]` must
  land in the same commit, inheriting against an installed v1.1.0 is a hard prospector
  failure.
- `postgres_database` / `configure_sentry` adoption calls are catalogued per repo in the
  research spec; dict contents are identical but key order is canonical (`key_order=` is the
  escape hatch for repr-snapshot tests).
- vision-ai-service adopts the database factory with three explicit `OMIT`s and has no Sentry.

## v1.1.0: 2026-08-25

Second extraction wave: an opus research sweep across the 18 services surfaced twelve more
cross-repo duplications; all twelve ship here. Defaults preserve today's fleet behaviour;
deliberate fixes are opt-in per service.

### Added

- `netix_backend.asgi`: the ASGI/WSGI entrypoint layer, importable without Django configured:
  - `asgi.timeout.RequestTimeoutMiddleware`, the wall-clock request ceiling that answers 504,
    abandons (never cancels) the in-flight task, mutes the wrapped app's `send` once it has
    replied, and sheds with 503 + `Retry-After` past `MAX_ABANDONED_REQUESTS`. Ships the gen-3
    behaviour of 13 services verbatim, including the bare-string `{"status_code", "messages"}`
    body and the `REQUEST_TIMEOUT_SECONDS` / `MAX_ABANDONED_REQUESTS` env names the
    user-management ConfigMap and its auth deployment already override. New knobs:
    `safe_methods=None` caps every method (an empty set caps none), `timeout_setting=` resolves
    the ceiling from a Django setting lazily in `__init__`, and `error_body=` swaps the reply
    renderer (`error_messages` envelope or `text_messages` text/plain).
  - `asgi.lifespan.wrap()` / `LifespanWrapper` / `serve_lifespan()`: the lifespan handshake
    Django does not implement. Pure: it no longer triggers service registration on the way past.
  - `asgi.registration`: the env-driven update-service self-registration client, its fixed
    `RETRY_DELAYS = (0, 1, 2, 4, 8, 16, 30, 60)` ladder on a daemon thread, the once-per-process
    latch with a `reset_registration_state()` test hook, and the `ServiceRegistrationASGI` /
    `ServiceRegistrationWSGI` wrappers. Stdlib urllib only, so it stays importable in a
    pre-`django.setup()` boot path. Re-exported as `netix_backend.registration`.
  - `asgi.types`: shared `Scope` / `Receive` / `Send` / `Message` / `ASGIApp` / `WSGIApp` aliases.
  - `asgi.testing.RequestTimeoutContract`: the contract suite 15 repos copy-paste, as a
    subclassable pytest class plus its harness (`slow_app`, `drive`, `ServerCycle`, `slow_view`,
    `django_scope`). The `db_timeout` cross-assertion, the "no `timeout` entry in
    `settings.MIDDLEWARE`" assertion and the event-loop check are opt-in knobs.
- `netix_backend.observability.otel`: the OpenTelemetry bootstrap vendored in 17 services
  (`configure(service_name=None)`, `is_configured()`, `reset_for_tests()`). Every
  `opentelemetry` import stays function-local, so a service without the new `[otel]` extra
  still imports and boots. Ships the `opentelemetry-instrumentation-asgi` guard that stops the
  Django instrumentor silently skipping every uvicorn request, and honours `OTEL_TRACES_SAMPLER`
  through a guarded fallback so an SDK bump that drops the private `_get_from_env_or_default`
  degrades to the SDK default instead of failing boot. New `[otel]` extra carries the seven
  `opentelemetry-*` pins.
- `netix_backend.observability.logging`: `CONSOLE_FORMAT`, `TRACE_ID_FIELDS`,
  `TRACE_ID_DEFAULTS`, `DEFAULT_LOGGERS`, `logging_config()`, plus `ContextFormatter` /
  `log_context()` / `LOG_CONTEXT_KEY` lifted from the three `app/log_formatters.py` copies.
  `otel.configure()` imports `TRACE_ID_FIELDS` from the same module, so the format string and
  the `LoggingInstrumentor` injection stop agreeing only by copy-paste.
- `netix_backend.observability.sentry_filters`: composable `before_send` filters as pure
  functions over event dicts, with no `sentry_sdk` import anywhere in the library:
  `drop_cancelled_errors`, `drop_client_errors(*classes, status_range=…)`,
  `group_log_events_by_template`, `drop_matching_signatures`, `fingerprint_matching_signatures`,
  the `hint_exception` / `exception_chain_text` / `event_text_candidates` / `event_text`
  extraction helpers, `IGNORED_TELEMETRY_LOGGERS`, and `chain(*filters)`.
- `netix_backend.cloning` (Django-free): the org-prefixed machine-key contract seven repos
  carry a private copy of: `TEMPLATE_ORG_ID`, `ORG_KEY_PREFIX`, `PROVENANCE_FIELDS`,
  `org_prefix`, `base_key`, `org_key`, `key_owner`, `is_org_key`. Vendored rather than
  re-exported: envoy-pyauth v2.0.0 ships no `cloning` module and the library's floor is
  `>=2.0.0`. Pairs with the existing `CloneProvenanceMixin`.
- `netix_backend.django.db_timeout`: the per-connection Postgres `statement_timeout` receiver
  (`DB_STATEMENT_TIMEOUT_MS`, `MIGRATION_COMMANDS`, `is_migration_process()`,
  `statement_timeout_ms()`, `install()`, `uninstall()`). PgBouncer rejects the option as a
  startup parameter and leaks a prior client's ceiling onto a pooled connection, so every new
  connection is `SET` explicitly, including `SET statement_timeout = 0` for migration commands.
  Registration is explicit via `install()` rather than an import side effect.
- `netix_backend.django.org_bootstrap`: `build_org_bootstrap_view(clone=…, teardown=…)`,
  `OrgBootstrapBaseView`, the serializers, the `ClonePrimitives` / `TeardownPrimitives`
  protocols and a shared `CloneError`. Each of the six services drops a ~70-line
  `views_bootstrap.py` for a three-line binding.
- `netix_backend.django.cache`: `redis_caches(...)` and `cache_ttls(...)` returning frozen
  `RedisCacheSettings` / `CacheTtls` dataclasses, replacing the `SENTINEL_ENABLED` if/else that
  13 `settings.py` copy verbatim. Emits the whole django_redis knob set so the
  `ignore_logger()` pattern survives adoption.
- `netix_backend.django.testing`: `EnvoyTestAuthorizationMiddleware` and
  `ExplicitEnvoyIdentityMiddleware` (settings-driven via `NETIX_TEST_ENVOY_IDENTITY` /
  `NETIX_TEST_ENVOY_BEARER`), `swap_auth_middleware()`, `platform_test_identity()`, and
  `assert_timeout_invariant()`, the `REQUEST_TIMEOUT_SECONDS > DB_STATEMENT_TIMEOUT_MS / 1000`
  assertion nine repos duplicate.
- `netix_backend.django.excel_aio.AsyncExcelViewSet`: the adrf export shape (`list` via
  `async_to_sync(self.alist)`, plus `alist` / `aretrieve`, all carrying the binary response
  override).

### Changed

- `netix_backend.django.excel` is now an envoy-free core: `ExcelExportMixin`,
  `ExcelExportViewSet` (no `schema`), `DocumentedExcelViewSet`. The scoped variant moved to
  `netix_backend.django.excel_envoy.ScopedExcelViewSet`; `BaseExcelViewSet` is an alias of it
  and stays importable from `netix_backend.django.excel` via a module `__getattr__`, so no
  existing import or subclass breaks. Importing `netix_backend.django.excel` no longer pulls
  `envoy_pyauth`.
- The `[excel]` extra now depends on `drf-spectacular`; `pip install netix-backend[excel]`
  alone failed at import before.

### Fixed (on adoption)

- `drop_cancelled_errors` scans the whole `exception.values` list and the hint's
  `originalException`, not just `values[-1]`.
- `chain()` wraps each filter so a raising filter is logged and skipped rather than dropping
  every event.
- `event_text_candidates` carries the `isinstance` guards and cycle-guard some copies lack.
- `db_timeout` DELETE-path: `org_bootstrap` DELETE now logs the refusal the six copies
  swallowed.

### Migration notes

- Behaviour-preserving by default: `redis_caches(ignore_exceptions=False)` keeps today's
  behaviour; the multi-host `SENTINEL_HOSTS` parser is opt-in via `sentinel_hosts=`.
- `db_timeout.install()` must be called explicitly: the repo copies registered via an
  `@receiver` import side effect; omitting the line silently drops the ceiling.
- `EnvoyTestAuthorizationMiddleware.header_guard` defaults True; update-service and
  stormbreaker_backend gain honest permission-denial tests, which should land as a visible
  change.
- `reset_for_tests()` replaces `importlib.reload(app.otel)` in local otel tests; adopting the
  `[otel]` extra means dropping the seven direct `opentelemetry-*` pins per service.
- Adoption must not touch `sentry_sdk.init(environment=…)`: see the SENTRY_ENVIRONMENT survey
  in the adoption notes; stormbreaker's ConfigMap/env mismatch is its own PR.
- report-engine is out of scope for the request ceiling (gevent deploy model, no ASGI path); it
  can still adopt `asgi.registration`.

## v1.0.2: 2026-08-23

### Fixed

- v1.0.1's docstring-to-comment conversion missed the multi-line class definitions: `BaseViewSet`
  and `AsyncBaseViewSet` still carried class docstrings that drf-spectacular surfaces as the
  default operation description on every generic CRUD endpoint. Both are comments now, and an
  order-proof regression test asserts no view-MRO class carries a `__doc__` at all. Consumers
  that re-added a `GET_LIB_DOC_EXCLUDES` hook for this can drop it.


## v1.0.1: 2026-08-23

Fixes from the redirect-service pilot adoption (NETIX-AI/redirect-service#155).

### Changed

- Removed `[tool.uv.sources]` for envoy-pyauth (it leaked into consumer resolution and broke
  `uv lock` for repos pinning their own envoy-pyauth); the dev pin moved into the dev
  dependency-group as a direct URL. Consumers no longer need `override-dependencies`.
- `NETIX_ERRORS_NON_VALIDATION_AS_LIST` now defaults **False**: the template family emits
  `str(exc)`, a bare string, for 401/403/405/500-class errors. The list shape is opt-in
  (simulator-service pins it True).
- `EnvoyPermissionMixin.get_authenticate_header` is now knob-driven (`authenticate_header`,
  default `None`): adopting `BaseViewSet` no longer silently flips failed-auth 403 → 401.
  notification-service pins `authenticate_header = WWW_AUTHENTICATE_HEADER`.
- View-MRO class docstrings converted to comments so drf-spectacular no longer inherits them
  into every operation description (guarded by a schema-generation regression test).
- `post_with_retry` accepts `json=`; `request_with_retry` documents that exhausted status
  retries return the last response rather than raising.

### Migration notes

Consumers that worked around v1.0.0 with `[tool.uv] override-dependencies` or a
`spectacular` docstring-exclusion hook can drop both on upgrade.

## v1.0.0: 2026-08-23

Initial release: the shared base layer extracted from the 18 NETIX backend services.

### Added

- `netix_backend.env`: env parsing (`env_bool`, `env_bool_strict`, `env_str`, `env_int`,
  `env_float`, `env_first`, `service_authorization`, `ConfigurationError`).
- `netix_backend.http`: `RetryTransport`/`AsyncRetryTransport` (idempotent-safe status retries,
  equal-jitter backoff, Retry-After incl. HTTP-date, `retries=0` disables), `build_client`
  generated-client factory, `request_with_retry`/`post_with_retry` (deadline-capped),
  `static_upload`/`static_fetch` (accepts 200-on-dedup and 201, required `retention_date`),
  `healthz_view`/`healthz_asgi`.
- `netix_backend.django.models`: `BaseModel` (auto_now + `update_fields` injection,
  IntegrityError→ValidationError in `save` and `asave`, `soft_delete`/`asoft_delete`,
  `validate_soft_delete` hook), `NamedBaseModel`, `SluggedNamedBaseModel`,
  `CompactNamedBaseModel`, `BaseManager` (`get_or_none`/`aget_or_none`), `BaseQuerySet`
  (`alive`/`dead`/`stamp_and_update`), `CloneProvenanceMixin`, `organization_scoped()`.
- `netix_backend.django.views`: `BaseViewSet` composed from `EnvoyPermissionMixin`,
  `EnvoyScopedQuerysetMixin` (keyword-only superset signature, works against envoy-pyauth v2 and
  v3), `TenantWriteScopeMixin` (`off`/`pin`/`pin_and_reject`), `AtomicWriteMixin`,
  `SoftDeleteMixin`, `ListErrorMappingMixin`, `IncludeDeletedMixin`,
  `CreateListModelMixin`/`UpdateListModelMixin`.
- `netix_backend.django.views_aio`: `AsyncBaseViewSet` honoring sync `perform_create`/`perform_update` overrides.
- `netix_backend.django.exceptions`: shared handler with `NETIX_ERRORS_STRINGIFIED` (default
  True: today's wire shape), pluggable flatteners (`template`, `keyed`, `first_error`, `nested`,
  `sequence`), optional `DatabaseError`→503 branch.
- `netix_backend.django.pagination`, `serializers`, `filters`, `schema`, `excel`, `testing`.

### Migration notes

Replaces, per service: `service/models.py` base classes, `service/views.py` BaseViewSet copies,
`*/utils/custom_exception_handler.py`, `*/utils/http_retry.py`, `*/utils/static_service.py`,
env-bool helpers, and the `patch("<app>.views.EnvoyQueryFilter...")` test idiom. Defaults
preserve current behavior; deliberate fixes must be opted into per service (see README).
