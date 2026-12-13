"""The on-row change trail: the actor binding, the model mixin, the middleware and the API surface."""

from __future__ import annotations

import contextvars
import datetime
import uuid
from decimal import Decimal
from typing import Any

import pytest
from django.http import HttpResponse
from django.test import RequestFactory
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory

from netix_backend.django.change_history import (
    HISTORY_QUERY_PARAM,
    MAX_REASON_LENGTH,
    REASON_FIELD,
    SOURCE_API,
    SOURCE_MOBILE,
    SOURCE_SYSTEM,
    SOURCE_UPLOAD,
    ChangeActor,
    ChangeHistoryActorMiddleware,
    actor_context,
    get_actor,
    history_requested,
    json_safe,
    normalize_reason,
    reason_context,
    reason_from_query,
    reset_actor,
    set_actor,
)
from netix_backend.django.change_history_schema import (
    HISTORY_DESCRIPTION,
    HISTORY_PARAMETER,
    REASON_DESCRIPTION,
    REASON_PARAMETER,
    history_parameter,
    reason_parameter,
)
from netix_backend.django.serializers import (
    ChangeHistoryChangeSerializer,
    ChangeHistoryEntrySerializer,
)
from tests.models import (
    CappedHistoryWidget,
    HistoryWidget,
    LooseHistoryWidget,
    UntrackedHistoryWidget,
    Widget,
)
from tests.urls import HistoryWidgetSerializer

HISTORY_URL = "/api/history-widgets/"
PRESENT = 1
ABSENT = 2


@pytest.fixture(autouse=True)
def _unbound_actor():
    """No test may leak an actor into the next one; the contextvar outlives a test function."""
    reset_actor()
    yield
    reset_actor()


def changed(entry: dict[str, Any], field: str) -> dict[str, Any]:
    return next(change for change in entry["changes"] if change["field"] == field)


def fields_of(entry: dict[str, Any]) -> list[str]:
    return [change["field"] for change in entry["changes"]]


class Person:
    """A user-shaped object; the library is duck-typed and never imports django.contrib.auth."""

    def __init__(self, pk: Any = 7, full_name: str = "Rajan Khan", username: str = "rajan"):
        self.pk = pk
        self._full_name = full_name
        self.username = username

    def get_full_name(self) -> str:
        return self._full_name


class TestJsonSafe:
    @pytest.mark.parametrize("value", [None, True, False, 0, 12, 1.5, "text"])
    def test_json_native_values_pass_through_untouched(self, value):
        assert json_safe(value) is value

    def test_temporal_values_become_isoformat_strings(self):
        assert json_safe(datetime.date(2026, 7, 23)) == "2026-07-23"
        assert json_safe(datetime.time(9, 30)) == "09:30:00"
        assert json_safe(datetime.datetime(2026, 7, 23, 9, 30, tzinfo=datetime.UTC)) == "2026-07-23T09:30:00+00:00"

    def test_decimals_become_floats(self):
        assert json_safe(Decimal("12.50")) == 12.5

    def test_sequences_are_coerced_member_by_member(self):
        assert json_safe([Decimal("1"), datetime.date(2026, 1, 1)]) == [1.0, "2026-01-01"]
        assert json_safe((1, 2)) == [1, 2]
        assert json_safe({3}) == [3]

    def test_mappings_keep_string_keys_and_coerced_values(self):
        assert json_safe({1: Decimal("2.5")}) == {"1": 2.5}

    def test_anything_else_falls_back_to_str(self):
        identifier = uuid.uuid4()
        assert json_safe(identifier) == str(identifier)


