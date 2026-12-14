"""F5: areas, notes required on a fault, and items by drive type.

docs/superpowers/specs/2026-12-14-f5-configurable-checklists-design.md.
"""

from __future__ import annotations

import importlib

from django.apps import apps as global_apps
from django.urls import reverse

from apps.maintenance.data.default_rules import RULES
from apps.maintenance.models import ChecklistResult, ChecklistTemplateItem, MaintenanceVisit
from core.context import company_context, system_context
from core.error_codes import ErrorCode
from tests import test_maintenance_visits
from tests.test_maintenance_technician import api_for
from tests.test_visit_form_create import (
    URL,
    answers,
    error_code,
    form_body,
    items_of,
    periods_of,
)

visit_fixture = test_maintenance_visits.visit_fixture

TEMPLATE_ITEMS = reverse("checklist-template")


def monthly(company):
    return items_of(company, periods_of(company)[1])


def test_a_new_firm_gets_the_default_areas(visit_fixture):
    company = visit_fixture[0]
    items = monthly(company)
    by_label = {item.label: item for item in items}
    assert by_label["Kabin içi alarm butonu"].category == "Kabin"
    assert by_label["Kabin içi alarm butonu"].requires_note is True
    assert by_label["Makine motor fren ve balataları kont."].drive_types == [
        "geared_electric",
        "gearless_electric",
    ]
    assert all(item.category for item in items)


def test_a_hydraulic_lift_is_not_asked_the_electric_items(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    period = periods_of(company)[1]
    with company_context(company.id):
        ChecklistTemplateItem.objects.filter(pk=monthly(company)[0].pk).update(
            drive_types=["hydraulic"]
        )
    items = [i for i in monthly(company) if not i.drive_types or "hydraulic" in i.drive_types]
    body = form_body(elevator, contract, owner, period, answers(items), drive_type="hydraulic")
    response = api_for(owner).post(URL, body, format="json")
    assert response.status_code == 201, response.data

    # An electric lift is asked them, and is not asked the hydraulic ones.
    electric = [
        i for i in monthly(company) if not i.drive_types or "hydraulic" not in i.drive_types
    ]
    short = form_body(
        elevator, contract, owner, period, answers(electric[:-1]), drive_type="geared_electric"
    )
    refused = api_for(owner).post(URL, short, format="json")
    assert refused.status_code == 400
    assert error_code(refused, "items") == ErrorCode.CHECKLIST_INCOMPLETE.value


def test_attention_on_a_noted_item_says_why(visit_fixture):
    company, owner, elevator, contract = visit_fixture
    period = periods_of(company)[1]
    items = monthly(company)
    noted = next(i for i in items if i.requires_note)
    rows = answers(items)
    row = next(r for r in rows if r["template_item"] == str(noted.pk))
    row["result"] = ChecklistResult.ATTENTION_NEEDED
    response = api_for(owner).post(
        URL, form_body(elevator, contract, owner, period, rows), format="json"
    )
    assert response.status_code == 400
    assert error_code(response, "items") == ErrorCode.CHECKLIST_NOTE_REQUIRED.value

    row["note"] = "Alarm does not ring"
    created = api_for(owner).post(
        URL, form_body(elevator, contract, owner, period, rows), format="json"
    )
    assert created.status_code == 201, created.data
    sections = {item["section"] for item in created.data["items"]}
    assert "Kabin" in sections and "Aylık" not in sections


def test_the_office_edits_an_items_rules(visit_fixture):
    company, owner, *_ = visit_fixture
    item = monthly(company)[0]
    url = f"/api/v1/maintenance/checklist-template/items/{item.pk}/"
    client = api_for(owner)
    response = client.patch(
        url,
        {"category": "Cabin", "requires_note": True, "drive_types": ["hydraulic", "hydraulic"]},
        format="json",
    )
    assert response.status_code == 200, response.data
    assert response.data["drive_types"] == ["hydraulic"]
    assert response.data["label"] == item.label
    bad = client.patch(url, {"drive_types": ["steam"]}, format="json")
    assert bad.status_code == 400
    template = client.get(TEMPLATE_ITEMS).data
    first = template["periods"][0]["items"][0]
    assert first["category"] == "Cabin" and first["requires_note"] is True


def test_the_migration_fills_existing_default_items_once(visit_fixture):
    company = visit_fixture[0]
    with system_context():
        ChecklistTemplateItem.unscoped.filter(company=company).update(
            category="", requires_note=False, drive_types=[]
        )
        kept = ChecklistTemplateItem.unscoped.filter(company=company).earliest("order")
        kept.category = "Ours"
        kept.save(update_fields=["category"])
        migration = importlib.import_module("apps.maintenance.migrations.0011_default_item_rules")
        migration.apply(global_apps, None)
        kept.refresh_from_db()
        assert kept.category == "Ours"
        alarm = ChecklistTemplateItem.unscoped.get(company=company, label="Kabin içi alarm butonu")
        assert (alarm.category, alarm.requires_note) == ("Kabin", True)
    assert len(RULES) == 66
    with company_context(company.id):
        assert not MaintenanceVisit.objects.exists()
