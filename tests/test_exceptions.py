"""Tests for the shared exception handler, its flatteners and every settings knob."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError, OperationalError
from django.http import Http404
from django.test import override_settings
from rest_framework.exceptions import (
    APIException,
    MethodNotAllowed,
    NotAuthenticated,
    NotFound,
    PermissionDenied,
    Throttled,
    ValidationError,
)
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from netix_backend.django import exceptions
from netix_backend.django.exceptions import (
    DB_UNAVAILABLE_MESSAGE,
    FLATTENERS,
    HTTP404_MESSAGE,
    build_messages,
    consistent_messages,
    custom_exception_handler,
    first_error,
    flatten_first_error,
    flatten_keyed,
    flatten_nested,
    flatten_sequence,
    flatten_template,
    render_messages,
    resolve_flattener,
)

STORMBREAKER_PINS = {
    "NETIX_ERRORS_STRINGIFIED": False,
    "NETIX_ERRORS_HTTP404_AS_LIST": False,
    "NETIX_ERRORS_NON_VALIDATION_AS_LIST": False,
}


class ExcWithMessage(Exception):
    """An exception carrying a `.message` attribute, as several NETIX services raise."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def stub_drf_handler(monkeypatch: pytest.MonkeyPatch, response: Response | None) -> None:
    """Replace DRF's handler so non-API exceptions can be driven through the envelope."""
    monkeypatch.setattr(exceptions, "exception_handler", lambda exc, context: response)


@pytest.mark.parametrize(
    ("fn", "payload", "expected"),
    [
        # flatten_template
        (flatten_template, "boom", ["boom"]),
        (flatten_template, {"message": ["one", "two"]}, ["one"]),
        (flatten_template, {"message": "one"}, ["one"]),
        (flatten_template, {"message": []}, ["{'message': []}"]),
        (flatten_template, {"other": ["x"]}, ["{'other': ['x']}"]),
        (flatten_template, 7, ["7"]),
        # flatten_keyed
        (flatten_keyed, "boom", ["boom"]),
        (flatten_keyed, {"message": ["one", "two"]}, ["one", "two"]),
        (flatten_keyed, {"message": 5}, ["5"]),
        (flatten_keyed, {"name": ["required"], "age": "bad"}, ["name - ['required']", "age - bad"]),
        (flatten_keyed, 7, ["7"]),
        # flatten_first_error
        (flatten_first_error, "boom", ["boom"]),
        (flatten_first_error, {"message": ["one", "two"]}, ["one"]),
        (flatten_first_error, {"name": [{"inner": ["bad"]}]}, ["name - inner: bad"]),
        (flatten_first_error, 7, ["7"]),
        # flatten_nested
        (flatten_nested, "boom", ["boom"]),
        (flatten_nested, {"field": ["error"], "nested": {"child": ["invalid"]}}, ["field: error", "child: invalid"]),
        (flatten_nested, {"field": "error"}, ["field: error"]),
        (flatten_nested, 7, ["7"]),
        # flatten_sequence
        (flatten_sequence, "boom", ["boom"]),
        (flatten_sequence, {"message": ["one", "two"]}, ["one"]),
        (flatten_sequence, {"other": 1}, ["{'other': 1}"]),
        (flatten_sequence, [{"message": ["a"]}, ("b",)], ["a", "b"]),
        (flatten_sequence, 7, ["7"]),
    ],
)
def test_flatteners(fn: Callable[[Any], list[str]], payload: Any, expected: list[str]) -> None:
    assert fn(payload) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (["a", "b"], "a"),
        ([], ""),
        ({"child": ["invalid"], "other": "x"}, "child: invalid, other: x"),
        ("invalid", "invalid"),
    ],
)
def test_first_error(value: Any, expected: str) -> None:
    assert first_error(value) == expected


