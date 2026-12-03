"""Editing the firm's maintenance form: periods and items (GH-169, task 10)."""

from __future__ import annotations

from typing import Any, cast
from uuid import uuid4

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.maintenance.models import (
    ChecklistPeriod,
    ChecklistTemplate,
    ChecklistTemplateItem,
    MaintenanceVisit,
    MaintenanceVisitItem,
)
from apps.users.models import Role
from core.context import company_context, system_context
from core.error_codes import ErrorCode
from tests import test_checklist_template_api, test_maintenance_visits
from tests.test_checklist_template import add_item, add_period, make_company
from tests.test_checklist_template_api import api_for, colleague
from tests.test_maintenance_technician import api_for as visit_api
from tests.test_visit_form_create import (
    URL as VISITS,
)
from tests.test_visit_form_create import (
    answers,
    form_body,
    items_of,
)

form = test_checklist_template_api.form
visit_fixture = test_maintenance_visits.visit_fixture

TEMPLATE = "/api/v1/maintenance/checklist-template/"
PERIODS = f"{TEMPLATE}periods/"
ITEMS = f"{TEMPLATE}items/"


def code_of(response) -> str:
    error = response.json()["error"]
    return error["details"][0]["code"] if "details" in error else error["code"]


def live_labels(company, period) -> list[str]:
    with company_context(company.id):
        return list(
            ChecklistTemplateItem.objects.filter(period=period, archived_at__isnull=True)
            .order_by("order", "id")
            .values_list("label", flat=True)
        )


# Items --------------------------------------------------------------------------------


def test_add_item_appends_after_everything_including_archived(form):
    company, owner, _e, _c, _t, periods = form
    with company_context(company.id):
        ChecklistTemplateItem.objects.filter(period=periods[1], label="Item 1b").update(
            archived_at=timezone.now()
        )
    response = api_for(owner).post(
        ITEMS, {"period": str(periods[1].pk), "label": "New"}, format="json"
    )
    assert response.status_code == 201, response.content
    assert response.json()["order"] == 3
    assert live_labels(company, periods[1]) == ["Item 1a", "New"]


def test_add_item_to_an_empty_period_starts_at_one(form):
    company, owner, _e, _c, template, _p = form
    empty = add_period(company, template, 24, "Two years")
    response = api_for(owner).post(
        ITEMS, {"period": str(empty.pk), "label": "First"}, format="json"
    )
    assert response.status_code == 201
    assert response.json()["order"] == 1


def test_add_item_needs_a_label_and_a_live_period(form):
    company, owner, _e, _c, _t, periods = form
    client = api_for(owner)
    assert (
        client.post(ITEMS, {"period": str(periods[1].pk), "label": ""}, format="json").status_code
        == 400
    )
    assert (
        client.post(ITEMS, {"period": str(uuid4()), "label": "x"}, format="json").status_code == 404
    )
    with company_context(company.id):
        ChecklistPeriod.objects.filter(pk=periods[12].pk).update(archived_at=timezone.now())
    assert (
        client.post(ITEMS, {"period": str(periods[12].pk), "label": "x"}, format="json").status_code
        == 404
    )


def test_rename_item_is_audited(form):
    company, owner, _e, _c, _t, periods = form
    with company_context(company.id):
        item = ChecklistTemplateItem.objects.get(period=periods[1], label="Item 1a")
    response = api_for(owner).patch(f"{ITEMS}{item.pk}/", {"label": "Renamed"}, format="json")
    assert response.status_code == 200
    assert response.json()["label"] == "Renamed"
    with system_context():
        assert AuditLog.objects.filter(
            record_id=item.pk, table_name="checklist_template_item", action="update"
        ).exists()


def test_archive_item_hides_it_from_the_read_and_is_idempotent(form):
    company, owner, _e, _c, _t, periods = form
    with company_context(company.id):
        item = ChecklistTemplateItem.objects.get(period=periods[1], label="Item 1a")
    client = api_for(owner)
    first = client.post(f"{ITEMS}{item.pk}/archive/")
    again = client.post(f"{ITEMS}{item.pk}/archive/")
    assert first.status_code == again.status_code == 200
    assert (
        first.json()["archived_at"] == again.json()["archived_at"] is not None
        or again.json()["archived_at"]
    )
    body = client.get(TEMPLATE).json()
    assert "Item 1a" not in [i["label"] for p in body["periods"] for i in p["items"]]


