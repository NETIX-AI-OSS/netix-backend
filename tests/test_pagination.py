"""Tests for the shared limit/offset paginators and their request-time settings reads."""

from __future__ import annotations

from typing import Any

import pytest
from django.test import override_settings
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from netix_backend.django.pagination import (
    BaseLimitOffsetPagination,
    BigLimitOffsetPagination,
    NetixLimitOffsetPagination,
    limit_offset_pagination,
)

factory = APIRequestFactory()


def make_request(**params: Any) -> Request:
    return Request(factory.get("/widgets/", params))


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, 1000),
        ({"limit": "25"}, 25),
        ({"limit": "99999"}, 1000),
    ],
)
def test_unprefixed_limits(params: dict[str, Any], expected: int) -> None:
    assert NetixLimitOffsetPagination().get_limit(make_request(**params)) == expected


class TestSettingsDrivenLimits:
    @pytest.mark.parametrize(
        ("paginator_cls", "overrides", "params", "expected"),
        [
            (BaseLimitOffsetPagination, {}, {}, 1000),
            (BaseLimitOffsetPagination, {}, {"limit": "99999"}, 1000),
            (
                BaseLimitOffsetPagination,
                {"NETIX_PAGINATION_DEFAULT_LIMIT": 20, "NETIX_PAGINATION_MAX_LIMIT": 100},
                {},
                20,
            ),
            (
                BaseLimitOffsetPagination,
                {"NETIX_PAGINATION_DEFAULT_LIMIT": 20, "NETIX_PAGINATION_MAX_LIMIT": 100},
                {"limit": "500"},
                100,
            ),
            (BaseLimitOffsetPagination, {"NETIX_PAGINATION_DEFAULT_LIMIT": "42"}, {}, 42),
            (BaseLimitOffsetPagination, {"NETIX_PAGINATION_MAX_LIMIT": None}, {"limit": "99999"}, 99999),
            (BigLimitOffsetPagination, {}, {}, 2000),
            (BigLimitOffsetPagination, {}, {"limit": "99999"}, 10000),
            (
                BigLimitOffsetPagination,
                {"NETIX_BIG_PAGINATION_DEFAULT_LIMIT": 20000, "NETIX_BIG_PAGINATION_MAX_LIMIT": 100000},
                {},
                20000,
            ),
            (
                BigLimitOffsetPagination,
                {"NETIX_BIG_PAGINATION_DEFAULT_LIMIT": 20000, "NETIX_BIG_PAGINATION_MAX_LIMIT": 100000},
                {"limit": "90000"},
                90000,
            ),
        ],
    )
    def test_defaults_and_request_time_settings(
        self,
        paginator_cls: type[NetixLimitOffsetPagination],
        overrides: dict[str, Any],
        params: dict[str, Any],
        expected: int,
    ) -> None:
        with override_settings(**overrides):
            assert paginator_cls().get_limit(make_request(**params)) == expected


class TestFactory:
    def test_pins_limits_names_and_unbounded_max(self) -> None:
        pinned = limit_offset_pagination(default_limit=25, max_limit=100)
        assert issubclass(pinned, NetixLimitOffsetPagination)
        assert pinned.__name__ == "GeneratedLimitOffsetPagination"
        assert pinned().get_limit(make_request()) == 25
        assert pinned().get_limit(make_request(limit="500")) == 100

        named = limit_offset_pagination(default_limit=1000, max_limit=1000, name="SyncExcelLimitOffsetPagination")
        assert named.__name__ == "SyncExcelLimitOffsetPagination"

        unbounded = limit_offset_pagination(default_limit=10, max_limit=None)
        assert unbounded().get_limit(make_request(limit="123456")) == 123456

    def test_setting_prefix_keeps_existing_env_names(self) -> None:
        pagination_class = limit_offset_pagination(default_limit=20, max_limit=100, setting_prefix="PAGINATION")
        with override_settings(PAGINATION_DEFAULT_LIMIT=7, PAGINATION_MAX_LIMIT=9):
            assert pagination_class().get_limit(make_request()) == 7
            assert pagination_class().get_limit(make_request(limit="50")) == 9


def test_end_to_end_slicing_uses_the_request_time_limit() -> None:
    rows = list(range(50))
    paginator = BaseLimitOffsetPagination()
    with override_settings(NETIX_PAGINATION_DEFAULT_LIMIT=5):
        page = paginator.paginate_queryset(rows, make_request(offset="10"))
    assert page == [10, 11, 12, 13, 14]