class TestResolveFlattener:
    def test_registry_and_resolution(self) -> None:
        assert sorted(FLATTENERS) == ["first_error", "keyed", "nested", "sequence", "template"]
        assert resolve_flattener() is flatten_template
        assert resolve_flattener("nested") is flatten_nested

    @override_settings(NETIX_ERRORS_FLATTENER="keyed")
    def test_reads_settings_lazily(self) -> None:
        assert resolve_flattener() is flatten_keyed

    def test_unknown_name_is_a_configuration_error(self) -> None:
        with pytest.raises(ImproperlyConfigured, match="bogus"):
            resolve_flattener("bogus")


@pytest.mark.parametrize(
    ("exc", "kwargs", "expected"),
    [
        (
            ValidationError({"field": ["error"], "nested": {"child": ["invalid"]}}),
            {"flattener": "nested"},
            ["field: error", "child: invalid"],
        ),
        (ValidationError("bad"), {"flattener": flatten_keyed}, ["bad"]),
        (ValidationError("bad"), {}, ["bad"]),
        (Http404("No Widget matches the given query."), {}, [HTTP404_MESSAGE]),
        (APIException(detail="generic failure"), {}, ["generic failure"]),
        (ExcWithMessage("oops"), {}, ["oops"]),
        (RuntimeError("kaboom"), {}, ["kaboom"]),
        (APIException(detail=["a", "b"]), {}, ["a", "b"]),
        (APIException(detail={"field": "bad"}), {}, ["field: bad"]),
    ],
)
def test_build_messages(exc: Exception, kwargs: dict[str, Any], expected: list[str]) -> None:
    assert build_messages(exc, **kwargs) == expected


@pytest.mark.parametrize(
    ("messages", "kwargs", "settings_override", "expected"),
    [
        (["invalid field"], {}, {}, "['invalid field']"),
        (["invalid field"], {}, {"NETIX_ERRORS_STRINGIFIED": False}, ["invalid field"]),
        (["a"], {"stringified": False}, {}, ["a"]),
        (["a", "b"], {"as_list": False}, {}, "a"),
        ([], {"as_list": False}, {}, ""),
    ],
)
def test_render_messages(
    messages: list[str], kwargs: dict[str, Any], settings_override: dict[str, Any], expected: Any
) -> None:
    with override_settings(**settings_override):
        assert render_messages(messages, **kwargs) == expected


class TestEnvelopeDefaults:
    """The defaults must reproduce today's backend-template wire shape."""

    @pytest.mark.parametrize(
        ("exc", "status", "messages"),
        [
            (ValidationError("invalid field"), 400, "['invalid field']"),
            (Http404("nope"), 404, f"['{HTTP404_MESSAGE}']"),
            (NotAuthenticated(), 401, "Authentication credentials were not provided."),
            (PermissionDenied(), 403, "You do not have permission to perform this action."),
        ],
    )
    def test_default_envelope_shapes(self, exc: Exception, status: int, messages: str) -> None:
        response = custom_exception_handler(exc, {})
        assert response is not None
        assert response.status_code == status
        assert response.data == {"status_code": status, "messages": messages}

    @override_settings(NETIX_ERRORS_NON_VALIDATION_AS_LIST=True)
    def test_non_validation_list_shape_is_opt_in(self) -> None:
        response = custom_exception_handler(NotAuthenticated(), {})
        assert response is not None
        assert response.data["messages"] == "['Authentication credentials were not provided.']"

    @pytest.mark.parametrize("exc", [RuntimeError("boom"), DatabaseError("connection refused")])
    def test_unhandled_exceptions_return_none_by_default(self, exc: Exception) -> None:
        assert custom_exception_handler(exc, {}) is None