class TestChangeActor:
    @pytest.mark.parametrize(
        ("user", "kwargs", "expected"),
        [
            (Person(), {}, ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_API)),
            (Person(), {"source": SOURCE_MOBILE}, ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_MOBILE)),
            (Person(full_name="   "), {}, ChangeActor(user_id=7, name="rajan", source=SOURCE_API)),
            (
                type("Envoyish", (), {"pk": 3, "username": "svc"})(),
                {},
                ChangeActor(user_id=3, name="svc", source=SOURCE_API),
            ),
            # Non-integer pks (AnonymousUser or UUID) must not become queryable user ids.
            (Person(pk=None), {}, ChangeActor(user_id=None, name="Rajan Khan", source=SOURCE_API)),
            (Person(pk=uuid.uuid4()), {}, ChangeActor(user_id=None, name="Rajan Khan", source=SOURCE_API)),
            (object(), {}, ChangeActor(user_id=None, name="", source=SOURCE_API)),
            (
                Person(),
                {"reason": "  roster swap  "},
                ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_API, reason="roster swap"),
            ),
        ],
    )
    def test_from_user_variants(self, user, kwargs, expected):
        assert ChangeActor.from_user(user, **kwargs) == expected

    def test_defaults_and_positional_compatibility(self):
        assert ChangeActor() == ChangeActor(user_id=None, name="", source=SOURCE_SYSTEM, reason="")
        # reason is declared last so callers pinned to an earlier release keep working.
        assert ChangeActor(7, "Rajan Khan", SOURCE_API) == ChangeActor(
            user_id=7, name="Rajan Khan", source=SOURCE_API, reason=""
        )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("", ""),
        ("   ", ""),
        (0, ""),
        (False, ""),
        ([], ""),
        ("  roster swap  ", "roster swap"),
        ("x" * (MAX_REASON_LENGTH + 50), "x" * MAX_REASON_LENGTH),
        (42, "42"),
    ],
)
def test_normalize_reason(raw, expected):
    assert normalize_reason(raw) == expected


class TestActorBinding:
    def test_nothing_bound_reads_as_an_anonymous_system_actor(self):
        assert get_actor() == ChangeActor()

    def test_set_then_reset_restores_the_previous_actor(self):
        outer = set_actor(ChangeActor(user_id=1, source=SOURCE_API))
        inner = set_actor(ChangeActor(user_id=2, source=SOURCE_UPLOAD))
        assert get_actor().user_id == 2
        reset_actor(inner)
        assert get_actor().user_id == 1
        reset_actor(outer)
        assert get_actor() == ChangeActor()

    def test_resetting_without_a_token_clears_the_binding(self):
        set_actor(ChangeActor(user_id=5))
        reset_actor()
        assert get_actor().user_id is None

    def test_a_token_minted_in_another_context_clears_instead_of_raising(self):
        # A token cannot cross a context boundary; clearing is the safe floor, never an exception.
        token = contextvars.copy_context().run(set_actor, ChangeActor(user_id=4))
        set_actor(ChangeActor(user_id=6))
        reset_actor(token)
        assert get_actor().user_id is None

    def test_actor_context_binds_restores_and_carries_reason(self):
        set_actor(ChangeActor(user_id=1, source=SOURCE_API))
        with actor_context(Person(), source=SOURCE_UPLOAD, reason="  sheet correction  ") as actor:
            assert actor == get_actor()
            assert actor == ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_UPLOAD, reason="sheet correction")
        assert get_actor().user_id == 1

        with actor_context(source=SOURCE_MOBILE, reason="  nightly sweep  ") as actor:
            assert actor == ChangeActor(user_id=None, name="", source=SOURCE_MOBILE, reason="nightly sweep")
        assert get_actor().user_id == 1


class TestReasonContext:
    def test_the_reason_is_folded_onto_the_bound_actor_and_then_restored(self):
        # The actor is bound per request; only the reason varies per save.
        set_actor(ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_API))

        with reason_context("  roster swap  ") as before:
            assert before == ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_API)
            assert get_actor() == ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_API, reason="roster swap")

        assert get_actor() == ChangeActor(user_id=7, name="Rajan Khan", source=SOURCE_API)

    def test_with_nobody_bound_the_reason_still_lands_on_the_anonymous_actor(self):
        with reason_context("system sweep"):
            assert get_actor() == ChangeActor(reason="system sweep")

        assert get_actor() == ChangeActor()

    def test_the_previous_reason_is_restored_even_when_the_block_raises(self):
        set_actor(ChangeActor(user_id=7, source=SOURCE_API, reason="original"))

        with pytest.raises(RuntimeError), reason_context("replacement"):
            raise RuntimeError("boom")

        assert get_actor().reason == "original"


