"""Tests for the console logging config: the trace-id defaults are what keep logging alive when tracing is off."""

from __future__ import annotations

import logging
import logging.config
import sys

import pytest

from netix_backend.observability.logging import (
    CONSOLE_FORMAT,
    DEFAULT_LOGGERS,
    TRACE_ID_DEFAULTS,
    TRACE_ID_FIELDS,
    ContextFormatter,
    log_context,
    logging_config,
)


def make_record(message: str = "hello", **extra: object) -> logging.LogRecord:
    """A bare LogRecord with optional record attributes, standing in for a real emit."""
    record = logging.LogRecord("svc", logging.INFO, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


class TestTraceCorrelationInvariant:
    """The one thing the 17 copies exist to preserve: a trace id on every line, and no KeyError without one."""

    def test_format_string_references_every_injected_field(self):
        for field in TRACE_ID_FIELDS:
            assert f"%({field})s" in CONSOLE_FORMAT

    def test_defaults_keep_formatting_alive_when_tracing_is_off(self):
        formatter = logging.Formatter(CONSOLE_FORMAT, defaults=dict(TRACE_ID_DEFAULTS))
        assert "trace_id=0 span_id=0" in formatter.format(make_record())


class TestContextFormatter:
    @pytest.mark.parametrize("extra", [{}, log_context(), {"context": "a string"}])
    def test_records_without_mapping_context_are_untouched(self, extra):
        formatter = ContextFormatter("%(message)s")
        assert formatter.format(make_record(**extra)) == "hello"

    def test_context_is_appended_to_the_first_line(self):
        formatter = ContextFormatter("%(message)s")
        record = make_record(**log_context(config_id=7, org=3))
        assert formatter.format(record) == "hello [config_id=7 org=3]"

    def test_context_lands_before_the_traceback(self):
        formatter = ContextFormatter("%(message)s")
        try:
            raise ValueError("boom")
        except ValueError:
            record = make_record(**log_context(job="x"))
            record.exc_info = sys.exc_info()
        first_line, _, remainder = formatter.format(record).partition("\n")
        assert first_line == "hello [job=x]"
        assert "ValueError: boom" in remainder


class TestLoggingConfig:
    def test_defaults_match_the_template_shape(self):
        config = logging_config()
        assert config["version"] == 1
        assert config["disable_existing_loggers"] is False
        assert config["root"] == {"handlers": ["console"], "level": "WARNING"}
        assert config["handlers"] == {"console": {"class": "logging.StreamHandler", "formatter": "console"}}
        assert config["formatters"]["console"]["format"] == CONSOLE_FORMAT
        assert config["formatters"]["console"]["defaults"] == dict(TRACE_ID_DEFAULTS)
        # No formatter class by default: adopting the factory must not silently change the formatter for 14 repos.
        assert "class" not in config["formatters"]["console"]
        assert set(config["loggers"]) == set(DEFAULT_LOGGERS)
        assert config["loggers"]["django"] == {"handlers": ["console"], "propagate": False, "level": "INFO"}

    def test_scalar_overrides_are_passed_through(self):
        config = logging_config(
            root_level="WARN",
            console_format="%(message)s",
            disable_existing_loggers=True,
            loggers={},
        )
        assert config["root"]["level"] == "WARN"
        assert config["formatters"]["console"]["format"] == "%(message)s"
        assert config["disable_existing_loggers"] is True
        assert config["loggers"] == {}

    @pytest.mark.parametrize(
        ("loggers", "name", "expected"),
        [
            ({"tag": "INFO"}, "tag", {"handlers": ["console"], "propagate": False, "level": "INFO"}),
            (
                {"django.db.backends": {"level": "DEBUG", "propagate": True}},
                "django.db.backends",
                {"handlers": ["console"], "propagate": True, "level": "DEBUG"},
            ),
        ],
    )
    def test_logger_entries_accept_bare_level_or_mapping(self, loggers, name, expected):
        assert logging_config(loggers=loggers)["loggers"][name] == expected

    @pytest.mark.parametrize(
        ("formatter_class", "expected"),
        [
            (ContextFormatter, "netix_backend.observability.logging.ContextFormatter"),
            ("app.log_formatters.ContextFormatter", "app.log_formatters.ContextFormatter"),
        ],
    )
    def test_formatter_class_accepts_class_or_dotted_path(self, formatter_class, expected):
        assert logging_config(formatter_class=formatter_class)["formatters"]["console"]["class"] == expected

    def test_trace_defaults_are_copied_not_shared(self):
        config = logging_config()
        config["formatters"]["console"]["defaults"]["otelTraceID"] = "mutated"
        assert TRACE_ID_DEFAULTS["otelTraceID"] == "0"

    def test_the_generated_config_is_a_valid_dictconfig(self):
        root = logging.getLogger()
        saved_handlers, saved_level = root.handlers[:], root.level
        try:
            logging.config.dictConfig(logging_config(loggers={"netix.test": "INFO"}))
            assert logging.getLogger("netix.test").level == logging.INFO
        finally:
            # Put the session's logging back: pytest's capture handlers live on the root logger.
            root.handlers[:] = saved_handlers
            root.setLevel(saved_level)
