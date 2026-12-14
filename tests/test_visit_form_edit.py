"""Correcting a recorded visit (GH-169, decision 2 after the builder check).

A new-form visit is corrected in place: the copied label, section and order
stay as recorded, answers to items archived since can still be changed, and
the period is fixed once the visit exists. A legacy visit keeps its old way.
"""

from __future__ import annotations

from typing import Any

from django.urls import reverse
from django.utils import timezone

from apps.maintenance.models import (
    ChecklistItem,
    ChecklistResult,
    MaintenanceVisit,
    MaintenanceVisitItem,
    VisitStatus,
)
from core.context import company_context
from core.error_codes import ErrorCode
from core.scheduling import local_today
from tests import test_maintenance_visits
from tests.test_maintenance_technician import api_for
from tests.test_visit_form_create import (
    URL,
    answers,
    backdate_form,
    error_code,
    form_body,
    items_of,
    periods_of,
)

visit_fixture = test_maintenance_visits.visit_fixture


def record(fixture: Any, **extra: Any) -> tuple[Any, Any, Any, list[Any]]:
    """A completed monthly visit on the firm's form, optionally signed by the building."""
    company, owner, elevator, contract = fixture
    backdate_form(company)
    monthly = periods_of(company)[1]
    items = items_of(company, monthly)
    response = api_for(owner).post(
        URL,
        form_body(elevator, contract, owner, monthly, answers(items), **extra),
        format="json",
    )
    assert response.status_code == 201, response.data
    return company, owner, response.data["id"], items


def patch(owner: Any, visit_id: Any, body: dict[str, Any]) -> Any:
    return api_for(owner).patch(
        reverse("maintenance-visit-detail", args=[visit_id]), body, format="json"
    )


def test_correcting_a_note_keeps_the_old_label_after_a_rename(visit_fixture):
    # Review Focus 2.
    company, owner, visit_id, items = record(
        visit_fixture,
        signature_status="signed",
        signer_name="Ayse",
        signer_role="manager",
        signed_at="2026-10-22T09:15:00+03:00",
    )
    old_label = items[0].label
    with company_context(company.id):
        row_before = MaintenanceVisitItem.objects.get(visit_id=visit_id, template_item=items[0])
        order, section = row_before.order, row_before.section
        items[0].label = "Renamed afterwards"
        items[0].save(update_fields=["label"])

    response = patch(
        owner,
        visit_id,
        {
            "items": [
                {
                    "template_item": str(items[0].pk),
                    "result": ChecklistResult.ATTENTION_NEEDED,
                    "note": "worn",
                }
            ]
        },
    )

    assert response.status_code == 200, response.data
    with company_context(company.id):
        rows = MaintenanceVisitItem.objects.filter(visit_id=visit_id)
        assert rows.count() == len(items)
        row = rows.get(template_item=items[0])
        assert row.pk == row_before.pk
        assert (row.result, row.note) == (ChecklistResult.ATTENTION_NEEDED, "worn")
        assert (row.label, row.section, row.order) == (old_label, section, order)
        assert MaintenanceVisit.objects.get(pk=visit_id).amended_after_signature is True


def test_answer_to_an_item_archived_since_can_be_corrected(visit_fixture):
    company, owner, visit_id, items = record(visit_fixture)
    with company_context(company.id):
        items[1].archived_at = timezone.now()
        items[1].save(update_fields=["archived_at"])

    response = patch(
        owner,
        visit_id,
        {"items": [{"template_item": str(items[1].pk), "result": ChecklistResult.NOT_APPLICABLE}]},
    )

    assert response.status_code == 200, response.data
    with company_context(company.id):
        row = MaintenanceVisitItem.objects.get(visit_id=visit_id, template_item=items[1])
        assert row.result == ChecklistResult.NOT_APPLICABLE


