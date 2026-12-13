"""The contract lifecycle rules of GH-172.

Renewal can hand the lifts over without a gap, activation refuses a contract
that could not work, and a closed contract's lines are a record rather than
something still being edited.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.contracts import services
from apps.contracts.models import (
    Contract,
    ContractElevator,
    ContractStatus,
    PricingType,
    Scope,
)
from apps.customers.models import Customer, CustomerType
from apps.elevators.models import Elevator, ElevatorStatus
from apps.properties.models import Building, BuildingType
from apps.users.models import User
from apps.users.services import issue_tokens, register_company
from core.context import company_context
from core.error_codes import ErrorCode
from core.scheduling import local_today

PASSWORD = "correct-horse-battery"
# The product's today, not the test process's: Django runs it in UTC, which
# is a day behind Istanbul between midnight and three.
TODAY = local_today()


def api_for(user: User) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(user).access}")
    return client


def code_of(response: Any) -> str:
    return response.json()["error"]["code"]


def fresh(model: type[Any], pk: Any) -> Any:
    # The default managers are tenant-scoped; read past them.
    return model.unscoped.get(pk=pk)


class Firm:
    """One company, one customer with a building, and helpers to build on it."""

    def __init__(self) -> None:
        self.company, self.owner = register_company(
            legal_name="Firm Ltd",
            display_name="Firm",
            first_name="F",
            last_name="Owner",
            email="owner@example.com",
            password=PASSWORD,
        )
        self.api = api_for(self.owner)
        self._qr = 0
        with company_context(self.company.id):
            self.customer = Customer.objects.create(
                company=self.company, type=CustomerType.CORPORATE, legal_name="Cust"
            )
            self.building = self.make_building(self.customer)

    def make_building(self, customer: Customer) -> Building:
        return Building.objects.create(
            company=self.company,
            customer=customer,
            name=f"B-{customer.legal_name}",
            type=BuildingType.RESIDENTIAL,
            address_note="x",
        )

    def lift(
        self, *, building: Building | None = None, status: str = ElevatorStatus.UNCONTRACTED
    ) -> Elevator:
        self._qr += 1
        with company_context(self.company.id):
            return Elevator.objects.create(
                company=self.company,
                building=building or self.building,
                qr_token=f"{self._qr:024d}",
                status=status,
            )

    def contract(
        self,
        *,
        status: str = ContractStatus.ACTIVE,
        lifts: list[Elevator] | None = None,
        start: date = TODAY - timedelta(days=300),
        end: date = TODAY + timedelta(days=65),
        vat_rate: str | None = "20.00",
        number: str | None = None,
    ) -> Contract:
        with company_context(self.company.id):
            contract = Contract.objects.create(
                company=self.company,
                customer=self.customer,
                contract_number=number or f"C-{Contract.unscoped.count() + 1}",
                status=status,
                scope=Scope.MAINTENANCE_ONLY,
                start_date=start,
                end_date=end,
                pricing_type=PricingType.PER_ELEVATOR,
                monthly_fee="1000.00",
                vat_rate=vat_rate,
                terminated_at=TODAY if status == ContractStatus.TERMINATED else None,
            )
            for lift in lifts or []:
                ContractElevator.objects.create(
                    company=self.company,
                    contract=contract,
                    elevator=lift,
                    unit_price="500.00",
                    added_at=start,
                )
                if lift.status == ElevatorStatus.UNCONTRACTED:
                    lift.status = ElevatorStatus.ACTIVE
                    lift.save(update_fields=["status"])
        return contract

    def expire(self, contract: Contract) -> None:
        with company_context(self.company.id):
            services.expire(fresh(Contract, contract.pk), today=TODAY)

    def terminate(self, contract: Contract) -> None:
        with company_context(self.company.id):
            services.terminate(contract=contract, terminated_at=TODAY, reason="moved")

    def open_lines(self, contract: Contract) -> list[ContractElevator]:
        return list(ContractElevator.unscoped.filter(contract=contract, removed_at__isnull=True))


@pytest.fixture
def firm(db) -> Firm:
    return Firm()


def renew(firm: Firm, contract: Contract, **body: Any) -> Any:
    start, end = services.next_term(contract.start_date, contract.end_date)
    payload = {"start_date": start.isoformat(), "end_date": end.isoformat(), **body}
    return firm.api.post(reverse("contract-renew", args=[contract.id]), payload, format="json")


# --- Renewal -----------------------------------------------------------------


def test_renewal_left_as_a_draft_by_default(firm: Firm) -> None:
    contract = firm.contract(lifts=[firm.lift()])

    response = renew(firm, contract)

    assert response.status_code == 201, response.json()
    assert response.json()["status"] == "draft"


def test_renewal_with_activate_leaves_no_lift_without_an_active_contract(firm: Firm) -> None:
    lifts = [firm.lift(), firm.lift()]
    contract = firm.contract(lifts=lifts)

    response = renew(firm, contract, activate=True)

    assert response.status_code == 201, response.json()
    successor = fresh(Contract, response.json()["id"])
    assert successor.status == ContractStatus.ACTIVE
    assert fresh(Contract, contract.pk).status == ContractStatus.RENEWED
    assert {line.elevator_id for line in firm.open_lines(successor)} == {lift.pk for lift in lifts}
    assert all(fresh(Elevator, lift.pk).status == ElevatorStatus.ACTIVE for lift in lifts)


def test_renewal_with_activate_is_refused_whole_when_the_successor_cannot_be_active(
    firm: Firm,
) -> None:
    # copy_terms=False leaves the successor without a VAT rate, so it cannot be
    # activated, and nothing of the renewal may be left behind.
    contract = firm.contract(lifts=[firm.lift()])

    response = renew(firm, contract, activate=True, copy_terms=False)

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_VAT_MISSING
    assert fresh(Contract, contract.pk).status == ContractStatus.ACTIVE
    assert len(firm.open_lines(contract)) == 1
    assert Contract.unscoped.filter(previous_contract=contract).count() == 0


def test_renewing_an_expired_contract_carries_the_lifts_it_let_go(firm: Firm) -> None:
    lifts = [firm.lift(), firm.lift()]
    contract = firm.contract(
        lifts=lifts, start=TODAY - timedelta(days=400), end=TODAY - timedelta(days=35)
    )
    firm.expire(contract)
    assert fresh(Contract, contract.pk).status == ContractStatus.EXPIRED
    assert all(fresh(Elevator, lift.pk).status == ElevatorStatus.UNCONTRACTED for lift in lifts)

    response = renew(firm, fresh(Contract, contract.pk), activate=True)

    assert response.status_code == 201, response.json()
    successor = fresh(Contract, response.json()["id"])
    assert {line.elevator_id for line in firm.open_lines(successor)} == {lift.pk for lift in lifts}
    assert all(fresh(Elevator, lift.pk).status == ElevatorStatus.ACTIVE for lift in lifts)
    assert {line.unit_price for line in firm.open_lines(successor)} == {Decimal("500.00")}


def test_renewing_an_expired_contract_leaves_a_lift_another_contract_took(firm: Firm) -> None:
    kept, taken = firm.lift(), firm.lift()
    contract = firm.contract(
        lifts=[kept, taken], start=TODAY - timedelta(days=400), end=TODAY - timedelta(days=35)
    )
    firm.expire(contract)
    firm.contract(lifts=[fresh(Elevator, taken.pk)], status=ContractStatus.ACTIVE)

    response = renew(firm, fresh(Contract, contract.pk))

    assert response.status_code == 201, response.json()
    successor = fresh(Contract, response.json()["id"])
    assert [line.elevator_id for line in firm.open_lines(successor)] == [kept.pk]


def test_renewing_an_expired_contract_leaves_a_lift_taken_off_before_it_ended(
    firm: Firm,
) -> None:
    stays, removed = firm.lift(), firm.lift()
    contract = firm.contract(
        lifts=[stays, removed], start=TODAY - timedelta(days=400), end=TODAY - timedelta(days=35)
    )
    ContractElevator.unscoped.filter(contract=contract, elevator=removed).update(
        removed_at=TODAY - timedelta(days=100)
    )
    firm.expire(contract)

    response = renew(firm, fresh(Contract, contract.pk))

    successor = fresh(Contract, response.json()["id"])
    assert [line.elevator_id for line in firm.open_lines(successor)] == [stays.pk]


@pytest.mark.parametrize(
    "status", [ContractStatus.DRAFT, ContractStatus.TERMINATED, ContractStatus.RENEWED]
)
def test_only_an_active_or_expired_contract_can_be_renewed(firm: Firm, status: str) -> None:
    contract = firm.contract(status=status)

    response = renew(firm, contract)

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_NOT_RENEWABLE


# --- Activation ----------------------------------------------------------------


def activate(firm: Firm, contract: Contract) -> Any:
    return firm.api.post(reverse("contract-activate", args=[contract.id]))


def test_a_draft_covering_no_lift_cannot_be_activated(firm: Firm) -> None:
    response = activate(firm, firm.contract(status=ContractStatus.DRAFT))

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_HAS_NO_ELEVATORS


def test_a_draft_without_a_vat_rate_cannot_be_activated(firm: Firm) -> None:
    contract = firm.contract(status=ContractStatus.DRAFT, lifts=[firm.lift()], vat_rate=None)

    response = activate(firm, contract)

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_VAT_MISSING


def test_a_draft_whose_term_is_over_cannot_be_activated(firm: Firm) -> None:
    contract = firm.contract(
        status=ContractStatus.DRAFT,
        lifts=[firm.lift()],
        start=TODAY - timedelta(days=400),
        end=TODAY - timedelta(days=1),
    )

    response = activate(firm, contract)

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_ALREADY_ENDED


def test_a_draft_ending_today_can_still_be_activated(firm: Firm) -> None:
    contract = firm.contract(status=ContractStatus.DRAFT, lifts=[firm.lift()], end=TODAY)

    assert activate(firm, contract).status_code == 200


# --- Lines -------------------------------------------------------------------


def add_lifts(firm: Firm, contract: Contract, *lifts: Elevator) -> Any:
    return firm.api.post(
        reverse("contract-add-elevators", args=[contract.id]),
        {"elevator_ids": [str(lift.pk) for lift in lifts]},
        format="json",
    )


def line_url(contract: Contract, lift: Elevator) -> str:
    return reverse("contract-remove-elevator", args=[contract.id, lift.pk])


@pytest.mark.parametrize("status", [ContractStatus.EXPIRED, ContractStatus.RENEWED])
def test_a_closed_contract_takes_no_new_lift(firm: Firm, status: str) -> None:
    response = add_lifts(firm, firm.contract(status=status), firm.lift())

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_CLOSED


def test_a_closed_contract_gives_up_no_lift(firm: Firm) -> None:
    lift = firm.lift()
    contract = firm.contract(status=ContractStatus.EXPIRED, lifts=[lift])

    response = firm.api.delete(line_url(contract, lift))

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_CLOSED


def test_another_customers_lift_cannot_be_put_on_the_contract(firm: Firm) -> None:
    with company_context(firm.company.id):
        other = Customer.objects.create(
            company=firm.company, type=CustomerType.CORPORATE, legal_name="Other"
        )
        elsewhere = firm.make_building(other)
    lift = firm.lift(building=elsewhere)

    response = add_lifts(firm, firm.contract(status=ContractStatus.DRAFT), lift)

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.ELEVATOR_OF_ANOTHER_CUSTOMER
    assert not ContractElevator.unscoped.filter(elevator=lift).exists()


def test_the_unit_price_of_an_open_line_can_be_changed(firm: Firm) -> None:
    lift = firm.lift()
    contract = firm.contract(lifts=[lift])

    response = firm.api.patch(line_url(contract, lift), {"unit_price": "750.00"}, format="json")

    assert response.status_code == 200, response.json()
    assert firm.open_lines(contract)[0].unit_price == Decimal("750.00")


def test_the_unit_price_of_a_closed_contract_stays(firm: Firm) -> None:
    lift = firm.lift()
    contract = firm.contract(status=ContractStatus.EXPIRED, lifts=[lift])

    response = firm.api.patch(line_url(contract, lift), {"unit_price": "750.00"}, format="json")

    assert response.status_code == 422
    assert code_of(response) == ErrorCode.CONTRACT_CLOSED


# --- What ending a contract does to a lift's own status --------------------------


@pytest.mark.parametrize(
    "status", [ElevatorStatus.SEALED, ElevatorStatus.OUT_OF_SERVICE, ElevatorStatus.SUSPENDED]
)
def test_terminating_leaves_a_lifts_own_status(firm: Firm, status: str) -> None:
    lift = firm.lift(status=status)
    contract = firm.contract(lifts=[lift])

    firm.terminate(contract)

    assert fresh(Elevator, lift.pk).status == status


def test_terminating_marks_an_active_lift_uncontracted(firm: Firm) -> None:
    lift = firm.lift()
    contract = firm.contract(lifts=[lift])

    firm.terminate(contract)

    assert fresh(Elevator, lift.pk).status == ElevatorStatus.UNCONTRACTED


def test_expiry_leaves_a_sealed_lift_sealed(firm: Firm) -> None:
    lift = firm.lift(status=ElevatorStatus.SEALED)
    contract = firm.contract(
        lifts=[lift], start=TODAY - timedelta(days=400), end=TODAY - timedelta(days=1)
    )

    firm.expire(contract)

    assert fresh(Elevator, lift.pk).status == ElevatorStatus.SEALED


# --- Status is not a field -------------------------------------------------------


def test_patch_cannot_change_a_contracts_status(firm: Firm) -> None:
    contract = firm.contract(status=ContractStatus.DRAFT)

    response = firm.api.patch(
        reverse("contract-detail", args=[contract.id]), {"status": "active"}, format="json"
    )

    assert response.status_code == 400
    assert fresh(Contract, contract.pk).status == ContractStatus.DRAFT


# --- Ending soon ------------------------------------------------------------------


def test_contracts_can_be_listed_by_end_date(firm: Firm) -> None:
    soon = firm.contract(end=TODAY + timedelta(days=20))
    firm.contract(end=TODAY + timedelta(days=200))

    response = firm.api.get(
        reverse("contract-list"),
        {
            "end_date_after": TODAY.isoformat(),
            "end_date_before": (TODAY + timedelta(days=60)).isoformat(),
        },
    )

    assert response.status_code == 200
    assert [row["id"] for row in response.json()["results"]] == [str(soon.id)]
