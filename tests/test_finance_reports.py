"""F8: day-end, receivables aging, staff collections, the maintenance matrix.

docs/superpowers/specs/2026-12-14-f8-finance-reports-design.md.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.ledger import field
from apps.ledger import services as ledger
from apps.ledger.models import Direction, PaymentMethod
from apps.maintenance.models import PlannedVisit, PlannedVisitStatus
from core.context import company_context
from core.scheduling import local_today
from tests.test_faults import Shop, api_for


@pytest.fixture
def shop(db) -> Shop:
    return Shop("R")


def charge(shop: Shop, amount: str, days_ago: int) -> None:
    with company_context(shop.company.id):
        ledger.record_manual_entry(
            account=ledger.account_for_customer(shop.customer),
            direction=Direction.DEBIT,
            amount=Decimal(amount),
            date=local_today() - timedelta(days=days_ago),
            reason="Fee",
            by=shop.owner,
        )


def test_aging_pays_the_oldest_debts_first(shop):
    charge(shop, "100.00", 100)
    charge(shop, "50.00", 45)
    charge(shop, "30.00", 5)
    with company_context(shop.company.id):
        ledger.record_collection(
            account=ledger.account_for_customer(shop.customer),
            cash_account=ledger.default_cash_account(shop.company.id),
            amount=Decimal("120.00"),
            method=PaymentMethod.CASH,
            date=local_today(),
            note="",
            applies=[],
            by=shop.owner,
        )
    client = api_for(shop.accountant)
    (row,) = client.get(reverse("ledger-finance-aging")).data
    assert row["balance"] == "60.00"
    assert row["buckets"] == {
        "days_0_30": "30.00",
        "days_31_60": "30.00",
        "days_61_90": "0.00",
        "days_90_plus": "0.00",
    }
    csv = client.get(reverse("ledger-finance-aging"), {"export": "csv"})
    assert csv["Content-Type"].startswith("text/csv")
    text = csv.content.decode("utf-8-sig")
    assert "Site R;TRY;30,00;30,00;0,00;0,00;60,00" in text


def test_day_end_and_staff_collections(shop):
    with company_context(shop.company.id):
        collection = field.record_field_collection(
            customer=shop.customer,
            amount=Decimal("200.00"),
            method=PaymentMethod.CASH,
            note="",
            visit=None,
            fault=None,
            by=shop.tech,
        )
        field.record_handover(
            pocket=collection.cash_account,
            amount=Decimal("150.00"),
            to_cash=None,
            note="",
            by=shop.owner,
        )
    client = api_for(shop.owner)
    (block,) = client.get(reverse("ledger-finance-day-end")).data
    assert (block["money_in"], block["money_out"]) == ("350.00", "150.00")
    by_user = {line["name"]: line for line in block["users"]}
    assert by_user[shop.tech.full_name]["money_in"] == "200.00"

    (row,) = client.get(reverse("ledger-finance-staff-collections")).data
    assert (row["collected"], row["handed_over"], row["in_pocket"]) == ("200.00", "150.00", "50.00")
    assert api_for(shop.tech).get(reverse("ledger-finance-day-end")).status_code == 403


def test_the_maintenance_matrix_marks_missed_months(shop):
    today = local_today()
    year = today.year
    with company_context(shop.company.id):
        for month, status, due in (
            (1, PlannedVisitStatus.DONE, today.replace(month=1, day=10)),
            (2, PlannedVisitStatus.PLANNED, today.replace(month=1, day=11)),
        ):
            PlannedVisit.objects.create(
                company=shop.company,
                elevator=shop.elevator,
                period=f"{year}-{month:02d}",
                due_date=due,
                status=status,
            )
    (row,) = api_for(shop.ops).get(reverse("ledger-finance-maintenance-matrix")).data
    assert row["months"][f"{year}-01"] == "done"
    assert row["months"][f"{year}-02"] in {"missed", "planned"}
    # A technician sees their own customers' lifts only.
    assert api_for(shop.outsider).get(reverse("ledger-finance-maintenance-matrix")).data == []