class TestQueryHelpers:
    @pytest.mark.parametrize(
        ("request_obj", "expected"),
        [
            (Request(APIRequestFactory().get("/", {REASON_FIELD: "  roster swap  "})), "roster swap"),
            (RequestFactory().delete(f"/?{REASON_FIELD}=typo"), "typo"),
            (Request(APIRequestFactory().get("/")), ""),
            (None, ""),
            (object(), ""),
        ],
    )
    def test_reason_from_query(self, request_obj, expected):
        assert reason_from_query(request_obj) == expected

    @pytest.mark.parametrize(
        ("request_obj", "expected"),
        [
            *[
                (Request(APIRequestFactory().get("/", {HISTORY_QUERY_PARAM: raw})), True)
                for raw in ("1", "true", "TRUE", " yes ", "on")
            ],
            *[
                (Request(APIRequestFactory().get("/", {HISTORY_QUERY_PARAM: raw})), False)
                for raw in ("0", "false", "no", "", "off")
            ],
            (Request(APIRequestFactory().get("/")), False),
            (RequestFactory().get("/", {HISTORY_QUERY_PARAM: "true"}), True),
            (None, False),
            (object(), False),
        ],
    )
    def test_history_requested(self, request_obj, expected):
        assert history_requested(request_obj) is expected


