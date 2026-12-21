"""Tests for the vendored OTel bootstrap, the failure modes it guards are silent ones."""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
from contextlib import contextmanager
from types import ModuleType
from unittest import mock

import pytest

from netix_backend.observability import otel
from netix_backend.observability.logging import TRACE_ID_FIELDS

DJANGO_INSTRUMENTOR = "opentelemetry.instrumentation.django.DjangoInstrumentor"
LOGGING_INSTRUMENTOR = "opentelemetry.instrumentation.logging.LoggingInstrumentor"


@contextmanager
def module_missing(*names: str):
    """Make importing *names* raise ImportError, the way a service without the [otel] extra sees it."""
    sentinel = object()
    saved = {name: sys.modules.get(name, sentinel) for name in names}
    for name in names:
        sys.modules[name] = None
    try:
        yield
    finally:
        for name, module in saved.items():
            if module is sentinel:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


@pytest.fixture(autouse=True)
def clean_env():
    """Isolate each test from OTEL_* leaking in from the developer's shell."""
    saved = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith(("OTEL_", "NETIX_OTEL"))}
    yield
    for k in list(os.environ):
        if k.startswith(("OTEL_", "NETIX_OTEL")):
            del os.environ[k]
    os.environ.update(saved)


@pytest.fixture(autouse=True)
def clean_latch():
    """Reset the process latch through the public helper instead of reloading a shared library module."""
    otel.reset_for_tests()
    yield
    otel.reset_for_tests()


@pytest.fixture
def instrumented():
    """Patch everything configure() reaches for, so no global provider or instrumentation survives the test."""
    with (
        mock.patch(DJANGO_INSTRUMENTOR) as django,
        mock.patch(LOGGING_INSTRUMENTOR) as logging_i,
        mock.patch.object(otel, "_init_sdk") as init_sdk,
        mock.patch.object(otel, "_instrument_optional") as instrument_optional,
    ):
        yield mock.Mock(django=django, logging=logging_i, init_sdk=init_sdk, instrument_optional=instrument_optional)


class TestEndpointGate:
    """Default is ON per the OTel spec, but only when a collector endpoint is actually configured."""

    def test_off_without_endpoint(self, instrumented):
        assert otel.configure("svc") is False
        instrumented.django.assert_not_called()
        assert otel.is_configured() is False
        assert "OTEL_SERVICE_NAME" not in os.environ

    def test_on_with_endpoint(self, instrumented):
        os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = "http://collector:4317"
        assert otel.configure("svc") is True
        assert otel.is_configured() is True

    def test_console_exporter_needs_no_endpoint(self, instrumented):
        os.environ["OTEL_TRACES_EXPORTER"] = "console"
        assert otel.configure("svc") is True


class TestExplicitOptOut:
    @pytest.mark.parametrize("value", ["true", "TRUE", "True", "1", "yes", "  true  "])
    def test_disabled_values(self, instrumented, value):
        os.environ["OTEL_SDK_DISABLED"] = value
        os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = "http://collector:4317"
        assert otel.configure("svc") is False
        instrumented.django.assert_not_called()

    def test_a_false_value_leaves_tracing_on(self, instrumented):
        os.environ["OTEL_SDK_DISABLED"] = "false"
        os.environ["OTEL_TRACES_EXPORTER"] = "console"
        assert otel.configure("svc") is True