class TestStormbreakerUnionPins:
    """The exact seven vectors pinned by stormbreaker_backend/api/tests/test_utils.py."""

    @pytest.fixture(autouse=True)
    def _pins(self) -> Iterator[None]:
        with override_settings(**STORMBREAKER_PINS):
            yield

    @pytest.mark.parametrize(
        ("exc", "status", "expected_messages"),
        [
            (ValidationError("bad"), 400, ["bad"]),
            (ValidationError({"message": ["boom"]}), 400, ["boom"]),
            (ValidationError({"other": ["x"]}), 400, ["{'other': ['x']}"]),
            (ExcWithMessage("oops"), 500, "oops"),
            (NotAuthenticated(), 401, "Authentication credentials were not provided."),
            (Http404("No Tag matches the given query."), 404, HTTP404_MESSAGE),
        ],
    )
    def test_pinned_vectors(
        self, monkeypatch: pytest.MonkeyPatch, exc: Exception, status: int, expected_messages: Any
    ) -> None:
        stub_drf_handler(monkeypatch, Response({}, status=status))
        handled = custom_exception_handler(exc, {})
        assert handled is not None
        assert handled.data == {"status_code": status, "messages": expected_messages}

    @pytest.mark.parametrize(
        ("exc", "status"),
        [
            (NotAuthenticated(), 401),
            (PermissionDenied(), 403),
            (NotFound(), 404),
            (MethodNotAllowed("GET"), 405),
            (Throttled(), 429),
            (Http404("nope"), 404),
        ],
    )
    def test_payload_is_json_renderable(self, monkeypatch: pytest.MonkeyPatch, exc: Exception, status: int) -> None:
        stub_drf_handler(monkeypatch, Response({}, status=status))
        handled = custom_exception_handler(exc, {})
        assert handled is not None
        rendered = JSONRenderer().render(handled.data)
        assert b'"status_code"' in rendered
        assert isinstance(handled.data["messages"], str)


class TestArrayEnvelope:
    """update-service pins messages as a real JSON array."""

    @pytest.fixture(autouse=True)
    def _pins(self) -> Iterator[None]:
        with override_settings(NETIX_ERRORS_STRINGIFIED=False):
            yield

    @pytest.mark.parametrize(
        ("exc", "expected"),
        [
            (ValidationError("invalid field"), ["invalid field"]),
            (ValidationError({"message": ["field required"]}), ["field required"]),
        ],
    )
    def test_validation_error_messages_is_a_list(self, exc: ValidationError, expected: list[str]) -> None:
        response = custom_exception_handler(exc, {})
        assert response is not None
        assert response.data["messages"] == expected

    def test_exception_without_message_attribute_is_serialisable(self) -> None:
        response = custom_exception_handler(APIException(detail="generic failure"), {})
        assert response is not None
        assert not isinstance(response.data["messages"], Exception)
        json.dumps(response.data)


class TestDatabaseUnavailable:
    """cafm-backend pins a 503 with a BARE STRING message."""

    @pytest.fixture(autouse=True)
    def _pins(self) -> Iterator[None]:
        with override_settings(NETIX_ERRORS_DB_UNAVAILABLE_503=True):
            yield

    @pytest.mark.parametrize("exc", [DatabaseError("connection refused"), OperationalError("server closed")])
    def test_database_errors_return_503(self, exc: Exception) -> None:
        response = custom_exception_handler(exc, {})
        assert response is not None
        assert response.status_code == 503
        assert response.data == {"status_code": 503, "messages": DB_UNAVAILABLE_MESSAGE}

    def test_other_unhandled_exceptions_still_return_none(self) -> None:
        assert custom_exception_handler(RuntimeError("boom"), {}) is None

    def test_handled_database_error_keeps_the_drf_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stub_drf_handler(monkeypatch, Response({}, status=400))
        response = custom_exception_handler(DatabaseError("bad sql"), {})
        assert response is not None
        assert response.status_code == 400