def test_answer_to_an_item_that_was_not_answered_is_refused(visit_fixture):
    company, owner, visit_id, _items = record(visit_fixture)
    other = periods_of(company)[12]
    stranger = next(i for i in items_of(company, other) if i.period_id == other.pk)

    response = patch(
        owner,
        visit_id,
        {"items": [{"template_item": str(stranger.pk), "result": ChecklistResult.OK}]},
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "items") == ErrorCode.CHECKLIST_ITEM_NOT_IN_PERIOD.value


def test_period_cannot_change(visit_fixture):
    company, owner, visit_id, _items = record(visit_fixture)
    six = periods_of(company)[6]

    for field, value in (
        ("checklist_period", str(six.pk)),
        ("template_loaded_at", timezone.now().isoformat()),
    ):
        response = patch(owner, visit_id, {field: value})
        assert response.status_code == 400, response.data
        assert error_code(response, field) == "read_only"
    with company_context(company.id):
        assert MaintenanceVisit.objects.get(pk=visit_id).checklist_period_id != six.pk


def test_enum_item_is_refused_on_a_period_visit(visit_fixture):
    _company, owner, visit_id, _items = record(visit_fixture)

    response = patch(
        owner,
        visit_id,
        {"items": [{"item": ChecklistItem.BRAKE_SYSTEM, "result": ChecklistResult.OK}]},
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "items") == "legacy_item"


def test_set_checklist_action_corrects_in_place(visit_fixture):
    company, owner, visit_id, items = record(visit_fixture)
    with company_context(company.id):
        ids_before = set(
            MaintenanceVisitItem.objects.filter(visit_id=visit_id).values_list("pk", flat=True)
        )

    response = api_for(owner).post(
        reverse("maintenance-visit-set-checklist", args=[visit_id]),
        {"items": [{"template_item": str(items[0].pk), "result": "attention_needed"}]},
        format="json",
    )

    assert response.status_code == 200, response.data
    with company_context(company.id):
        rows = MaintenanceVisitItem.objects.filter(visit_id=visit_id)
        assert set(rows.values_list("pk", flat=True)) == ids_before
        assert rows.get(template_item=items[0]).result == "attention_needed"


def test_legacy_visit_can_still_be_corrected_with_item_codes(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    with company_context(company.id):
        visit = MaintenanceVisit.objects.create(
            company=company,
            elevator=elevator,
            contract=contract,
            technician=owner,
            visit_date=local_today(),
            status=VisitStatus.COMPLETED,
        )

    response = patch(
        owner,
        visit.pk,
        {"items": [{"item": ChecklistItem.BRAKE_SYSTEM, "result": ChecklistResult.OK}]},
    )

    assert response.status_code == 200, response.data
    with company_context(company.id):
        row = MaintenanceVisitItem.objects.get(visit=visit)
        assert row.item == ChecklistItem.BRAKE_SYSTEM


def test_finish_before_start_is_a_field_error_on_patch(visit_fixture):
    company, owner, visit_id, _items = record(
        visit_fixture, started_at="09:00:00", finished_at="10:00:00"
    )

    response = patch(owner, visit_id, {"finished_at": "08:00:00"})

    assert response.status_code == 400, response.data
    assert error_code(response, "finished_at") == ErrorCode.FINISHED_BEFORE_STARTED.value


def test_a_visit_without_a_period_cannot_be_completed_by_patch(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    created = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            None,
            status=VisitStatus.INCOMPLETE,
            technician_signature_status="",
        ),
        format="json",
    )
    assert created.status_code == 201, created.data

    response = patch(owner, created.data["id"], {"status": VisitStatus.COMPLETED})

    assert response.status_code == 400, response.data
    assert error_code(response, "checklist_period") == "required"


def test_technician_signature_status_is_fixed_once_recorded(visit_fixture):
    company, owner, visit_id, _items = record(visit_fixture)

    response = patch(owner, visit_id, {"technician_signature_status": ""})

    assert response.status_code == 400, response.data
    assert error_code(response, "technician_signature_status") == "read_only"
    with company_context(company.id):
        assert MaintenanceVisit.objects.get(pk=visit_id).technician_signature_status == "signed"
