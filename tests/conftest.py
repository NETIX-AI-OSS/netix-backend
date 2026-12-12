"""Shared session-scoped fixtures for the test suite."""

from __future__ import annotations

from typing import Any

import pytest


@pytest.fixture(scope="session")
def openapi_schema() -> Any:
    """Generate the OpenAPI schema for tests.urls once per session instead of per test file."""
    from drf_spectacular.generators import SchemaGenerator

    return SchemaGenerator(urlconf="tests.urls").get_schema(request=None, public=True)
