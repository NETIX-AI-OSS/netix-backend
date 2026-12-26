# Review guide: netix-backend

## What this is
Public Python library (`netix_backend` plus the `prospector_profile_netix` lint profile) that every NETIX Django backend installs as a pinned git tag: tenant-scoped `BaseViewSet` mixins, abstract soft-delete models, the error envelope handler, ASGI wrappers, httpx2 retry/client factories, env parsing, Sentry/OTel bootstrap and a pytest plugin. No service, no migrations.
A bug ships to the whole fleet on the next pin bump. Worst failures: a loosened tenant scope, a changed default, a field change that forces migrations everywhere, an import that breaks consumers without an extra.

## Map
- `netix_backend/django/views.py` `BaseViewSet` = `EnvoyPermissionMixin`, `EnvoyScopedQuerysetMixin`, `TenantWriteScopeMixin`, `AtomicWriteMixin`, `SoftDeleteMixin`; also `ObjectOrgOwnership`, `tenant_organization_id`, `is_superuser`, `IncludeDeletedMixin`
- `netix_backend/django/views_aio.py`, `excel*.py`, `org_scope.py` (`SuperuserOrgScopeMixin`), `org_bootstrap.py`
- `netix_backend/django/models.py` abstract bases and `BaseManager`; `change_history.py` `ChangeHistoryModel`; `exceptions.py` `custom_exception_handler`; `db_timeout.py`; `cache.py`
- `netix_backend/django/testing.py` pytest11 plugin (entry point in `pyproject.toml`); `testing_middleware.py` test-only Envoy middlewares; `test_settings.py`
- Django-free modules: `netix_backend/env.py`, `netix_backend/http/`, `netix_backend/asgi/`, `netix_backend/discovery.py`, `netix_backend/cloning.py`, `netix_backend/database.py`, `netix_backend/observability/`
- `tests/test_<module>.py`, `tests/settings.py`
- Release: `pyproject.toml` `[project].version`, `CHANGELOG.md`, `.github/workflows/release.yml`; never review `uv.lock`

