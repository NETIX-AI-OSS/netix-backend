"""The four advertising helpers: the kwargs they hand spectacular, and the bytes the generators emit."""

from __future__ import annotations

from typing import Any

import pytest
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.utils import OpenApiParameter

from netix_backend.django.org_scope import ORGANIZATION_QUERY_PARAM
from netix_backend.django.org_scope_schema import (
    SUPERUSER_ORG_SCOPE_ACTIONS,
    superuser_org_scope_autoschema,
    superuser_org_scope_parameter,
    superuser_org_scope_parameter_dict,
    superuser_org_scope_schema,
)
from tests.urls import SUPERUSER_ORG_DESCRIPTION

DESCRIPTION = "Target organization id for a super-admin acting across organizations."


def emitted(schema: Any, prefix: str) -> list[dict[str, Any]]:
    """Every ``organization`` parameter block spectacular emitted under ``prefix``."""
    blocks = []
    for path, operations in schema["paths"].items():
        if not path.startswith(prefix):
            continue
        for operation in operations.values():
            blocks += [p for p in operation.get("parameters", []) if p["name"] == ORGANIZATION_QUERY_PARAM]
    return blocks


def test_parameter_and_raw_dict_shapes_and_name_override() -> None:
    parameter = superuser_org_scope_parameter(description=DESCRIPTION)
    assert (parameter.name, parameter.type, parameter.location, parameter.required, parameter.description) == (
        ORGANIZATION_QUERY_PARAM,
        int,
        OpenApiParameter.QUERY,
        False,
        DESCRIPTION,
    )
    assert superuser_org_scope_parameter(description=DESCRIPTION, name="org").name == "org"

    # Order, the required key and the integer schema are all load-bearing: viz appends this verbatim.
    raw = superuser_org_scope_parameter_dict(description=DESCRIPTION)
    assert list(raw) == ["name", "required", "in", "description", "schema"]
    assert raw == {
        "name": ORGANIZATION_QUERY_PARAM,
        "required": False,
        "in": "query",
        "description": DESCRIPTION,
        "schema": {"type": "integer"},
    }
    assert superuser_org_scope_parameter_dict(description=DESCRIPTION, name="org")["name"] == "org"


def test_the_class_decorator_accepts_explicit_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr("drf_spectacular.utils.extend_schema_view", lambda **kwargs: captured.update(kwargs))
    superuser_org_scope_schema("list", "retrieve", description=DESCRIPTION)
    assert tuple(captured) == ("list", "retrieve")


def test_the_autoschema_appends_to_a_custom_base() -> None:
    class Base(AutoSchema):
        def get_override_parameters(self) -> list[Any]:
            return ["from-base"]

    generated = superuser_org_scope_autoschema(description=DESCRIPTION, base=Base, name="org")
    parameters = generated().get_override_parameters()
    assert issubclass(generated, Base)
    assert parameters[0] == "from-base"
    assert (parameters[1].name, parameters[1].description) == ("org", DESCRIPTION)


@pytest.mark.parametrize(
    "helper",
    [
        superuser_org_scope_parameter,
        superuser_org_scope_schema,
        superuser_org_scope_autoschema,
        superuser_org_scope_parameter_dict,
    ],
)
def test_no_helper_supplies_a_description(helper: Any) -> None:
    # The zero-drift enforcement: the library can never silently rewrite an adopter's published prose.
    with pytest.raises(TypeError, match="description"):
        helper()


def test_decorator_and_autoschema_advertise_identical_crud_operations(openapi_schema: Any) -> None:
    decorated = emitted(openapi_schema, "/api/org-scope-decorated/")
    bound = emitted(openapi_schema, "/api/org-scope-autoschema/")
    assert len(decorated) == len(SUPERUSER_ORG_SCOPE_ACTIONS)
    assert all(block == decorated[0] for block in decorated)
    assert set(decorated[0]) == {"in", "name", "schema", "description"}
    assert "required" not in decorated[0]
    assert decorated[0]["schema"] == {"type": "integer"}
    assert decorated[0]["description"] == SUPERUSER_ORG_DESCRIPTION
    assert bound == decorated