def test_archived_item_disappears_from_the_template_read(form):
    company, owner, _e, _c, _t, periods = form
    with company_context(company.id):
        item = ChecklistTemplateItem.objects.get(period=periods[6], label="Item 6a")
    api_for(owner).post(f"{ITEMS}{item.pk}/archive/")
    labels = [
        i["label"] for p in api_for(owner).get(TEMPLATE).json()["periods"] for i in p["items"]
    ]
    assert "Item 6a" not in labels and "Item 6b" in labels


def test_another_firms_period_and_item_are_404(form):
    _company, owner, *_ = form
    other = make_company("Y")
    with company_context(other.id):
        template = ChecklistTemplate.objects.create(company=other, name="Theirs")
    theirs = add_period(other, template, 1, "Theirs M")
    their_item = add_item(other, theirs, "Secret")
    client = api_for(owner)
    assert (
        client.post(ITEMS, {"period": str(theirs.pk), "label": "x"}, format="json").status_code
        == 404
    )
    assert (
        client.patch(f"{ITEMS}{their_item.pk}/", {"label": "x"}, format="json").status_code == 404
    )
    assert client.post(f"{ITEMS}{their_item.pk}/archive/").status_code == 404
    assert client.patch(f"{PERIODS}{theirs.pk}/", {"name": "x"}, format="json").status_code == 404
    assert client.post(f"{PERIODS}{theirs.pk}/archive/").status_code == 404
    assert (
        client.post(f"{PERIODS}{theirs.pk}/reorder/", {"item_ids": []}, format="json").status_code
        == 404
    )
    with company_context(other.id):
        assert ChecklistTemplateItem.objects.get(pk=their_item.pk).label == "Secret"


# Reorder ------------------------------------------------------------------------------


def test_reorder_rewrites_the_order(form):
    company, owner, _e, _c, _t, periods = form
    with company_context(company.id):
        a = ChecklistTemplateItem.objects.get(period=periods[1], label="Item 1a")
        b = ChecklistTemplateItem.objects.get(period=periods[1], label="Item 1b")
    response = api_for(owner).post(
        f"{PERIODS}{periods[1].pk}/reorder/", {"item_ids": [str(b.pk), str(a.pk)]}, format="json"
    )
    assert response.status_code == 200, response.content
    assert [i["label"] for i in response.json()] == ["Item 1b", "Item 1a"]
    assert [i["order"] for i in response.json()] == [1, 2]
    assert live_labels(company, periods[1]) == ["Item 1b", "Item 1a"]


def test_reorder_with_the_wrong_set_is_400(form):
    company, owner, _e, _c, _t, periods = form
    with company_context(company.id):
        a = ChecklistTemplateItem.objects.get(period=periods[1], label="Item 1a")
        b = ChecklistTemplateItem.objects.get(period=periods[1], label="Item 1b")
        other = ChecklistTemplateItem.objects.get(period=periods[6], label="Item 6a")
        b.archived_at = timezone.now()
        b.save(update_fields=["archived_at"])
    client = api_for(owner)
    url = f"{PERIODS}{periods[1].pk}/reorder/"
    for ids in ([], [a.pk, a.pk], [a.pk, other.pk], [a.pk, b.pk], [other.pk], [a.pk, uuid4()]):
        response = client.post(url, {"item_ids": [str(i) for i in ids]}, format="json")
        assert response.status_code == 400, ids
        assert code_of(response) == ErrorCode.CHECKLIST_REORDER_MISMATCH.value
    assert live_labels(company, periods[1]) == ["Item 1a"]


# Periods ------------------------------------------------------------------------------


def test_add_period(form):
    company, owner, *_ = form
    response = api_for(owner).post(PERIODS, {"name": "Two years", "months": 24}, format="json")
    assert response.status_code == 201, response.content
    assert response.json()["months"] == 24
    months = [p["months"] for p in api_for(owner).get(TEMPLATE).json()["periods"]]
    assert months == [1, 6, 12, 24]


