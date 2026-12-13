"""Closing a fault with what the repair is billed at (GH-184).

The office states labour and parts, net of VAT, when it closes the fault; the
fault's invoice line then arrives priced instead of waiting for the accountant.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from apps.billing.models import InvoiceLine, InvoiceLineKind
from apps.faults import services as fault_services
from apps.faults.models import Fault, FaultStatus
from core.context import company_context
from tests.test_billing import Firm, closed_fault, run
from tests.test_faults import Shop

D = Decimal


@pytest.fixture
def shop(db: None) -> Shop:
    return Shop()


@pytest.fixture
def firm(db: None) -> Firm:
    return Firm()


def resolved(shop: Shop) -> Any:
    fault_id = shop.report()["id"]
    shop.act(fault_id, "assign", technician=str(shop.tech.id))
    shop.act(fault_id, "arrive", by=shop.tech)
    shop.act(fault_id, "resolve", by=shop.tech, parts_used="Kapi kilidi")
    return fault_id


def test_closing_with_amounts_stores_them(shop: Shop) -> None:
    fault_id = resolved(shop)

    response = shop.act(fault_id, "close", labour_amount="750.00", parts_amount="1250.50")

    assert response.status_code == 200, response.data
    assert response.data["status"] == FaultStatus.CLOSED
    assert response.data["labour_amount"] == "750.00"
    assert response.data["parts_amount"] == "1250.50"


def test_closing_without_a_body_still_works(shop: Shop) -> None:
    fault_id = resolved(shop)

    response = shop.act(fault_id, "close")

    assert response.status_code == 200
    assert response.data["labour_amount"] is None
    assert response.data["parts_amount"] is None


def test_a_negative_amount_is_refused(shop: Shop) -> None:
    fault_id = resolved(shop)

    response = shop.act(fault_id, "close", labour_amount="-1")

    assert response.status_code == 400
    assert shop.fault(fault_id).status == FaultStatus.RESOLVED


def fault_lines(firm: Firm) -> list[InvoiceLine]:
    with company_context(firm.company.id):
        return list(InvoiceLine.objects.filter(kind=InvoiceLineKind.FAULT))


def test_a_priced_fault_arrives_in_the_draft_priced(firm: Firm) -> None:
    lift = firm.lift()
    firm.contract(start=date(2026, 9, 15), end=date(2027, 9, 14), lifts=[(lift, None, None, None)])
    fault = closed_fault(firm, lift, reported=date(2026, 9, 20), closed=date(2026, 10, 2))
    Fault.unscoped.filter(pk=fault.pk).update(labour_amount=D("750.00"), parts_amount=D("1250.50"))

    run(date(2026, 10, 15))

    (line,) = fault_lines(firm)
    assert line.needs_price is False
    assert line.unit_price == D("2000.50")
    assert line.amount == D("2000.50")
    (draft,) = firm.drafts()
    assert draft.subtotal == D("1000.00") + D("2000.50")


def test_labour_alone_is_a_price(firm: Firm) -> None:
    lift = firm.lift()
    firm.contract(start=date(2026, 9, 15), end=date(2027, 9, 14), lifts=[(lift, None, None, None)])
    fault = closed_fault(firm, lift, reported=date(2026, 9, 20), closed=date(2026, 10, 2))
    Fault.unscoped.filter(pk=fault.pk).update(labour_amount=D("400.00"))

    run(date(2026, 10, 15))

    (line,) = fault_lines(firm)
    assert (line.needs_price, line.amount) == (False, D("400.00"))


def test_an_unpriced_fault_still_waits_for_the_accountant(firm: Firm) -> None:
    lift = firm.lift()
    firm.contract(start=date(2026, 9, 15), end=date(2027, 9, 14), lifts=[(lift, None, None, None)])
    closed_fault(firm, lift, reported=date(2026, 9, 20), closed=date(2026, 10, 2))

    run(date(2026, 10, 15))

    (line,) = fault_lines(firm)
    assert line.needs_price is True
    assert line.unit_price is None


def test_repair_price() -> None:
    class Stub:
        labour_amount: Decimal | None = None
        parts_amount: Decimal | None = None

    stub = Stub()
    assert fault_services.repair_price(stub) is None  # type: ignore[arg-type]
    stub.parts_amount = D("10.00")
    assert fault_services.repair_price(stub) == D("10.00")  # type: ignore[arg-type]
