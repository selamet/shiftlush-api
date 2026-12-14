"""Recording a visit on the firm's own form.

Spec 2026-12-03-maintenance-form-templates-design ("API", decisions 1, 5, 6
and 7). A visit names one of the firm's live periods; its answers are to that
period's items and every shorter period's. A completed visit answers every
item that was on the form when the phone loaded it (`template_loaded_at`), so
an office edit made while the phone was offline never refuses the visit.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.elevators.models import Elevator
from apps.maintenance.models import (
    ChecklistItem,
    ChecklistPeriod,
    ChecklistResult,
    ChecklistTemplateItem,
    MaintenanceVisit,
    MaintenanceVisitItem,
    VisitStatus,
)
from apps.maintenance.templates import cumulative_items
from apps.users.models import Role, User
from core.context import company_context
from core.error_codes import ErrorCode
from core.scheduling import local_today
from tests import test_maintenance_visits
from tests.test_checklist_template import add_item, make_company
from tests.test_maintenance_technician import api_for, make_user

visit_fixture = test_maintenance_visits.visit_fixture

URL = reverse("maintenance-visit-list")


def periods_of(company: Any) -> dict[int, ChecklistPeriod]:
    with company_context(company.id):
        return {p.months: p for p in ChecklistPeriod.objects.filter(archived_at__isnull=True)}


def items_of(company: Any, period: ChecklistPeriod) -> list[ChecklistTemplateItem]:
    with company_context(company.id):
        return list(cumulative_items(period))


def backdate_form(company: Any, days: int = 1) -> None:
    """Make the firm's form older than any `template_loaded_at` a test sends."""
    ChecklistTemplateItem.unscoped.filter(company=company).update(
        created_at=timezone.now() - timedelta(days=days)
    )


def answers(items: list[ChecklistTemplateItem], **extra: Any) -> list[dict[str, Any]]:
    return [{"template_item": str(i.pk), "result": ChecklistResult.OK, **extra} for i in items]


def form_body(
    elevator: Any,
    contract: Any,
    technician: User,
    period: ChecklistPeriod | None,
    items: list[dict[str, Any]] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "elevator": str(elevator.id),
        "contract": str(contract.id),
        "technician": str(technician.id),
        "visit_date": str(local_today()),
        "status": VisitStatus.COMPLETED,
        "signature_status": "not_present",
        "technician_signature_status": "signed",
    }
    if period is not None:
        payload["checklist_period"] = str(period.pk)
        payload["template_loaded_at"] = timezone.now().isoformat()
    if items is not None:
        payload["items"] = items
    payload.update(extra)
    return payload


def error_code(response: Any, field: str) -> str:
    details = response.data["error"]["details"]
    return next(d["code"] for d in details if d["field"].split(".")[0] == field)