class TestEnabled:
    @pytest.fixture(autouse=True)
    def enable(self):
        """Console exporter: enabled path with no OTLP endpoint or gRPC channel in tests."""
        os.environ["OTEL_TRACES_EXPORTER"] = "console"

    def test_instruments_django_logging_and_db_after_sdk_init(self, instrumented, caplog):
        """SDK init must precede instrumentors so they bind a real TracerProvider instead of no-op spans."""
        order: list[str] = []
        instrumented.init_sdk.side_effect = lambda exporter: order.append(f"init_sdk:{exporter}")
        instrumented.django.return_value.instrument.side_effect = lambda: order.append("django")
        instrumented.logging.return_value.instrument.side_effect = lambda **kw: order.append("logging")

        with caplog.at_level(logging.INFO, logger="netix_backend.observability.otel"):
            assert otel.configure("svc") is True

        assert order == ["init_sdk:console", "django", "logging"]
        instrumented.logging.return_value.instrument.assert_called_once_with(
            set_logging_format=False, inject_trace_context=True
        )
        instrumented.instrument_optional.assert_any_call(
            "opentelemetry.instrumentation.psycopg", "PsycopgInstrumentor", "psycopg"
        )
        for field in TRACE_ID_FIELDS:
            assert field in caplog.text
        assert otel.is_configured() is True

    def test_log_correlation_can_be_turned_off(self, instrumented):
        os.environ["OTEL_PYTHON_LOG_CORRELATION"] = "FALSE"
        otel.configure("svc")
        instrumented.logging.return_value.instrument.assert_called_once_with(
            set_logging_format=False, inject_trace_context=False
        )

    @pytest.mark.parametrize(
        ("preset", "arg", "expected"),
        [
            ("from-configmap", "from-code", "from-configmap"),
            (None, "from-code", "from-code"),
            (None, None, None),
        ],
    )
    def test_service_name_precedence(self, instrumented, preset, arg, expected):
        if preset is not None:
            os.environ["OTEL_SERVICE_NAME"] = preset
        otel.configure(arg)
        assert os.environ.get("OTEL_SERVICE_NAME") == expected

    def test_idempotent_until_reset(self, instrumented):
        """asgi.py and manage.py both call configure() unconditionally, so the second call must not re-instrument."""
        assert otel.configure("svc") is True
        assert otel.configure("svc") is False
        instrumented.django.return_value.instrument.assert_called_once()
        otel.reset_for_tests()
        assert otel.is_configured() is False
        assert otel.configure("svc") is True

    def test_db_instrumentation_can_be_disabled(self, instrumented):
        os.environ["NETIX_OTEL_DB"] = "FALSE"
        otel.configure("svc")
        calls = [call.args for call in instrumented.instrument_optional.call_args_list]
        modules = [module for module, _, _ in calls]
        assert "opentelemetry.instrumentation.psycopg" not in modules
        assert ("opentelemetry.instrumentation.redis", "RedisInstrumentor", "redis") in calls
        assert ("opentelemetry.instrumentation.httpx", "HTTPX2ClientInstrumentor", "httpx2") in calls
        assert ("opentelemetry.instrumentation.httpx", "HTTPXClientInstrumentor", "httpx") in calls


class TestAsgiSupport:
    """ASGI support is an extra of the django instrumentation; missing it silently untraces every uvicorn request."""

    def test_django_middleware_reports_asgi_supported(self):
        from opentelemetry.instrumentation.django.middleware import otel_middleware

        supported = getattr(otel_middleware, "_is_asgi_supported", None)
        if supported is None:
            pytest.skip("instrumentation no longer exposes _is_asgi_supported")
        assert supported is True

    def test_missing_asgi_support_is_loud_but_not_fatal(self, instrumented, caplog):
        os.environ["OTEL_TRACES_EXPORTER"] = "console"
        with caplog.at_level(logging.ERROR), module_missing("opentelemetry.instrumentation.asgi"):
            assert otel.configure("svc") is True
        assert "will NOT be traced" in caplog.text


class TestDegradesWithoutTheExtra:
    """The whole point of the [otel] extra: a service that skips it still imports and boots."""

    def test_configure_returns_false_when_instrumentation_is_missing(self, caplog):
        os.environ["OTEL_TRACES_EXPORTER"] = "console"
        with caplog.at_level(logging.WARNING), module_missing("opentelemetry.instrumentation.django"):
            assert otel.configure("svc") is False
        assert "netix-backend[otel]" in caplog.text
        assert otel.is_configured() is False


class TestInitSdk:
    def test_leaves_a_provider_someone_else_installed(self):
        from opentelemetry.sdk.trace import TracerProvider

        with mock.patch("opentelemetry.trace.get_tracer_provider", return_value=TracerProvider()):
            assert otel._init_sdk("console") is False

    def test_exporter_none_installs_nothing(self):
        with (
            mock.patch("opentelemetry.trace.get_tracer_provider", return_value=object()),
            mock.patch("opentelemetry.trace.set_tracer_provider") as set_provider,
        ):
            assert otel._init_sdk("none") is False
            set_provider.assert_not_called()

    @pytest.mark.parametrize(
        ("exporter_name", "target"),
        [
            ("console", "opentelemetry.sdk.trace.export.ConsoleSpanExporter"),
            ("otlp", "opentelemetry.exporter.otlp.proto.grpc.trace_exporter.OTLPSpanExporter"),
        ],
    )
    def test_installs_selected_exporter(self, exporter_name, target):
        with (
            mock.patch("opentelemetry.trace.get_tracer_provider", return_value=object()),
            mock.patch("opentelemetry.trace.set_tracer_provider") as set_provider,
            mock.patch(target) as exporter,
            mock.patch("opentelemetry.sdk.trace.export.BatchSpanProcessor") as processor,
        ):
            assert otel._init_sdk(exporter_name) is True
            exporter.assert_called_once_with()
            processor.assert_called_once_with(exporter.return_value)
            set_provider.assert_called_once()