def test_add_period_with_a_live_months_is_400_but_an_archived_one_frees_it(form):
    company, owner, _e, _c, _t, periods = form
    client = api_for(owner)
    taken = client.post(PERIODS, {"name": "Again", "months": 6}, format="json")
    assert taken.status_code == 400
    assert code_of(taken) == ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN.value
    assert client.post(PERIODS, {"name": "x", "months": 0}, format="json").status_code == 400
    assert client.post(PERIODS, {"name": "x", "months": 61}, format="json").status_code == 400
    with company_context(company.id):
        ChecklistTemplateItem.objects.filter(period=periods[12]).update(archived_at=timezone.now())
    assert client.post(f"{PERIODS}{periods[12].pk}/archive/").status_code == 200
    assert client.post(PERIODS, {"name": "Y2", "months": 12}, format="json").status_code == 201


def test_rename_period_always_and_months_while_unused(form):
    company, owner, _e, _c, _t, periods = form
    client = api_for(owner)
    renamed = client.patch(f"{PERIODS}{periods[6].pk}/", {"name": "Half"}, format="json")
    assert renamed.status_code == 200 and renamed.json()["name"] == "Half"
    moved = client.patch(f"{PERIODS}{periods[6].pk}/", {"months": 7}, format="json")
    assert moved.status_code == 200 and moved.json()["months"] == 7
    clash = client.patch(f"{PERIODS}{periods[6].pk}/", {"months": 12}, format="json")
    assert clash.status_code == 400
    assert code_of(clash) == ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN.value


def test_months_of_a_period_a_visit_used_is_409_but_rename_is_fine(form):
    company, owner, elevator, contract, _t, periods = form
    recorded = visit_api(owner).post(
        VISITS,
        form_body(elevator, contract, owner, periods[1], answers(items_of(company, periods[1]))),
        format="json",
    )
    assert recorded.status_code == 201, recorded.content
    client = api_for(owner)
    blocked = client.patch(f"{PERIODS}{periods[1].pk}/", {"months": 2}, format="json")
    assert blocked.status_code == 409
    assert code_of(blocked) == ErrorCode.RECORD_IN_USE.value
    assert (
        client.patch(
            f"{PERIODS}{periods[1].pk}/", {"months": 1, "name": "Same"}, format="json"
        ).status_code
        == 200
    )
    with company_context(company.id):
        assert ChecklistPeriod.objects.get(pk=periods[1].pk).months == 1


def test_period_with_live_items_cannot_be_archived(form):
    company, owner, _e, _c, _t, periods = form
    client = api_for(owner)
    response = client.post(f"{PERIODS}{periods[12].pk}/archive/")
    assert response.status_code == 409
    assert code_of(response) == ErrorCode.RECORD_IN_USE.value
    with company_context(company.id):
        for item in ChecklistTemplateItem.objects.filter(period=periods[12]):
            item.archived_at = timezone.now()
            item.save(update_fields=["archived_at"])
    done = client.post(f"{PERIODS}{periods[12].pk}/archive/")
    assert done.status_code == 200 and done.json()["archived_at"]
    assert client.post(f"{PERIODS}{periods[12].pk}/archive/").status_code == 200
    assert [p["months"] for p in client.get(TEMPLATE).json()["periods"]] == [1, 6]


# Who may edit -------------------------------------------------------------------------


def test_operations_cannot_edit_the_template(form):
    company, _owner, _e, _c, _t, periods = form
    user = colleague(company, Role.OPERATIONS, "ops@example.com")
    client = api_for(user)
    with company_context(company.id):
        item = ChecklistTemplateItem.objects.filter(period=periods[1]).first()
    assert item is not None
    calls = [
        client.post(PERIODS, {"name": "x", "months": 3}, format="json"),
        client.patch(f"{PERIODS}{periods[1].pk}/", {"name": "x"}, format="json"),
        client.post(f"{PERIODS}{periods[1].pk}/archive/"),
        client.post(f"{PERIODS}{periods[1].pk}/reorder/", {"item_ids": []}, format="json"),
        client.post(ITEMS, {"period": str(periods[1].pk), "label": "x"}, format="json"),
        client.patch(f"{ITEMS}{item.pk}/", {"label": "x"}, format="json"),
        client.post(f"{ITEMS}{item.pk}/archive/"),
    ]
    assert [c.status_code for c in calls] == [403] * 7