def test_six_monthly_visit_needs_monthly_and_six_monthly_answers(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    six = periods_of(company)[6]
    items = items_of(company, six)
    assert len(items) == 52

    short = api_for(owner).post(
        URL, form_body(elevator, contract, owner, six, answers(items[:-1])), format="json"
    )
    assert short.status_code == 400, short.data
    assert error_code(short, "items") == ErrorCode.CHECKLIST_INCOMPLETE.value
    assert not MaintenanceVisit.unscoped.exists()

    full = api_for(owner).post(
        URL, form_body(elevator, contract, owner, six, answers(items)), format="json"
    )
    assert full.status_code == 201, full.data
    assert len(full.data["items"]) == 52
    assert full.data["checklist_period"] == six.pk
    assert full.data["period_name"] == six.name


def test_twelve_monthly_answer_on_a_six_monthly_visit_is_refused(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    found = periods_of(company)
    six_items = items_of(company, found[6])
    yearly_only = [i for i in items_of(company, found[12]) if i.period_id == found[12].pk]

    response = api_for(owner).post(
        URL,
        form_body(elevator, contract, owner, found[6], answers([*six_items, yearly_only[0]])),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "items") == ErrorCode.CHECKLIST_ITEM_NOT_IN_PERIOD.value
    assert not MaintenanceVisit.unscoped.exists()


def test_item_added_after_loaded_at_is_not_required(visit_fixture):
    # Review Focus 1: the phone loaded the form, went offline, and the office
    # added an item meanwhile. The visit is accepted without it.
    company, owner, elevator, contract = visit_fixture
    backdate_form(company)
    monthly = periods_of(company)[1]
    loaded = items_of(company, monthly)
    loaded_at = timezone.now() - timedelta(hours=3)
    add_item(company, monthly, "Added by the office", order=99)

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(loaded),
            template_loaded_at=loaded_at.isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 201, response.data
    assert len(response.data["items"]) == len(loaded)


def test_item_that_existed_when_loaded_is_still_required(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    items = items_of(company, monthly)
    # The form existed before the phone loaded it; one item went unanswered.
    response = api_for(owner).post(
        URL, form_body(elevator, contract, owner, monthly, answers(items[1:])), format="json"
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "items") == ErrorCode.CHECKLIST_INCOMPLETE.value


def test_answer_to_item_archived_after_loaded_at_is_accepted(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    backdate_form(company)
    monthly = periods_of(company)[1]
    items = items_of(company, monthly)
    loaded_at = timezone.now() - timedelta(hours=3)
    archived = items[5]
    with company_context(company.id):
        archived.archived_at = timezone.now() - timedelta(hours=1)
        archived.save()

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(items),
            template_loaded_at=loaded_at.isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 201, response.data
    labels = [row["label"] for row in response.data["items"]]
    assert archived.label in labels


def test_answer_to_item_archived_before_loaded_at_is_refused(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    backdate_form(company)
    monthly = periods_of(company)[1]
    items = items_of(company, monthly)
    archived = items[5]
    with company_context(company.id):
        archived.archived_at = timezone.now() - timedelta(hours=5)
        archived.save()

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(items),
            template_loaded_at=(timezone.now() - timedelta(hours=3)).isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "items") == ErrorCode.CHECKLIST_ITEM_NOT_IN_PERIOD.value


def test_answer_in_a_period_archived_after_loaded_at_is_accepted(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    backdate_form(company)
    found = periods_of(company)
    items = items_of(company, found[6])
    loaded_at = timezone.now() - timedelta(hours=3)
    with company_context(company.id):
        found[1].archived_at = timezone.now() - timedelta(hours=1)
        found[1].save()

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            found[6],
            answers(items),
            template_loaded_at=loaded_at.isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 201, response.data
    assert len(response.data["items"]) == 52


def test_a_future_loaded_at_counts_as_now(visit_fixture):
    # A phone's clock set ahead cannot excuse items the office adds later.
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    items = items_of(company, monthly)

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(items),
            template_loaded_at=(timezone.now() + timedelta(days=2)).isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 201, response.data


def test_period_needs_template_loaded_at(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    payload = form_body(elevator, contract, owner, monthly, answers(items_of(company, monthly)))
    del payload["template_loaded_at"]

    response = api_for(owner).post(URL, payload, format="json")

    assert response.status_code == 400, response.data
    assert error_code(response, "template_loaded_at") == "required"


def test_another_firms_template_item_is_not_found(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    other = make_company("Other", keep_default=True)
    monthly = periods_of(company)[1]
    theirs = items_of(other, periods_of(other)[1])[0]

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            [*answers(items_of(company, monthly)), *answers([theirs])],
        ),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "items") == "does_not_exist"
    assert not MaintenanceVisit.unscoped.exists()


def test_another_firms_period_is_not_found(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    other = make_company("Other", keep_default=True)

    response = api_for(owner).post(
        URL, form_body(elevator, contract, owner, periods_of(other)[1], []), format="json"
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "checklist_period") == "does_not_exist"


def test_an_archived_period_cannot_be_chosen(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    six = periods_of(company)[6]
    with company_context(company.id):
        six.archived_at = timezone.now()
        six.save()

    response = api_for(owner).post(
        URL, form_body(elevator, contract, owner, six, []), format="json"
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "checklist_period") == "does_not_exist"


def test_the_same_template_item_twice_is_refused(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    items = items_of(company, monthly)

    response = api_for(owner).post(
        URL,
        form_body(elevator, contract, owner, monthly, answers([*items, items[0]])),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert not MaintenanceVisit.unscoped.exists()


def test_answers_copy_label_section_and_order(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    found = periods_of(company)
    items = items_of(company, found[6])
    payload = answers(items)
    payload[40]["result"] = ChecklistResult.ATTENTION_NEEDED
    payload[40]["note"] = "worn"

    response = api_for(owner).post(
        URL, form_body(elevator, contract, owner, found[6], payload), format="json"
    )

    assert response.status_code == 201, response.data
    with company_context(company.id):
        rows = list(MaintenanceVisitItem.objects.order_by("order"))
    assert [row.order for row in rows] == list(range(1, 53))
    assert [row.label for row in rows] == [i.label for i in items]
    # F5: grouped by the item's area; an item with none falls back to its period.
    assert rows[0].section == items[0].category == "Kabin"
    assert rows[40].section == (items[40].category or found[6].name)
    assert rows[40].template_item_id == items[40].pk
    assert rows[40].result == ChecklistResult.ATTENTION_NEEDED
    assert rows[40].note == "worn"
    assert all(row.item == "" for row in rows)


def test_form_fields_are_recorded(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(items_of(company, monthly)),
            started_at="09:10",
            finished_at="09:55",
            risk_notes="Pit flooded",
            drive_type="hydraulic",
            serial_number="SN-1",
        ),
        format="json",
    )

    assert response.status_code == 201, response.data
    data = response.data
    assert (data["started_at"], data["finished_at"]) == ("09:10:00", "09:55:00")
    assert data["risk_notes"] == "Pit flooded"
    assert (data["drive_type"], data["serial_number"]) == ("hydraulic", "SN-1")
    assert data["technician_signature_status"] == "signed"


def test_technician_must_sign_own_completed_form_visit(visit_fixture):
    company, _owner, elevator, contract = visit_fixture
    technician = make_user(company, "tech@example.com", Role.TECHNICIAN)
    monthly = periods_of(company)[1]
    payload = form_body(
        elevator, contract, technician, monthly, answers(items_of(company, monthly))
    )
    del payload["technician"]
    del payload["technician_signature_status"]

    unsigned = api_for(technician).post(URL, payload, format="json")
    assert unsigned.status_code == 400, unsigned.data
    assert error_code(unsigned, "technician_signature_status") == "required"

    signed = api_for(technician).post(
        URL, {**payload, "technician_signature_status": "signed"}, format="json"
    )
    assert signed.status_code == 201, signed.data


def test_office_entry_needs_no_technician_signature(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    technician = make_user(company, "tech@example.com", Role.TECHNICIAN)
    monthly = periods_of(company)[1]
    payload = form_body(
        elevator, contract, technician, monthly, answers(items_of(company, monthly))
    )
    del payload["technician_signature_status"]

    response = api_for(owner).post(URL, payload, format="json")

    assert response.status_code == 201, response.data
    assert response.data["technician_signature_status"] == ""


def test_incomplete_visit_needs_no_period(visit_fixture):
    _company, owner, elevator, contract = visit_fixture
    payload = form_body(
        elevator, contract, owner, None, status=VisitStatus.INCOMPLETE, status_note="No power"
    )
    del payload["signature_status"]
    del payload["technician_signature_status"]

    response = api_for(owner).post(URL, payload, format="json")

    assert response.status_code == 201, response.data
    assert response.data["checklist_period"] is None
    assert response.data["items"] == []


def test_incomplete_form_visit_may_leave_items_unanswered(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    payload = form_body(
        elevator,
        contract,
        owner,
        monthly,
        answers(items_of(company, monthly)[:3]),
        status=VisitStatus.INCOMPLETE,
    )

    response = api_for(owner).post(URL, payload, format="json")

    assert response.status_code == 201, response.data
    assert len(response.data["items"]) == 3


def test_answers_without_a_period_are_refused(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]

    response = api_for(owner).post(
        URL,
        form_body(elevator, contract, owner, None, answers(items_of(company, monthly))),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "checklist_period") == "required"


def test_blank_lift_serial_is_filled_from_the_visit(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(items_of(company, monthly)),
            serial_number="SN-42",
            drive_type="hydraulic",
        ),
        format="json",
    )

    assert response.status_code == 201, response.data
    lift = Elevator.unscoped.get(pk=elevator.pk)
    assert (lift.serial_number, lift.drive_type) == ("SN-42", "hydraulic")


def test_lift_serial_is_not_overwritten(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    Elevator.unscoped.filter(pk=elevator.pk).update(
        serial_number="ORIGINAL", drive_type="geared_electric"
    )
    monthly = periods_of(company)[1]

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(items_of(company, monthly)),
            serial_number="TYPO",
            drive_type="hydraulic",
        ),
        format="json",
    )

    assert response.status_code == 201, response.data
    assert response.data["serial_number"] == "TYPO"
    lift = Elevator.unscoped.get(pk=elevator.pk)
    assert (lift.serial_number, lift.drive_type) == ("ORIGINAL", "geared_electric")


def test_legacy_item_is_refused_on_create(visit_fixture):
    _company, owner, elevator, contract = visit_fixture

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            None,
            [{"item": ChecklistItem.BRAKE_SYSTEM, "result": ChecklistResult.OK}],
        ),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "items") == "legacy_item"
    assert not MaintenanceVisit.unscoped.exists()


def test_an_answer_names_one_item(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    first = items_of(company, monthly)[0]

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            [{"result": ChecklistResult.OK}, {"template_item": str(first.pk), "result": "ok"}],
            status=VisitStatus.INCOMPLETE,
        ),
        format="json",
    )

    assert response.status_code == 400, response.data


def _queries_to_record(fixture: Any, period: ChecklistPeriod) -> int:
    company, owner, elevator, contract = fixture
    payload = form_body(elevator, contract, owner, period, answers(items_of(company, period)))
    client = api_for(owner)
    with CaptureQueriesContext(connection) as captured:
        response = client.post(URL, payload, format="json")
    assert response.status_code == 201, response.data
    return len(captured)


def test_recording_a_form_costs_the_same_queries_however_long_it_is(visit_fixture):
    # 38 answers and 52 answers: the answers are resolved in one query and
    # inserted in one, so the count does not grow with the form.
    found = periods_of(visit_fixture[0])
    # The lift's first completed visit also moves its maintenance dates (one
    # more audited save); record one first so both measured visits are alike.
    _queries_to_record(visit_fixture, found[1])
    monthly = _queries_to_record(visit_fixture, found[1])
    six_monthly = _queries_to_record(visit_fixture, found[6])

    assert six_monthly == monthly, (monthly, six_monthly)
    assert six_monthly <= 60, six_monthly


def test_a_replayed_form_visit_is_recorded_once(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    payload = form_body(elevator, contract, owner, monthly, answers(items_of(company, monthly)))
    client = api_for(owner)

    first = client.post(URL, payload, format="json")
    second = client.post(URL, payload, format="json")

    assert first.status_code == second.status_code == 201, second.data
    assert first.data["id"] == second.data["id"]
    assert MaintenanceVisit.unscoped.count() == 1
    assert MaintenanceVisitItem.unscoped.filter(is_deleted=False).count() == 38


def test_an_item_the_phone_never_saw_does_not_shift_the_numbering(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    backdate_form(company)
    monthly = periods_of(company)[1]
    seen = items_of(company, monthly)
    loaded_at = timezone.now() - timedelta(hours=3)
    # Added after the phone loaded the form, at the top of the section.
    add_item(company, monthly, "New first item", order=0)

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(seen),
            template_loaded_at=loaded_at.isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 201, response.data
    with company_context(company.id):
        rows = list(MaintenanceVisitItem.objects.order_by("order"))
    assert [row.order for row in rows] == list(range(1, len(seen) + 1))
    assert [row.label for row in rows] == [item.label for item in seen]


def test_a_form_visit_is_audited_answer_by_answer(visit_fixture):
    from apps.audit.models import AuditAction, AuditLog

    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    response = api_for(owner).post(
        URL,
        form_body(elevator, contract, owner, monthly, answers(items_of(company, monthly))),
        format="json",
    )

    assert response.status_code == 201, response.data
    entries = AuditLog.objects.filter(
        company_id=company.id,
        table_name=MaintenanceVisitItem._meta.db_table,
        action=AuditAction.CREATE,
    )
    assert entries.count() == 38
    assert {entry.user_id for entry in entries} == {owner.id}


def test_period_archived_after_loaded_at_is_still_recorded(visit_fixture):
    # The office drops a period while a phone holds a filled form of it.
    company, owner, elevator, contract = visit_fixture
    backdate_form(company)
    monthly = periods_of(company)[1]
    items = items_of(company, monthly)
    loaded_at = timezone.now() - timedelta(hours=3)
    with company_context(company.id):
        monthly.archived_at = timezone.now() - timedelta(hours=1)
        monthly.save()

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            answers(items),
            template_loaded_at=loaded_at.isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 201, response.data


def test_period_archived_before_loaded_at_is_refused(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    monthly = periods_of(company)[1]
    with company_context(company.id):
        monthly.archived_at = timezone.now() - timedelta(hours=3)
        monthly.save()

    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            monthly,
            [],
            template_loaded_at=(timezone.now() - timedelta(hours=1)).isoformat(),
        ),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "checklist_period") == "does_not_exist"


def test_finish_before_start_is_a_field_error_on_create(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    response = api_for(owner).post(
        URL,
        form_body(
            elevator,
            contract,
            owner,
            None,
            status=VisitStatus.INCOMPLETE,
            technician_signature_status="",
            started_at="23:30:00",
            finished_at="00:20:00",
        ),
        format="json",
    )

    assert response.status_code == 400, response.data
    assert error_code(response, "finished_at") == ErrorCode.FINISHED_BEFORE_STARTED.value
