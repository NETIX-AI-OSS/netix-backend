"""Tests for netix_backend.django.models."""

import datetime

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from netix_backend.django.models import BaseManager, BaseQuerySet, organization_scoped
from tests.models import (
    CloneWidget,
    CompactWidget,
    GuardedWidget,
    HistoryWidget,
    LateFailureWidget,
    NamedWidget,
    OrgWidget,
    SentinelOrgWidget,
    SluggedWidget,
    Widget,
)

STALE = datetime.datetime(2020, 1, 1, tzinfo=datetime.UTC)


def _make_stale(instance):
    """Push the stored updated_on far into the past so a bump is unambiguous."""
    type(instance).objects.filter(pk=instance.pk).update(updated_on=STALE)
    instance.refresh_from_db()
    assert instance.updated_on == STALE
    return instance


@pytest.mark.django_db
def test_save_stamps_aware_timestamps_and_wraps_integrity_error():
    widget = Widget.objects.create(code="a")
    assert widget.is_deleted is False
    assert timezone.is_aware(widget.created_on)
    assert timezone.is_aware(widget.updated_on)
    with pytest.raises(ValidationError):
        Widget(code="a").save()


@pytest.mark.django_db(transaction=True)
async def test_asave_wraps_late_integrity_error_and_injects_updated_on():
    # Model.asave delegates to save(), so only an error raised outside the base save reaches asave's handler.
    with pytest.raises(ValidationError, match="late failure"):
        await LateFailureWidget(fail=True).asave()

    widget = await Widget.objects.acreate(code="d")
    await Widget.objects.filter(pk=widget.pk).aupdate(updated_on=STALE)
    await widget.arefresh_from_db()
    widget.note = "async-partial"
    await widget.asave(update_fields=["note"])
    await widget.arefresh_from_db()
    assert widget.note == "async-partial"
    assert widget.updated_on > STALE


@pytest.mark.django_db
def test_save_updates_timestamp_with_and_without_update_fields():
    full = _make_stale(Widget.objects.create(code="b"))
    full.note = "changed"
    full.save()
    full.refresh_from_db()
    assert full.note == "changed" and full.updated_on > STALE

    partial = _make_stale(Widget.objects.create(code="c"))
    partial.note = "partial"
    partial.save(update_fields=["note"])
    partial.refresh_from_db()
    assert partial.note == "partial" and partial.updated_on > STALE


@pytest.mark.django_db
def test_subclass_that_also_mutates_update_fields_keeps_both():
    # ChangeHistoryModel appends "change_history" to update_fields after BaseModel appended
    # "updated_on"; a partial write has to persist both of them plus the caller's own field.
    widget = _make_stale(HistoryWidget.objects.create(label="before"))
    widget.label = "after"
    widget.save(update_fields=["label"])
    widget.refresh_from_db()
    assert widget.label == "after"
    assert widget.change_history[-1]["changes"][0]["new"] == "after"
    assert widget.updated_on > STALE


@pytest.mark.django_db
def test_soft_delete_flags_row_and_honours_validate_hook():
    widget = _make_stale(Widget.objects.create(code="e"))
    widget.soft_delete()
    widget.refresh_from_db()
    assert widget.is_deleted is True and widget.updated_on > STALE

    guarded = GuardedWidget.objects.create(locked=True)
    with pytest.raises(ValidationError):
        guarded.soft_delete()
    guarded.refresh_from_db()
    assert guarded.is_deleted is False


@pytest.mark.django_db(transaction=True)
async def test_asoft_delete_flags_row_and_honours_validate_hook():
    widget = await Widget.objects.acreate(code="f")
    await Widget.objects.filter(pk=widget.pk).aupdate(updated_on=STALE)
    await widget.asoft_delete()
    await widget.arefresh_from_db()
    assert widget.is_deleted is True and widget.updated_on > STALE

    guarded = await GuardedWidget.objects.acreate(locked=True)
    with pytest.raises(ValidationError):
        await guarded.asoft_delete()
    await guarded.arefresh_from_db()
    assert guarded.is_deleted is False


@pytest.mark.django_db
def test_base_and_named_model_shapes_and_formatting():
    base = Widget.objects.create(code="h")
    assert str(base) == f"{base.pk}" and repr(base) == f"Widget - {base.pk}"

    named = NamedWidget.objects.create(name="n", display_name="N")
    assert named.is_archived is False and named.description is None
    assert str(named) == f"{named.pk} - n" and repr(named) == f"NamedWidget - {named.pk} - n"

    compact = CompactWidget.objects.create(name="c")
    assert compact.description is None
    assert not hasattr(compact, "display_name") and not hasattr(compact, "is_archived")
    assert str(compact) == f"{compact.pk} - c" and repr(compact) == f"CompactWidget - {compact.pk} - c"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("kwargs", "expected_name", "expected_display"),
    [
        ({"display_name": "Hello World"}, "hello-world", "Hello World"),
        ({"name": "thing"}, "thing", "thing"),
        ({"name": "a", "display_name": "b"}, "a", "b"),
    ],
)
def test_slugged_model_syncs_name_and_display_name(kwargs, expected_name, expected_display):
    widget = SluggedWidget.objects.create(**kwargs)
    assert (widget.name, widget.display_name) == (expected_name, expected_display)
    assert not hasattr(widget, "is_archived")
    assert str(widget) == f"{widget.pk} - {expected_name}"
    assert repr(widget) == f"SluggedWidget - {widget.pk} - {expected_name}"


@pytest.mark.django_db
def test_queryset_helpers_and_stamp_and_update():
    live = Widget.objects.create(code="k")
    gone = Widget.objects.create(code="l")
    gone.soft_delete()
    assert Widget.objects.get_or_none(code="k") == live
    assert Widget.objects.get_or_none(code="nope") is None
    assert list(Widget.objects.alive()) == [live]
    assert list(Widget.objects.dead()) == [gone]

    first = _make_stale(Widget.objects.create(code="m"))
    second = _make_stale(Widget.objects.create(code="n"))
    first.note, second.note = "x", "y"
    assert Widget.objects.stamp_and_update([first, second], ["note", "updated_on"], batch_size=1) == 2
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.note, second.note) == ("x", "y")
    assert first.updated_on > STALE and second.updated_on > STALE
    assert Widget.objects.stamp_and_update([], ["note"]) == 0


@pytest.mark.django_db(transaction=True)
async def test_aget_or_none_hit_and_miss():
    widget = await Widget.objects.acreate(code="j")
    assert await Widget.objects.aget_or_none(code="j") == widget
    assert await Widget.objects.aget_or_none(code="nope") is None


@pytest.mark.django_db
def test_clone_provenance_defaults_and_mark_customized():
    widget = CloneWidget.objects.create()
    assert (widget.cloned_from_id, widget.template_revision, widget.is_customized) == (None, 0, False)
    widget.mark_customized()
    assert widget.is_customized is False

    widget.cloned_from_id = 7
    widget.mark_customized()
    assert widget.is_customized is True

    widget.mark_customized()
    assert widget.is_customized is True


@pytest.mark.django_db
def test_organization_scoped_defaults_and_freshness():
    assert OrgWidget.objects.create().organization_id == 0
    assert SentinelOrgWidget.objects.create().organization_id == -1
    scoped = organization_scoped(default=5)
    assert scoped._meta.abstract is True
    assert scoped._meta.get_field("organization_id").default == 5
    assert scoped is not organization_scoped(default=5)


def test_manager_and_queryset_wiring():
    assert isinstance(Widget.objects, BaseManager)
    assert BaseManager.use_in_migrations is False
    assert isinstance(Widget.objects.all(), BaseQuerySet)