@pytest.mark.django_db
class TestRecording:
    def test_creation_records_the_starting_values_and_skips_the_empty_ones(self):
        widget = HistoryWidget.objects.create(label="before", status=PRESENT)

        entry = widget.change_history[-1]
        assert (entry["action"], entry["source"], entry["by"], entry["by_name"]) == ("created", SOURCE_SYSTEM, None, "")
        # owner is None so it is skipped; is_deleted is False, which is not one of the empty markers.
        assert sorted(fields_of(entry)) == ["is_deleted", "label", "status"]
        assert changed(entry, "status")["new_display"] == "PRESENT"

    def test_an_edit_records_the_old_and_the_new_value_with_their_labels(self):
        widget = HistoryWidget.objects.create(label="before", status=PRESENT)

        widget.status = ABSENT
        widget.save()

        entry = widget.change_history[-1]
        assert entry["action"] == "updated"
        change = changed(entry, "status")
        assert (change["old"], change["new"]) == (PRESENT, ABSENT)
        assert (change["old_display"], change["new_display"]) == ("PRESENT", "ABSENT")

    def test_a_value_with_no_matching_choice_gets_no_label(self):
        widget = HistoryWidget.objects.create(label="before")

        widget.status = PRESENT
        widget.save()

        change = changed(widget.change_history[-1], "status")
        assert change["new_display"] == "PRESENT"
        assert "old_display" not in change

    def test_a_reload_still_diffs_against_the_stored_row(self):
        widget = HistoryWidget.objects.create(label="before")

        reloaded = HistoryWidget.objects.get(pk=widget.pk)
        reloaded.label = "after"
        reloaded.save()

        assert changed(reloaded.change_history[-1], "label")["old"] == "before"

    def test_refresh_from_db_rebaselines_the_snapshot(self):
        widget = HistoryWidget.objects.create(label="before")
        HistoryWidget.objects.filter(pk=widget.pk).update(label="elsewhere")

        widget.refresh_from_db()
        widget.label = "after"
        widget.save()

        assert changed(widget.change_history[-1], "label")["old"] == "elsewhere"

    def test_a_foreign_key_is_recorded_by_its_id(self):
        first = Widget.objects.create(code="owner-1")
        second = Widget.objects.create(code="owner-2")
        widget = HistoryWidget.objects.create(label="before", owner=first)

        widget.owner = second
        widget.save()

        change = changed(widget.change_history[-1], "owner")
        assert (change["old"], change["new"]) == (first.pk, second.pk)

    def test_untracked_columns_produce_no_entry(self):
        widget = HistoryWidget.objects.create(label="before")

        widget.payload = "bookkeeping"
        widget.save()

        assert len(widget.change_history) == 1

    def test_a_save_that_changes_nothing_produces_no_entry(self):
        widget = HistoryWidget.objects.create(label="before")

        widget.save()

        assert len(widget.change_history) == 1

    def test_a_partial_save_only_records_what_it_persists(self):
        widget = HistoryWidget.objects.create(label="before", status=PRESENT)

        widget.status = ABSENT  # assigned but deliberately not written
        widget.label = "after"
        widget.save(update_fields=["label"])

        assert fields_of(widget.change_history[-1]) == ["label"]
        # Still pending, so the save that does write it is the one that records it.
        widget.save()
        assert changed(widget.change_history[-1], "status")["new"] == ABSENT

    def test_a_partial_save_naming_the_attname_records_the_relation(self):
        owner = Widget.objects.create(code="owner-3")
        widget = HistoryWidget.objects.create(label="before")

        widget.owner = owner
        widget.save(update_fields=["owner_id"])

        assert fields_of(widget.change_history[-1]) == ["owner"]

    def test_a_partial_save_that_touches_nothing_tracked_produces_no_entry(self):
        widget = HistoryWidget.objects.create(label="before")

        widget.label = "after"
        widget.payload = "bookkeeping"
        widget.save(update_fields=["payload"])

        assert len(widget.change_history) == 1
        assert HistoryWidget.objects.get(pk=widget.pk).label == "before"

    def test_a_soft_delete_and_a_restore_are_named_as_such(self):
        widget = HistoryWidget.objects.create(label="before")

        widget.soft_delete()
        assert widget.change_history[-1]["action"] == "deleted"

        widget.is_deleted = False
        widget.save(update_fields=["is_deleted"])
        assert widget.change_history[-1]["action"] == "restored"

    def test_the_trail_is_capped_so_a_row_cannot_grow_without_limit(self):
        widget = CappedHistoryWidget.objects.create(counter=0)

        for counter in range(1, CappedHistoryWidget.history_max_entries + 5):
            widget.counter = counter
            widget.save()

        assert len(widget.change_history) == CappedHistoryWidget.history_max_entries
        # The newest survive; the oldest are the ones dropped.
        newest = CappedHistoryWidget.history_max_entries + 4
        assert changed(widget.change_history[-1], "counter")["new"] == newest

    def test_bound_actor_and_reasons_are_stamped_onto_entries(self):
        with actor_context(Person(), source=SOURCE_API, reason="new joiner"):
            widget = HistoryWidget.objects.create(label="before")
        created = widget.change_history[-1]
        assert (created["by"], created["by_name"], created["source"], created["reason"]) == (
            7,
            "Rajan Khan",
            SOURCE_API,
            "new joiner",
        )

        with reason_context("roster swap"):
            widget.label = "after"
            widget.save()
        assert [entry["reason"] for entry in widget.change_history] == ["new joiner", "roster swap"]

        bare = HistoryWidget.objects.create(label="plain")
        assert bare.change_history[-1]["reason"] == ""

    def test_a_model_without_history_fields_never_records(self):
        widget = UntrackedHistoryWidget.objects.create(label="before")

        widget.label = "after"
        widget.save()

        assert widget.change_history == []

    def test_a_tracked_name_that_is_not_a_column_is_read_off_the_instance(self):
        widget = LooseHistoryWidget.objects.create(label="before")

        created = widget.change_history[-1]
        nickname = changed(created, "nickname")
        assert nickname["new"] == "unset"
        # No field to look choices up on, so neither side gets a display label.
        assert "new_display" not in nickname and "old_display" not in nickname

        widget.nickname = "renamed"
        widget.save()
        assert changed(widget.change_history[-1], "nickname")["new"] == "renamed"

    def test_a_deferred_field_is_left_out_of_the_baseline(self):
        widget = HistoryWidget.objects.create(label="before", status=PRESENT)

        deferred = HistoryWidget.objects.defer("label").get(pk=widget.pk)

        snapshot = deferred._change_history_snapshot
        assert snapshot is not None
        assert "label" not in snapshot
        assert snapshot["status"] == PRESENT

    def test_an_in_memory_instance_saved_as_an_update_has_nothing_to_diff(self):
        stored = HistoryWidget.objects.create(label="before")

        # What a hand-built instance looks like: a pk, no load, therefore no snapshot.
        ghost = HistoryWidget(pk=stored.pk, label="after", created_on=stored.created_on)
        ghost._state.adding = False
        ghost.save()

        assert ghost.change_history == []


