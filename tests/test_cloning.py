"""The org-prefixed machine key contract seven repos carry a private copy of."""

from __future__ import annotations

from typing import Any

import pytest

from netix_backend import cloning


@pytest.mark.parametrize(
    ("org_id", "expected"),
    [
        (3, "nc3_"),
        ("12", "nc12_"),
        (cloning.TEMPLATE_ORG_ID, "nc0_"),
    ],
)
def test_org_prefix(org_id: Any, expected: str) -> None:
    assert cloning.org_prefix(org_id) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("nc3_fire_alarm", "fire_alarm"),
        ("fire_alarm", "fire_alarm"),
        ("", ""),
        (None, ""),
        # re.DOTALL: a stray newline must not defeat the prefix.
        ("nc3_fire\nalarm", "fire\nalarm"),
    ],
)
def test_base_key(raw: Any, expected: str) -> None:
    assert cloning.base_key(raw) == expected


@pytest.mark.parametrize(
    ("raw", "org_id", "expected"),
    [
        ("fire_alarm", 5, "nc5_fire_alarm"),
        (cloning.org_key("fire_alarm", 5), 5, "nc5_fire_alarm"),
        ("nc3_fire_alarm", 5, "nc5_fire_alarm"),
    ],
)
def test_org_key(raw: str, org_id: int, expected: str) -> None:
    assert cloning.org_key(raw, org_id) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("nc3_fire_alarm", 3),
        ("fire_alarm", None),
        (None, None),
    ],
)
def test_key_owner(raw: Any, expected: int | None) -> None:
    assert cloning.key_owner(raw) == expected


@pytest.mark.parametrize(
    ("raw", "org_id", "expected"),
    [
        ("nc3_fire_alarm", 3, True),
        ("nc3_fire_alarm", 5, False),
        ("fire_alarm", 3, False),
    ],
)
def test_is_org_key(raw: str, org_id: int, expected: bool) -> None:
    assert cloning.is_org_key(raw, org_id) is expected


def test_provenance_fields_match_the_clone_provenance_mixin() -> None:
    from netix_backend.django.models import CloneProvenanceMixin

    declared = {field.name for field in CloneProvenanceMixin._meta.get_fields()}
    assert set(cloning.PROVENANCE_FIELDS) == declared
