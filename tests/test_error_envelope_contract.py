"""The shared error-envelope contract, run against this library's own settings and against broken wiring."""

from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from django.test import override_settings

from netix_backend.django.testing import ErrorEnvelopeContract


class TestEnvelopeContract(ErrorEnvelopeContract):
    """The default knobs, the way most services subclass it."""


class TestEnvelopeContractWith503(ErrorEnvelopeContract):
    """The opt-in database 503, the way a service with NETIX_ERRORS_DB_UNAVAILABLE_503 configures it."""

    database_errors_answer_503 = True

    @pytest.fixture(autouse=True)
    def _opt_in(self) -> Iterator[None]:
        with override_settings(NETIX_ERRORS_DB_UNAVAILABLE_503=True):
            yield


class _Unwired(ErrorEnvelopeContract):
    def rest_framework_settings(self) -> Mapping[str, Any]:
        return {"EXCEPTION_HANDLER": "rest_framework.views.exception_handler"}


@pytest.mark.parametrize(
    "check",
    [
        "test_nested_validation_keeps_every_message_and_path",
        "test_a_missing_resource_uses_the_envelope",
        "test_a_permission_error_uses_the_envelope",
    ],
)
def test_the_contract_fails_when_the_handler_is_not_configured(check: str) -> None:
    with pytest.raises(AssertionError):
        getattr(_Unwired(), check)()


def test_the_contract_fails_when_the_503_setting_is_missing() -> None:
    contract = ErrorEnvelopeContract()
    contract.database_errors_answer_503 = True  # type: ignore[misc]
    with pytest.raises(Exception, match="connection refused"):
        contract.test_a_database_error()