@pytest.mark.django_db
class TestMiddleware:
    def test_the_request_starts_with_no_actor_and_the_outer_one_is_restored(self):
        seen: dict[str, ChangeActor] = {}
        set_actor(ChangeActor(user_id=9, source=SOURCE_UPLOAD))

        def view(request):
            seen["actor"] = get_actor()
            return HttpResponse("ok")

        response = ChangeHistoryActorMiddleware(view)(RequestFactory().get("/"))

        assert response.status_code == 200
        assert seen["actor"] == ChangeActor()
        assert get_actor().user_id == 9

    def test_the_actor_is_unbound_even_when_the_view_raises(self):
        def view(request):
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError):
            ChangeHistoryActorMiddleware(view)(RequestFactory().get("/"))

        assert get_actor() == ChangeActor()

    def test_a_subclass_binds_whatever_the_request_already_carries(self):
        class EnvoyActorMiddleware(ChangeHistoryActorMiddleware):
            def resolve_actor(self, request):
                return ChangeActor(user_id=int(request.headers["x-user"]), source=SOURCE_API)

        seen: dict[str, ChangeActor] = {}

        def view(request):
            seen["actor"] = get_actor()
            return HttpResponse("ok")

        EnvoyActorMiddleware(view)(RequestFactory().get("/", headers={"x-user": "42"}))

        assert seen["actor"] == ChangeActor(user_id=42, name="", source=SOURCE_API)
        assert get_actor() == ChangeActor()

    async def test_an_async_stack_gets_the_same_bracketing(self):
        seen: dict[str, ChangeActor] = {}
        set_actor(ChangeActor(user_id=9, source=SOURCE_UPLOAD))

        async def view(request):
            seen["actor"] = get_actor()
            return HttpResponse("ok")

        middleware = ChangeHistoryActorMiddleware(view)
        # What convert_exception_to_response reads to decide it may await the middleware.
        assert middleware.async_mode is True
        response = await middleware(RequestFactory().get("/"))

        assert response.status_code == 200
        assert seen["actor"] == ChangeActor()
        assert get_actor().user_id == 9

    async def test_an_async_subclass_binds_too(self):
        class EnvoyActorMiddleware(ChangeHistoryActorMiddleware):
            def resolve_actor(self, request):
                return ChangeActor(user_id=42, source=SOURCE_API)

        seen: dict[str, ChangeActor] = {}

        async def view(request):
            seen["actor"] = get_actor()
            return HttpResponse("ok")

        await EnvoyActorMiddleware(view)(RequestFactory().get("/"))

        assert seen["actor"].user_id == 42
        assert get_actor() == ChangeActor()