class TestSamplerKwargs:
    def test_uses_the_env_sampler(self):
        os.environ["OTEL_TRACES_SAMPLER"] = "always_off"
        kwargs = otel._sampler_kwargs()
        assert type(kwargs["sampler"]).__name__ == "StaticSampler"

    def test_falls_back_when_the_private_sdk_symbol_disappears(self, monkeypatch, caplog):
        """_get_from_env_or_default is private SDK API; the library must not break when a 1.x bump drops it."""
        import opentelemetry.sdk.trace.sampling as sampling

        monkeypatch.delattr(sampling, "_get_from_env_or_default")
        with caplog.at_level(logging.WARNING):
            assert otel._sampler_kwargs() == {}
        assert "_get_from_env_or_default" in caplog.text


class TestInstrumentOptional:
    def test_instruments_when_available(self):
        module = ModuleType("netix_fake_instrumentation")
        module.FakeInstrumentor = mock.Mock()
        with mock.patch.dict(sys.modules, {"netix_fake_instrumentation": module}):
            otel._instrument_optional("netix_fake_instrumentation", "FakeInstrumentor", "os")
        module.FakeInstrumentor.return_value.instrument.assert_called_once_with()

    def test_swallows_import_error(self, caplog):
        with caplog.at_level(logging.DEBUG, logger="netix_backend.observability.otel"):
            otel._instrument_optional("opentelemetry.instrumentation.does_not_exist", "Nope", "os")
        assert "unavailable" in caplog.text

    def test_a_raising_instrumentor_does_not_kill_boot(self, caplog):
        module = ModuleType("netix_broken_instrumentation")
        module.BrokenInstrumentor = mock.Mock(side_effect=RuntimeError("instrument failed"))
        with (
            mock.patch.dict(sys.modules, {"netix_broken_instrumentation": module}),
            caplog.at_level(logging.ERROR),
        ):
            otel._instrument_optional("netix_broken_instrumentation", "BrokenInstrumentor", "os")
        assert "failed to instrument" in caplog.text

    def test_skips_httpx_without_error_while_instrumenting_httpx2(self, caplog):
        """Services on httpx2 without httpx must skip HTTPXClientInstrumentor cleanly without ERROR logs."""
        from opentelemetry.instrumentation.httpx import HTTPX2ClientInstrumentor, HTTPXClientInstrumentor

        real_find_spec = importlib.util.find_spec

        def fake_find_spec(name: str, package: str | None = None):
            if name == "httpx":
                return None
            return real_find_spec(name, package)

        httpx2_instrumentor = HTTPX2ClientInstrumentor()
        httpx_instrumentor = HTTPXClientInstrumentor()
        try:
            with (
                mock.patch.object(importlib.util, "find_spec", side_effect=fake_find_spec),
                caplog.at_level(logging.DEBUG),
            ):
                otel._instrument_optional("opentelemetry.instrumentation.httpx", "HTTPX2ClientInstrumentor", "httpx2")
                otel._instrument_optional("opentelemetry.instrumentation.httpx", "HTTPXClientInstrumentor", "httpx")

            assert httpx2_instrumentor.is_instrumented_by_opentelemetry is True
            assert httpx_instrumentor.is_instrumented_by_opentelemetry is False
            assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
            assert "httpx not installed, skipping HTTPXClientInstrumentor" in caplog.text
        finally:
            if httpx2_instrumentor.is_instrumented_by_opentelemetry:
                httpx2_instrumentor.uninstrument()
            if httpx_instrumentor.is_instrumented_by_opentelemetry:
                httpx_instrumentor.uninstrument()
