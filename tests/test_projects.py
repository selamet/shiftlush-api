"""F11: installation and modernisation projects.

docs/superpowers/specs/2026-12-14-f11-installation-projects-design.md.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.elevators.models import Elevator
from apps.ledger.balances import account_balance
from apps.ledger.models import Account
from apps.projects.models import STAGES, Project
from apps.projects.tasks import post_project_instalments
from core.context import company_context
from tests.test_faults import TODAY, Shop, api_for


@pytest.fixture
def shop(db) -> Shop:
    return Shop("P")


def create(shop: Shop, user=None, **body):
    payload = {
        "customer": str(shop.customer.id),
        "building": str(shop.building.id),
        "kind": "installation",
        "title": "B Blok yeni asansor",
        "amount": "300000.00",
        "instalments": [
            {"label": "Pesinat", "due_date": str(TODAY), "amount": "100000.00"},
            {
                "label": "Montaj",
                "due_date": str(TODAY + timedelta(days=60)),
                "amount": "200000.00",
            },
        ],
        **body,
    }
    return api_for(user or shop.owner).post(
        reverse("project-list"), payload, format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())
    )


def act(shop: Shop, project_id, verb, user=None, **body):
    return api_for(user or shop.owner).post(
        reverse(f"project-{verb}", args=[project_id]), body, format="json"
    )


def balance(shop: Shop) -> Decimal:
    with company_context(shop.company.id):
        return account_balance(Account.objects.get(customer=shop.customer))


def test_a_project_starts_at_the_quote_with_every_stage(shop):
    response = create(shop)
    assert response.status_code == 201, response.data
    assert response.data["stage"] == "quote" and response.data["status"] == "active"
    assert [step["stage"] for step in response.data["steps"]] == list(STAGES)
    assert len(response.data["instalments"]) == 2


def test_the_instalments_must_add_up(shop):
    response = create(shop, amount="250000.00")
    assert response.status_code == 400


def test_the_building_must_be_the_customers(shop):
    from apps.customers.models import Customer, CustomerType

    with company_context(shop.company.id):
        other = Customer.objects.create(
            company=shop.company, type=CustomerType.CORPORATE, legal_name="Baska"
        )
    response = create(shop, customer=str(other.id))
    assert response.status_code == 409


def test_instalments_post_as_they_fall_due(shop):
    create(shop)
    assert post_project_instalments.call() == 1
    assert balance(shop) == Decimal("100000.00")
    assert post_project_instalments.call() == 0


def test_stages_advance_in_order_and_record_the_day(shop):
    project = create(shop).data
    moved = act(shop, project["id"], "advance").data
    assert moved["stage"] == "contract"
    assert moved["steps"][0]["done_on"] == str(TODAY)
    planned = act(
        shop,
        project["id"],
        "step",
        stage="installation",
        planned_on=str(TODAY + timedelta(days=30)),
        responsible=str(shop.tech.id),
        note="Ray montaji",
    ).data
    step = next(row for row in planned["steps"] if row["stage"] == "installation")
    assert step["responsible_name"] and step["note"] == "Ray montaji"


def test_handover_makes_the_lift(shop):
    project = create(shop).data
    for _ in range(len(STAGES) - 1):
        assert act(shop, project["id"], "advance").status_code == 200
    assert act(shop, project["id"], "advance").status_code == 409
    done = act(
        shop,
        project["id"],
        "handover",
        name="B Blok",
        ce_certificate_number="CE-1",
        next_inspection_date=str(TODAY + timedelta(days=365)),
    )
    assert done.status_code == 200, done.data
    assert done.data["status"] == "handed_over" and done.data["elevator_name"] == "B Blok"
    with company_context(shop.company.id):
        lift = Elevator.objects.get(pk=done.data["elevator"])
        assert lift.building_id == shop.building.id and lift.ce_certificate_number == "CE-1"
        assert lift.qr_token and lift.commissioning_date == TODAY
    assert act(shop, project["id"], "advance").status_code == 409


def test_handover_only_at_the_last_stage(shop):
    project = create(shop).data
    assert act(shop, project["id"], "handover", name="x").status_code == 409


def test_cancelling_reverses_what_posted(shop):
    project = create(shop).data
    post_project_instalments.call()
    response = act(shop, project["id"], "cancel", reason="Musteri vazgecti")
    assert response.status_code == 200 and response.data["status"] == "cancelled"
    assert balance(shop) == 0
    assert post_project_instalments.call() == 0
    with company_context(shop.company.id):
        assert Project.objects.get().cancel_reason == "Musteri vazgecti"


def test_the_accountant_reads_and_the_technician_stays_out(shop):
    create(shop)
    assert api_for(shop.accountant).get(reverse("project-list")).status_code == 200
    assert create(shop, user=shop.accountant).status_code == 403
    assert api_for(shop.tech).get(reverse("project-list")).status_code == 403
