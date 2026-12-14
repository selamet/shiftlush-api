"""GET /maintenance/checklist-template/ and the suggested period."""

from __future__ import annotations

import importlib
from datetime import date, timedelta
from uuid import uuid4

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.maintenance import models as maintenance_models
from apps.maintenance.models import (
    ChecklistPeriod,
    ChecklistTemplate,
    ChecklistTemplateItem,
    MaintenanceVisit,
    VisitStatus,
)
from apps.maintenance.templates import seed_default_template, suggest_period
from apps.users.models import Role, User
from apps.users.services import issue_tokens
from core.context import company_context, system_context
from tests.test_checklist_template import add_item, add_period, clear_template, make_company
from tests.test_maintenance_visits import PASSWORD, visit_fixture  # noqa: F401

URL = "/api/v1/maintenance/checklist-template/"


def api_for(user: User) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(user).access}")
    return client


def colleague(company, role: str, email: str) -> User:
    with system_context():
        return User.objects.create_user(
            email=email,
            password=PASSWORD,
            company=company,
            first_name=role.title(),
            last_name="Person",
            role=role,
        )


@pytest.fixture
def form(visit_fixture):  # noqa: F811
    """The visit_fixture firm with its own form: periods of 1, 6 and 12 months."""
    company, owner, elevator, contract = visit_fixture
    clear_template(company)
    with company_context(company.id):
        template = ChecklistTemplate.objects.create(company=company, name="Form")
    periods = {
        m: add_period(company, template, m, name) for m, name in ((1, "M"), (6, "H"), (12, "Y"))
    }
    for months, period in periods.items():
        add_item(company, period, f"Item {months}b", order=2)
        add_item(company, period, f"Item {months}a", order=1)
    return company, owner, elevator, contract, template, periods


def test_template_lists_live_periods_and_items_in_order(form):
    company, owner, *_ = form
    body = api_for(owner).get(URL).json()
    assert body["name"] == "Form"
    assert [p["months"] for p in body["periods"]] == [1, 6, 12]
    assert [i["label"] for i in body["periods"][0]["items"]] == ["Item 1a", "Item 1b"]
    assert set(body["periods"][0]["items"][0]) == {
        "id",
        "label",
        "order",
        "category",
        "requires_note",
        "drive_types",
    }
    assert "suggested_period" not in body


def test_template_hides_archived(form):
    company, owner, _e, _c, _t, periods = form
    with company_context(company.id):
        ChecklistTemplateItem.objects.filter(label="Item 1a").update(archived_at=timezone.now())
        ChecklistPeriod.objects.filter(pk=periods[12].pk).update(archived_at=timezone.now())
    body = api_for(owner).get(URL).json()
    assert [p["months"] for p in body["periods"]] == [1, 6]
    assert [i["label"] for i in body["periods"][0]["items"]] == ["Item 1b"]


def test_template_carries_loaded_at(form):
    _c, owner, *_ = form
    before = timezone.now()
    body = api_for(owner).get(URL).json()
    from django.utils.dateparse import parse_datetime

    loaded = parse_datetime(body["loaded_at"])
    assert loaded is not None
    assert before <= loaded <= timezone.now()


def test_a_firm_without_a_template_gets_the_default(form):
    company, owner, *_ = form
    clear_template(company)
    body = api_for(owner).get(URL).json()
    assert [p["months"] for p in body["periods"]] == [1, 6, 12]
    assert ChecklistTemplate.unscoped.filter(company=company, is_deleted=False).count() == 1


def test_accountant_cannot_read_the_template(form):
    company, *_ = form
    accountant = colleague(company, Role.ACCOUNTANT, "acc@example.com")
    assert api_for(accountant).get(URL).status_code == 403


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OPERATIONS, Role.TECHNICIAN])
def test_office_and_technicians_read_it(form, role):
    company, *_ = form
    user = colleague(company, role, f"{role}@example.com")
    assert api_for(user).get(URL).status_code == 200


def test_another_firms_template_is_never_returned(form):
    other = make_company("Z", keep_default=False)
    with company_context(other.id):
        template = ChecklistTemplate.objects.create(company=other, name="Theirs")
    add_item(other, add_period(other, template, 1, "Theirs M"), "Their secret")
    _c, owner, *_ = form
    raw = api_for(owner).get(URL).content.decode()
    assert "Their secret" not in raw and "Theirs" not in raw


# The suggested period -----------------------------------------------------------


def _months_ago(today: date, months: int, extra_days: int = 0) -> date:
    month = today.month - months
    year = today.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(today.day, 28)
    return date(year, month, day) - timedelta(days=extra_days)


def _visit(form, period, day, status=VisitStatus.COMPLETED):
    company, owner, elevator, contract, *_ = form
    with company_context(company.id):
        return MaintenanceVisit.objects.create(
            company=company,
            elevator=elevator,
            contract=contract,
            technician=owner,
            visit_date=day,
            status=status,
            checklist_period=period,
            period_name=period.name if period else "",
        )


def _suggest(form, today):
    company, _o, elevator, _c, template, _p = form
    with company_context(company.id):
        period, history = suggest_period(elevator, template, today)
    return period.months, history


