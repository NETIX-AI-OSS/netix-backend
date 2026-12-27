"""Tests for the shared exception handler: one envelope, plus the opt-in database 503."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.db import DatabaseError, OperationalError
from django.http import Http404
from django.test import override_settings
from rest_framework import serializers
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
    HTTP404_MESSAGE,
    consistent_messages,
    custom_exception_handler,
)


class ExcWithMessage(Exception):
    """An exception carrying a `.message` attribute, as several services raise."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def stub_drf_handler(monkeypatch: pytest.MonkeyPatch, response: Response | None) -> None:
    """Replace DRF's handler so non-API exceptions can be driven through the envelope."""
    monkeypatch.setattr(exceptions, "exception_handler", lambda exc, context: response)


class TestEnvelope:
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

    @pytest.mark.parametrize("as_dict", [True, False])
    @pytest.mark.filterwarnings("ignore:The list-based error format")
    def test_a_bulk_validation_error_names_the_failing_row(self, as_dict: bool) -> None:
        class Row(serializers.Serializer[Any]):
            email = serializers.EmailField()

        rows = Row(data=[{"email": "a@example.com"}, {"email": "bad"}, {}], many=True)
        with override_settings(REST_FRAMEWORK={"LIST_SERIALIZER_ERRORS_AS_DICT": as_dict}):
            with pytest.raises(ValidationError) as caught:
                rows.is_valid(raise_exception=True)
        response = custom_exception_handler(caught.value, {})
        assert response is not None
        assert response.data == {
            "status_code": 400,
            "messages": ["[1].email: Enter a valid email address.", "[2].email: This field is required."],
        }

    @pytest.mark.parametrize(
        ("detail", "messages"),
        [
            (["first", "second"], ["first", "second"]),
            ([{"message": "bad row"}], ["[0]: bad row"]),
            ([{"tags": [{"name": ["bad"]}]}], ["[0].tags[0].name: bad"]),
            ([["bad"], {"name": "bad"}], ["[0]: bad", "[1].name: bad"]),
            ({1: {"email": ["bad"]}}, ["[1].email: bad"]),
            ({"tags": {0: ["bad"]}}, ["tags[0]: bad"]),
        ],
    )
    def test_list_errors_index_rows_but_not_plain_messages(self, detail: Any, messages: list[str]) -> None:
        assert consistent_messages(ValidationError(detail)) == messages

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
            (ValidationError("invalid field"), 400, ["invalid field"]),
            (NotAuthenticated(), 401, ["Authentication credentials were not provided."]),
            (PermissionDenied(), 403, ["You do not have permission to perform this action."]),
            (NotFound(), 404, ["Not found."]),
            (Http404("nope"), 404, [HTTP404_MESSAGE]),
            (MethodNotAllowed("GET"), 405, ['Method "GET" not allowed.']),
            (Throttled(), 429, ["Request was throttled."]),
            (APIException(detail="generic failure"), 500, ["generic failure"]),
        ],
    )
    def test_every_status_answers_with_a_json_array(self, exc: Exception, status: int, messages: list[str]) -> None:
        response = custom_exception_handler(exc, {})
        assert response is not None
        assert response.status_code == status
        assert response.data == {"status_code": status, "messages": messages}
        assert b'"messages":["' in JSONRenderer().render(response.data)

    @pytest.mark.parametrize("exc", [RuntimeError("boom"), DatabaseError("connection refused")])
    def test_unhandled_exceptions_return_none_by_default(self, exc: Exception) -> None:
        assert custom_exception_handler(exc, {}) is None


class TestDatabaseUnavailable:
    """The opt-in 503 carries the same array envelope as every other error."""

    @pytest.fixture(autouse=True)
    def _pins(self) -> Iterator[None]:
        with override_settings(NETIX_ERRORS_DB_UNAVAILABLE_503=True):
            yield

    @pytest.mark.parametrize("exc", [DatabaseError("connection refused"), OperationalError("server closed")])
    def test_database_errors_return_503(self, exc: Exception) -> None:
        response = custom_exception_handler(exc, {})
        assert response is not None
        assert response.status_code == 503
        assert response.data == {"status_code": 503, "messages": [DB_UNAVAILABLE_MESSAGE]}

    def test_other_unhandled_exceptions_still_return_none(self) -> None:
        assert custom_exception_handler(RuntimeError("boom"), {}) is None

    def test_handled_database_error_keeps_the_drf_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stub_drf_handler(monkeypatch, Response({}, status=400))
        response = custom_exception_handler(DatabaseError("bad sql"), {})
        assert response is not None
        assert response.status_code == 400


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