## Invariants
- INV-1 A new or changed knob (a `ClassVar` default on a mixin, a `getattr(settings, "NETIX_...", default)`, a keyword default) must default to the behaviour consumers already get; a behaviour change is opt-in per service. This includes the default wire shape of `custom_exception_handler`. Why: 18 services take defaults silently on a bump; v1.0.1 (9cf01e2) reverted a list-shaped non-validation error and a default `WWW-Authenticate` 401. Check: `git diff <base> -- netix_backend | rg "^[-+].*(ClassVar|getattr\(settings|: bool = |: str = )"`; a flipped default without a CHANGELOG "breaking" note is a finding.
- INV-2 Tenant scoping never loosens by default. `EnvoyScopedQuerysetMixin.get_queryset` scopes `model_queryset` through `_scope_queryset` and returns `.none()` with no request; `tenant_organization_id` returns `None` only for superusers, org 0 and unresolved callers and raises `PermissionDenied` on a non-integer org; `tenant_write_scope` stays `"pin"`, `org_ownership` stays `"library"`, `SESSION_CUSTOMER_FILTER` defaults to `True`; `SuperuserOrgScopeMixin` parses then checks `is_superuser` before any cross-org read or write. Why: every service's isolation rests on these. Check: `git diff <base> -- netix_backend/django/views.py netix_backend/django/org_scope.py`; tests in `tests/test_views.py`, `tests/test_org_scope.py` are added, never relaxed.
- INV-3 No class that can sit in a view's MRO (`views.py`, `views_aio.py`, `excel*.py`, `org_scope.py`, `org_bootstrap.py`) carries a docstring; use a one-line `#` comment above it. A new such class is added to `test_no_view_mro_class_carries_a_docstring` in `tests/test_schema.py`. Why: drf-spectacular publishes an MRO docstring as every consumer operation's description (fixed in v1.0.2, 6a5b0e4). Check: `rg -n -A1 "^class " <changed file>`.
- INV-4 Field, `Meta` or manager changes on `BaseModel`, `NamedBaseModel`, `SluggedNamedBaseModel`, `CompactNamedBaseModel`, `CloneProvenanceMixin`, `organization_scoped()` or `ChangeHistoryModel` create a migration in every consumer, so they need a minor or major bump and a CHANGELOG migration note. Bases stay `abstract = True`; `BaseManager.use_in_migrations` stays `False`; `BaseManager` does not start filtering `is_deleted`. Why: otherwise 18 repos get migration operations, or soft-deleted rows vanish from restores and `?include_deleted`. Check: `git diff <base> -- netix_backend/django/models.py netix_backend/django/change_history.py`.
- INV-5 The Django-free modules in Map (except `otel_middleware.py`) import no `django`, `envoy_pyauth`, `sentry_sdk` or `opentelemetry` at module scope; such imports go inside the function. `netix_backend/django/testing.py` keeps module scope free of Django and Envoy imports. Extra-only packages (`drf_spectacular`, `adrf`, `openpyxl`, `drf_excel`) are imported only in modules the README marks as needing that extra. Why: the plugin loads in every consumer before settings exist; services without an extra must still import the package. Check: `rg -n "^(from|import) (django|envoy_pyauth|sentry_sdk|opentelemetry|drf_spectacular|adrf)" <changed file>`; import guards in `tests/test_env.py`, `tests/test_database.py`, `tests/test_excel.py`.
- INV-6 The runtime `envoy-pyauth` requirement stays a bare range in `[project].dependencies`; the git source lives only in the `dev` group, and there is no `[tool.uv.sources]`. Code that calls an `envoy_pyauth` API newer than the floor either feature-probes it like `_accepts_include_shared` in `views.py` or raises the floor with a CHANGELOG note. Why: a `tool.uv.sources` pin leaked into consumer resolution (9cf01e2), and services pin their own envoy-pyauth tag. Check: `rg -n "tool.uv.sources|envoy-pyauth" pyproject.toml`.
- INV-7 A PR that changes shipped code (`netix_backend/`, `prospector_profile_netix/`, runtime dependencies or extras) bumps `[project].version` per semver and adds a matching `## vX.Y.Z: <date>` heading to `CHANGELOG.md`. A version that already has a tag is never reused. Why: `.github/workflows/release.yml` fails when the tag differs from the version or the CHANGELOG lacks it, and tags are immutable. Check: `git tag --sort=-v:refname | head -1` against the new `version`; `rg -n "^## v" CHANGELOG.md | head -2`.
- INV-8 Test-only identity stays test-only and honest. `EnvoyTestAuthorizationMiddleware.header_guard` and `NETIX_TEST_ENVOY_HEADER_GUARD` default to `True`, so a request with its own `Authorization` header is resolved for real; the `_resolve` patch applies only to requests without one. Why: consumer permission-denial tests would pass against a stub. Check: `rg -n "testing_middleware|_resolve|header_guard" netix_backend`; `tests/test_testing_middleware.py`.
- INV-9 ASGI and async paths never block or swallow cancellation. `AsyncDjangoMiddleware` keeps `process_view` synchronous and re-raises after closing the span as `CLIENT_CLOSED_REQUEST`; `RequestTimeoutMiddleware` caps only `GET`/`HEAD`/`OPTIONS` by default; `AtomicWriteMixin` does not wrap coroutine handlers in `transaction.atomic`. Why: a sync island wedged a service on probe hang-ups (PR #13); an async `process_view` broke Sentry (PR #14); a 504 mid-write makes a retry write twice. Check: `rg -n "async_capable|process_view|safe_methods|iscoroutinefunction" <changed file>`; `tests/test_obs_otel_middleware.py`, `tests/test_obs_otel_sentry.py`, `tests/test_asgi_timeout.py`.
- INV-10 Background work never runs on the request path and never raises into it: registration runs on the thread `trigger_service_registration` starts, the heartbeat on the daemon `_HeartbeatThread` bound at import; heartbeat and discovery failures log at WARNING; `discovery.py` blocks only on the first lookup and keeps its last answer through a failed fetch. `frontend_origins()` feeds CORS and CSRF trust, so it admits only `kind == "frontend"` entries. Why: a registry outage must not fail requests or page from every pod. Check: `rg -n "Thread|logger\.(error|exception)|urlopen" netix_backend/asgi/registration.py netix_backend/discovery.py`.
- INV-11 `configure_sentry` imports `sentry_sdk` only inside the function, always adds the Redis integration to `disabled_integrations`, keeps `environment` required with no default, and keeps the interactive-shell guard on by default. Why: Sentry's Redis wrapper leaked spans in every service (PR #12). Check: `git diff <base> -- netix_backend/observability/sentry.py`; `tests/test_obs_sentry.py`.
- INV-12 New code reaches 100% line and branch coverage. Why: pytest addopts set `--cov-fail-under=100 --cov-branch`, so CI fails on one uncovered branch; `# pragma: no cover` is not a fix. Check: each new `if`/`except` has a test.

## Quality checks
- Q-1 A new public name is added to the module's `__all__` and to the README Layout table; a removed or renamed public name keeps a compatibility alias or is a major bump.
- Q-2 A test for tenant behaviour uses a non-zero organization and a non-superuser identity. `DEFAULT_ENVOY_IDENTITY` and `platform_test_identity()` are org 0 and superuser, which bypass every tenant check.
- Q-3 Settings and env are read at call time (`getattr(settings, ...)` inside the function, `statement_timeout_ms()`), not frozen at import, so consumer `override_settings` and monkeypatching work.
- Q-4 A request value parsed with `int(...)` raises DRF `ValidationError` (400), as in `superuser_target_organization_id`, not an uncaught 500.
- Q-5 A module-level cache or latch has a reset function for tests (`reset_client_cache`, `reset_discovery_cache`, `reset_for_tests`).
- Q-6 Env parsing uses `netix_backend/env.py` helpers (`env_bool`, `env_int`, `env_first`) rather than raw `os.environ` truthiness.

## Cross-repo contracts
- Every backend service pins this package as a git tag with extras in its `pyproject.toml` and inherits the `netix` prospector profile; removing a public name or extra breaks them on the next bump.
- The `{"status_code": number, "messages": string[]}` envelope and the `NETIX_ERRORS_DB_UNAVAILABLE_503` setting are each service's public error contract; the frontends depend on that shape.
- `netix_backend/asgi/registration.py` and `netix_backend/discovery.py` speak to update-service's registry (the registration `PUT`, `/api/registry/discovery/`, the `X-Service-Registration-Token` header) and read `SERVICE_*` env keys from each service's ConfigMap; renaming one needs the paired update-service change.
- `views.py` and `testing_middleware.py` depend on envoy-pyauth internals (`EnvoyQueryFilter`, `EnvoyObjectOrgOwnership`, `resolve_required_permission`, `envoy_pyauth.middleware._resolve`)

## Verify
Precondition: `uv sync --locked --all-groups --all-extras`. Focused runs need `--no-cov` because addopts enforce 100% coverage.
- `uv run pytest --no-cov tests/test_views.py tests/test_views_aio.py tests/test_org_scope.py` scoping, write pinning, ownership
- `uv run pytest --no-cov tests/test_schema.py tests/test_exceptions.py` docstring leak, error envelope
- `uv run pytest --no-cov tests/test_testing.py tests/test_testing_middleware.py` pytest plugin
- `uv run pytest --no-cov tests/test_obs_otel_middleware.py tests/test_asgi_timeout.py tests/test_discovery.py` ASGI and background paths
- `uv run pytest -q` full suite with the coverage gate
- `uv run ruff check . && uv run ruff format --check .`; `uv run mypy netix_backend --config-file pyproject.toml`; `uv run prospector --without-tool pylint --max-line-length 120`

## Do not flag
- `target-version = "py313"` for ruff: deliberate, py314 formatting strips parens from `except (A, B):`.
- `# type: ignore[misc]` on mixin `super()` calls and `cast(...)` around envoy-pyauth results (no `py.typed`).
- `org_ownership = "legacy_open"`: an opt-in for services not yet on strict ownership.
- `SuperuserOrgScopeMixin.perform_create`/`perform_update` calling `serializer.save` directly, bypassing `pin_and_reject`: documented and deliberate.
- `"bogus"` in `_UNRESOLVED_ORGANIZATIONS`; the int-cast f-string `SET statement_timeout` in `db_timeout.py`; `SET` of `0` for migration commands.
- `BaseModel.save` raising `ValidationError` on `IntegrityError`; superseded helpers `netix_test_settings`, `sqlite_databases`.
- Placeholder secrets in `TEST_ENV_DEFAULTS`; `uv.lock`.