@pytest.mark.django_db
class TestSerializerMixin:
    def test_the_field_is_dropped_unless_the_caller_asked_for_it(self):
        widget = HistoryWidget.objects.create(label="before")

        request = Request(APIRequestFactory().get("/"))
        assert "change_history" not in HistoryWidgetSerializer(widget, context={"request": request}).data

    def test_the_field_is_carried_when_the_caller_asked_for_it(self):
        widget = HistoryWidget.objects.create(label="before")

        request = Request(APIRequestFactory().get("/", {HISTORY_QUERY_PARAM: "true"}))
        data = HistoryWidgetSerializer(widget, context={"request": request}).data
        assert data["change_history"][0]["action"] == "created"

    def test_schema_generation_keeps_the_field_but_a_render_still_drops_it(self):
        widget = HistoryWidget.objects.create(label="before")

        class FakeView:
            swagger_fake_view = True

        serializer = HistoryWidgetSerializer(widget, context={"view": FakeView(), "request": None})
        # Declared for the contract...
        assert "change_history" in serializer.fields
        # ...but never rendered for a caller that did not opt in.
        assert "change_history" not in serializer.data

    def test_the_entry_serializer_describes_the_stored_shape(self):
        widget = HistoryWidget.objects.create(label="before", status=PRESENT)

        data = ChangeHistoryEntrySerializer(widget.change_history, many=True).data

        assert set(data[0]) == {"at", "action", "source", "by", "by_name", "reason", "changes"}
        assert data[0]["source"] == SOURCE_SYSTEM
        assert set(ChangeHistoryChangeSerializer().fields) == {"field", "old", "new", "old_display", "new_display"}

    def test_an_entry_recorded_before_the_field_existed_reads_back_as_null(self):
        legacy = {
            "at": "2026-01-01T00:00:00+00:00",
            "action": "updated",
            "source": SOURCE_API,
            "by": 7,
            "by_name": "Rajan Khan",
            "changes": [],
        }

        assert ChangeHistoryEntrySerializer([legacy], many=True).data[0]["reason"] is None

    @pytest.mark.parametrize(
        ("payload", "expected_reason"),
        [
            ({"label": "before", "change_reason": "  roster swap  "}, "roster swap"),
            ({"label": "before"}, ""),
            ({"label": "before", "change_reason": ""}, ""),
        ],
    )
    def test_write_only_reason_field_flows_to_history_entry(self, payload, expected_reason):
        serializer = HistoryWidgetSerializer(data=payload)
        assert serializer.is_valid(), serializer.errors
        # Never in validated_data: ModelSerializer would hand it to HistoryWidget(**validated_data).
        assert REASON_FIELD not in serializer.validated_data
        widget = serializer.save()
        assert widget.change_history[-1]["reason"] == expected_reason
        assert REASON_FIELD not in serializer.data

    def test_a_reason_past_the_cap_is_refused_rather_than_silently_truncated(self):
        serializer = HistoryWidgetSerializer(data={"label": "before", "change_reason": "x" * (MAX_REASON_LENGTH + 1)})

        assert serializer.is_valid() is False
        assert REASON_FIELD in serializer.errors


@pytest.mark.django_db
class TestThroughTheApi:
    def test_detail_and_list_honour_the_history_flag(self):
        widget = HistoryWidget.objects.create(label="before")
        client = APIClient()

        assert "change_history" not in client.get(f"{HISTORY_URL}{widget.pk}/").json()
        detail = client.get(f"{HISTORY_URL}{widget.pk}/?{HISTORY_QUERY_PARAM}=true").json()
        assert [entry["action"] for entry in detail["change_history"]] == ["created"]

        assert "change_history" not in client.get(HISTORY_URL).json()[0]
        assert "change_history" in client.get(f"{HISTORY_URL}?{HISTORY_QUERY_PARAM}=1").json()[0]

    def test_api_edit_records_reason_and_blocks_forged_history(self):
        widget = HistoryWidget.objects.create(label="before")

        response = APIClient().patch(
            f"{HISTORY_URL}{widget.pk}/?{HISTORY_QUERY_PARAM}=true",
            {"label": "after", "change_history": [{"action": "forged"}], "change_reason": "roster swap"},
            format="json",
        )

        assert response.status_code == 200
        payload = response.json()
        assert [entry["action"] for entry in payload["change_history"]] == ["created", "updated"]
        assert [entry["reason"] for entry in payload["change_history"]] == ["", "roster swap"]
        assert "change_reason" not in payload


@pytest.mark.parametrize(
    ("default_param", "default_name", "default_desc", "factory", "custom_name", "custom_desc"),
    [
        (
            HISTORY_PARAMETER,
            HISTORY_QUERY_PARAM,
            HISTORY_DESCRIPTION,
            history_parameter,
            "with_history",
            "Include audit trail.",
        ),
        (REASON_PARAMETER, REASON_FIELD, REASON_DESCRIPTION, reason_parameter, "why", "Why this is going away."),
    ],
)
def test_schema_parameters(default_param, default_name, default_desc, factory, custom_name, custom_desc):
    assert (default_param.name, default_param.location, default_param.required, default_param.description) == (
        default_name,
        "query",
        False,
        default_desc,
    )
    custom = factory(description=custom_desc, name=custom_name)
    assert (custom.name, custom.description) == (custom_name, custom_desc)
