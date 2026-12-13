"""A renewal that raises the prices (GH-180).

By hand, with a percent on the renew request; automatically, with the
contract's own `renewal_increase_percent`. Each price is rounded to kuruş on
its own, so the lines add up to what the invoice will say.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from apps.contracts import services
from apps.contracts.models import Contract, ContractElevator
from core.error_codes import ErrorCode
from tests.test_contract_lifecycle import TODAY, Firm, fresh, renew


@pytest.fixture
def firm(db: None) -> Firm:
    return Firm()


def lines(contract_id: UUID | str) -> list[Decimal]:
    return sorted(
        line.unit_price
        for line in ContractElevator.unscoped.filter(contract_id=contract_id)
        if line.unit_price is not None
    )


def test_a_renewal_raises_the_fee_and_every_line(firm: Firm) -> None:
    contract = firm.contract(lifts=[firm.lift(), firm.lift()])

    response = renew(firm, contract, price_increase_percent="40")

    assert response.status_code == 201, response.data
    successor = fresh(Contract, response.data["id"])
    assert successor.monthly_fee == Decimal("1400.00")
    assert lines(successor.pk) == [Decimal("700.00"), Decimal("700.00")]


def test_each_price_is_rounded_to_kurus(firm: Firm) -> None:
    contract = firm.contract(lifts=[firm.lift()])

    response = renew(firm, contract, price_increase_percent="33.33")

    successor = fresh(Contract, response.data["id"])
    # 500 * 1.3333 = 666.65; 1000 * 1.3333 = 1333.30
    assert lines(successor.pk) == [Decimal("666.65")]
    assert successor.monthly_fee == Decimal("1333.30")


def test_without_an_increase_the_prices_are_copied(firm: Firm) -> None:
    contract = firm.contract(lifts=[firm.lift()])

    response = renew(firm, contract)

    assert lines(response.data["id"]) == [Decimal("500.00")]


def test_an_increase_without_terms_is_refused(firm: Firm) -> None:
    contract = firm.contract(lifts=[firm.lift()])

    response = renew(firm, contract, copy_terms=False, price_increase_percent="10")

    assert response.status_code == 400
    details = response.data["error"]["details"]
    assert [d["code"] for d in details if d["field"] == "price_increase_percent"] == [
        ErrorCode.PRICE_INCREASE_WITHOUT_TERMS.value
    ]


def test_auto_renewal_applies_the_contracts_own_rate(firm: Firm) -> None:
    contract = firm.contract(lifts=[firm.lift()], end=TODAY - timedelta(days=1))
    Contract.unscoped.filter(pk=contract.pk).update(
        auto_renew=True, renewal_increase_percent=Decimal("25")
    )

    firm.expire(contract)

    successor = Contract.unscoped.get(previous_contract=contract)
    assert successor.monthly_fee == Decimal("1250.00")
    assert lines(successor.pk) == [Decimal("625.00")]
    # The rate carries on, so next year's renewal rises again.
    assert successor.renewal_increase_percent == Decimal("25.00")


def test_the_rate_is_set_on_the_contract(firm: Firm) -> None:
    contract = firm.contract()

    response = firm.api.patch(
        f"/api/v1/contracts/{contract.id}/", {"renewal_increase_percent": "30"}, format="json"
    )

    assert response.status_code == 200, response.data
    assert response.data["renewal_increase_percent"] == "30.00"


def test_raised_leaves_none_alone() -> None:
    assert services.raised(None, Decimal("10")) is None
    assert services.raised(Decimal("10.00"), None) == Decimal("10.00")