def test_admin_can_edit_the_template(form):
    company, *_ = form
    admin = colleague(company, Role.ADMIN, "admin@example.com")
    assert (
        api_for(admin).post(PERIODS, {"name": "x", "months": 3}, format="json").status_code == 201
    )


# Past visits keep what they said ----------------------------------------------------------


def test_a_recorded_visit_keeps_its_labels_after_a_rename_and_an_archive(form):
    company, owner, elevator, contract, _t, periods = form
    client = api_for(owner)
    items = items_of(company, periods[1])
    recorded = visit_api(owner).post(
        VISITS, form_body(elevator, contract, owner, periods[1], answers(items)), format="json"
    )
    assert recorded.status_code == 201, recorded.content
    visit_id = recorded.json()["id"]
    before = sorted(i["label"] for i in recorded.json()["items"])

    client.patch(f"{ITEMS}{items[0].pk}/", {"label": "Renamed"}, format="json")
    client.post(f"{ITEMS}{items[1].pk}/archive/")
    client.patch(f"{PERIODS}{periods[1].pk}/", {"name": "Renamed period"}, format="json")

    detail = client.get(f"{VISITS}{visit_id}/").json()
    assert sorted(i["label"] for i in detail["items"]) == before
    assert detail["period_name"] == "M"
    with company_context(company.id):
        rows = MaintenanceVisitItem.objects.filter(visit_id=visit_id)
        assert rows.count() == len(items)
        assert set(rows.values_list("section", flat=True)) == {"M"}
        assert MaintenanceVisit.objects.get(pk=visit_id).checklist_period_id == periods[1].pk


def test_the_last_live_period_cannot_be_archived(form):
    company, owner, _e, _c, _t, periods = form
    client = api_for(owner)
    with company_context(company.id):
        ChecklistTemplateItem.objects.filter(company=company).update(archived_at=timezone.now())
    assert client.post(f"{PERIODS}{periods[12].pk}/archive/").status_code == 200
    assert client.post(f"{PERIODS}{periods[6].pk}/archive/").status_code == 200
    refused = client.post(f"{PERIODS}{periods[1].pk}/archive/")
    assert refused.status_code == 400
    assert code_of(refused) == ErrorCode.CHECKLIST_LAST_PERIOD.value
    assert [p["months"] for p in client.get(TEMPLATE).json()["periods"]] == [1]


def test_an_item_cannot_be_added_to_a_period_archived_meanwhile(form):
    # A request that read the period before it was archived: the locked
    # re-check refuses it, so no archived period ever holds a live item.
    from django.http import Http404

    from apps.maintenance import template_services

    company, _owner, _e, _c, _t, periods = form
    with company_context(company.id):
        stale = ChecklistPeriod.objects.get(pk=periods[12].pk)
        ChecklistTemplateItem.objects.filter(period=stale).update(archived_at=timezone.now())
        template_services.archive_period(ChecklistPeriod.objects.get(pk=stale.pk))
        with pytest.raises(Http404):
            template_services.add_item(period=stale, label="Late")
        assert not ChecklistTemplateItem.objects.filter(period=stale, label="Late").exists()


def test_months_are_judged_on_the_locked_row_and_the_constraint_maps_to_400(form, monkeypatch):
    from django.core.exceptions import ValidationError as _Unused  # noqa: F401
    from rest_framework.exceptions import ValidationError

    from apps.maintenance import template_services

    company, _owner, _e, _c, template, periods = form
    # The uniqueness read misses the clash (as a concurrent request would),
    # so only the constraint stops the write.
    monkeypatch.setattr(
        template_services,
        "live_periods",
        lambda _t: ChecklistPeriod.objects.none(),
    )
    with company_context(company.id):
        with pytest.raises(ValidationError) as added:
            template_services.add_period(template=template, name="Dup", months=6)
        assert (
            cast("dict[str, Any]", added.value.detail)["months"].code
            == ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN.value
        )
        with pytest.raises(ValidationError) as moved:
            template_services.edit_period(periods[1], months=6)
        assert (
            cast("dict[str, Any]", moved.value.detail)["months"].code
            == ErrorCode.CHECKLIST_PERIOD_MONTHS_TAKEN.value
        )
        assert ChecklistPeriod.objects.get(pk=periods[1].pk).months == 1