class TestConsistentEnvelope:
    """The new contract is opt-in until every frontend can parse JSON arrays."""

    @pytest.fixture(autouse=True)
    def _pins(self) -> Iterator[None]:
        with override_settings(
            NETIX_ERRORS_CONSISTENT_ENVELOPE=True,
            NETIX_ERRORS_STRINGIFIED=True,
            NETIX_ERRORS_FLATTENER="keyed",
            NETIX_ERRORS_NON_VALIDATION_AS_LIST=False,
            NETIX_ERRORS_HTTP404_AS_LIST=False,
            NETIX_ERRORS_DB_UNAVAILABLE_503=True,
        ):
            yield

    def test_nested_validation_error_keeps_field_path_and_every_message(self) -> None:
        exc = ValidationError(
            {"name": ["required", "invalid"], "members": [{"email": ["bad address"]}, {"email": ["missing"]}]}
        )
        response = custom_exception_handler(exc, {})
        assert response is not None
        assert response.data == {
            "status_code": 400,
            "messages": [
                "name: required",
                "name: invalid",
                "members[0].email: bad address",
                "members[1].email: missing",
            ],
        }

    def test_generic_message_key_is_not_treated_as_a_field(self) -> None:
        response = custom_exception_handler(ValidationError({"message": ["first", "second"]}), {})
        assert response is not None
        assert response.data == {"status_code": 400, "messages": ["first", "second"]}

    def test_empty_values_and_non_drf_fallbacks(self) -> None:
        exc = RuntimeError("ignored")
        exc.detail = {"name": ["", None, "required"]}
        assert consistent_messages(exc) == ["name: required"]
        assert consistent_messages(ExcWithMessage("oops")) == ["oops"]
        assert consistent_messages(RuntimeError("kaboom")) == ["kaboom"]

    @pytest.mark.parametrize(
        ("exc", "status", "messages"),
        [
            (NotAuthenticated(), 401, ["Authentication credentials were not provided."]),
            (PermissionDenied(), 403, ["You do not have permission to perform this action."]),
            (Http404("nope"), 404, [HTTP404_MESSAGE]),
            (APIException(detail="generic failure"), 500, ["generic failure"]),
            (DatabaseError("connection refused"), 503, [DB_UNAVAILABLE_MESSAGE]),
        ],
    )
    def test_non_validation_envelopes_are_arrays(self, exc: Exception, status: int, messages: list[str]) -> None:
        response = custom_exception_handler(exc, {})
        assert response is not None
        assert response.data == {"status_code": status, "messages": messages}
        assert response.status_code == status


@pytest.mark.parametrize(
    ("overrides", "exc", "expected"),
    [
        ({"NETIX_ERRORS_FLATTENER": "first_error"}, ValidationError({"name": "invalid"}), ["name - invalid"]),
        ({"NETIX_ERRORS_FLATTENER": "keyed"}, ValidationError({"name": ["invalid"]}), ["name - ['invalid']"]),
        ({"NETIX_ERRORS_FLATTENER": "sequence"}, ValidationError([{"message": ["bad"]}]), ["bad"]),
        (
            {"NETIX_ERRORS_FLATTENER": "nested"},
            ValidationError({"field": ["error"], "nested": {"child": ["invalid"]}}),
            ["field: error", "child: invalid"],
        ),
        ({"NETIX_ERRORS_HTTP404_AS_LIST": False}, Http404("nope"), HTTP404_MESSAGE),
        ({"NETIX_ERRORS_NON_VALIDATION_AS_LIST": False}, ValidationError("bad"), ["bad"]),
    ],
)
def test_per_repo_flattener_and_knob_pins(overrides: dict[str, Any], exc: Exception, expected: Any) -> None:
    with override_settings(NETIX_ERRORS_STRINGIFIED=False, **overrides):
        response = custom_exception_handler(exc, {})
    assert response is not None
    assert response.data["messages"] == expected


def test_handler_delegates_to_drf_first(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, Any]] = []

    def fake(exc: Exception, context: dict[str, Any]) -> Response:
        calls.append((exc, context))
        return Response({}, status=418)

    monkeypatch.setattr(exceptions, "exception_handler", fake)
    exc = ValidationError("x")
    response = custom_exception_handler(exc, {"view": "v"})
    assert response is not None
    assert calls == [(exc, {"view": "v"})]
    assert response.status_code == 418