def test_no_periodic_history_suggests_monthly(form):
    today = date(2026, 12, 3)
    assert _suggest(form, today) == (1, False)
    # A completed visit with no period at all is still no periodic history.
    _visit(form, None, today - timedelta(days=5))
    assert _suggest(form, today) == (1, False)


def test_six_months_since_last_six_monthly_suggests_six_monthly(form):
    today = date(2026, 12, 3)
    periods = form[5]
    _visit(form, periods[6], _months_ago(today, 6, extra_days=1))
    _visit(form, periods[1], today - timedelta(days=10))
    assert _suggest(form, today) == (6, True)


def test_recent_twelve_monthly_covers_six_monthly(form):
    today = date(2026, 12, 3)
    _visit(form, form[5][12], _months_ago(today, 2))
    assert _suggest(form, today) == (1, True)


def test_first_periodic_visit_seven_months_ago_with_only_monthly_since_suggests_six_monthly(form):
    today = date(2026, 12, 3)
    periods = form[5]
    _visit(form, periods[1], _months_ago(today, 7))
    _visit(form, periods[1], _months_ago(today, 3))
    _visit(form, periods[1], today - timedelta(days=10))
    assert _suggest(form, today) == (6, True)


def test_first_periodic_visit_thirteen_months_ago_suggests_twelve_monthly(form):
    today = date(2026, 12, 3)
    _visit(form, form[5][1], _months_ago(today, 13))
    _visit(form, form[5][1], today - timedelta(days=10))
    assert _suggest(form, today) == (12, True)


def test_first_periodic_visit_two_days_ago_suggests_monthly_with_history(form):
    today = date(2026, 12, 3)
    _visit(form, form[5][1], today - timedelta(days=2))
    assert _suggest(form, today) == (1, True)


def test_twelve_months_since_last_twelve_monthly_suggests_twelve_monthly(form):
    today = date(2026, 12, 3)
    _visit(form, form[5][12], _months_ago(today, 12, extra_days=1))
    assert _suggest(form, today) == (12, True)


def test_an_incomplete_visit_covers_nothing(form):
    today = date(2026, 12, 3)
    periods = form[5]
    _visit(form, periods[12], _months_ago(today, 8))
    _visit(form, periods[12], today - timedelta(days=3), status=VisitStatus.INCOMPLETE)
    assert _suggest(form, today) == (6, True)


def test_the_template_endpoint_suggests_for_a_lift(form):
    _c, owner, elevator, *_ = form
    body = api_for(owner).get(URL, {"elevator": str(elevator.id)}).json()
    assert body["periodic_history"] is False
    assert body["suggested_period"] == body["periods"][0]["id"]


def test_an_unknown_lift_is_a_404(form):
    _c, owner, *_ = form
    assert api_for(owner).get(URL, {"elevator": str(uuid4())}).status_code == 404


# Drift guard ----------------------------------------------------------------------


def test_legacy_labels_match_the_frozen_copy_in_the_backfill_migration():
    migration = importlib.import_module(
        "apps.maintenance.migrations.0008_backfill_legacy_item_labels"
    )
    assert dict(migration.FROZEN_LABELS) == maintenance_models.LEGACY_LABELS
    assert list(dict(migration.FROZEN_LABELS)) == list(maintenance_models.LEGACY_LABELS)
    assert migration.SECTION == maintenance_models.LEGACY_SECTION


def test_seed_is_still_idempotent(form):
    company, *_ = form
    clear_template(company)
    assert seed_default_template(company.id).pk == seed_default_template(company.id).pk


def test_another_firms_elevator_id_is_a_404(form):
    from apps.elevators.models import Elevator

    other = make_company("Y", keep_default=False)
    with company_context(other.id):
        from apps.customers.models import Customer, CustomerType
        from apps.properties.models import Building, BuildingType

        customer = Customer.objects.create(
            company=other, type=CustomerType.CORPORATE, legal_name="C"
        )
        building = Building.objects.create(
            company=other,
            customer=customer,
            name="B",
            type=BuildingType.RESIDENTIAL,
            address_note="x",
        )
        foreign = Elevator.objects.create(company=other, building=building, qr_token="f" * 24)
    _c, owner, *_ = form
    response = api_for(owner).get(URL, {"elevator": str(foreign.id)})
    assert response.status_code == 404
    assert "Theirs" not in response.content.decode()


def test_the_template_read_costs_a_fixed_number_of_queries(form):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    company, owner, _e, _c, template, _p = form
    client = api_for(owner)
    with CaptureQueriesContext(connection) as before:
        assert client.get(URL).status_code == 200
    for months in (2, 3, 4, 5):
        add_item(company, add_period(company, template, months, f"P{months}"), "x")
    with CaptureQueriesContext(connection) as after:
        assert client.get(URL).status_code == 200
    assert len(after) == len(before)


def test_seed_returns_the_winner_when_it_loses_the_race(form, monkeypatch):
    from apps.maintenance import templates

    company, *_ = form
    clear_template(company)
    winner = seed_default_template(company.id)
    real = templates._live_template
    calls = {"n": 0}

    def blind_first(company_id):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(company_id)

    monkeypatch.setattr(templates, "_live_template", blind_first)
    assert seed_default_template(company.id).pk == winner.pk
    assert calls["n"] == 2
