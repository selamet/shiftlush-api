"""Activating a draft contract.

Every contract is created as a draft and nothing else moves it forward, so a
firm with only drafts could not record a visit (NO_ACTIVE_CONTRACT_FOR_ELEVATOR).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.contracts.models import (
    Contract,
    ContractElevator,
    ContractStatus,
    PricingType,
    Scope,
)
from apps.customers.models import Customer, CustomerType
from apps.elevators.models import Elevator
from apps.properties.models import Building, BuildingType
from apps.users.models import Role, User
from apps.users.services import issue_tokens, register_company
from core.context import company_context, system_context
from core.error_codes import ErrorCode
from core.scheduling import local_today
from tests.visit_forms import monthly_form

PASSWORD = "correct-horse-battery"


def api_for(user: User) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(user).access}")
    return client


@pytest.fixture
def firm(db):
    company, owner = register_company(
        legal_name="Firm Ltd",
        display_name="Firm",
        first_name="F",
        last_name="Owner",
        email="owner@example.com",
        password=PASSWORD,
    )
    with company_context(company.id):
        customer = Customer.objects.create(
            company=company, type=CustomerType.CORPORATE, legal_name="Cust"
        )
        building = Building.objects.create(
            company=company,
            customer=customer,
            name="B1",
            type=BuildingType.RESIDENTIAL,
            address_note="x",
        )
        elevator = Elevator.objects.create(company=company, building=building, qr_token="b" * 24)
        contract = Contract.objects.create(
            company=company,
            customer=customer,
            contract_number="C-1",
            status=ContractStatus.DRAFT,
            scope=Scope.MAINTENANCE_ONLY,
            start_date=local_today() - timedelta(days=30),
            end_date=local_today() + timedelta(days=335),
            pricing_type=PricingType.FLAT,
            monthly_fee="1000.00",
            vat_rate="20.00",
        )
        ContractElevator.objects.create(
            company=company, contract=contract, elevator=elevator, added_at=local_today()
        )
    return company, owner, elevator, contract


def activate(user: User, contract: Contract) -> Any:
    return api_for(user).post(reverse("contract-activate", args=[contract.id]))


def status_of(contract: Contract) -> str:
    # The default manager is tenant-scoped, so a bare refresh_from_db finds nothing here.
    return Contract.unscoped.get(pk=contract.pk).status


def colleague(company: Any, role: str) -> User:
    with system_context():
        return User.objects.create_user(
            email=f"{role}@example.com",
            password=PASSWORD,
            company=company,
            first_name="X",
            last_name="Y",
            role=role,
        )


def test_owner_activates_a_draft(firm):
    _, owner, _, contract = firm
    response = activate(owner, contract)
    assert response.status_code == 200, response.data
    assert response.json()["status"] == "active"
    assert status_of(contract) == ContractStatus.ACTIVE


def test_operations_may_activate_too(firm):
    company, _, _, contract = firm
    assert activate(colleague(company, Role.OPERATIONS), contract).status_code == 200


@pytest.mark.parametrize("status", ["active", "expired", "terminated", "renewed"])
def test_only_a_draft_is_activated(firm, status):
    _, owner, _, contract = firm
    # A queryset update: a bare save() goes through the tenant-scoped manager.
    Contract.unscoped.filter(pk=contract.pk).update(
        status=status, terminated_at=local_today() if status == "terminated" else None
    )
    response = activate(owner, contract)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == ErrorCode.CONTRACT_NOT_DRAFT.value
    assert status_of(contract) == status


@pytest.mark.parametrize("role", [Role.TECHNICIAN, Role.ACCOUNTANT])
def test_technician_and_accountant_cannot_activate(firm, role):
    company, _, _, contract = firm
    assert activate(colleague(company, role), contract).status_code == 403
    assert status_of(contract) == ContractStatus.DRAFT


def test_a_visit_is_accepted_once_the_contract_is_active(firm):
    _, owner, elevator, contract = firm
    token = issue_tokens(owner).access

    def client_with_key(key: str) -> APIClient:
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_IDEMPOTENCY_KEY=key)
        return client

    payload = {
        "elevator": str(elevator.id),
        "contract": str(contract.id),
        "technician": str(owner.id),
        "visit_date": str(local_today()),
        "status": "completed",
        "signature_status": "not_present",
        **monthly_form(elevator.company_id),
    }

    before = client_with_key("k-before").post(
        reverse("maintenance-visit-list"), payload, format="json"
    )
    assert before.status_code == 422, before.data
    assert before.data["error"]["code"] == ErrorCode.NO_ACTIVE_CONTRACT_FOR_ELEVATOR.value

    assert activate(owner, contract).status_code == 200

    after = client_with_key("k-after").post(
        reverse("maintenance-visit-list"), payload, format="json"
    )
    assert after.status_code == 201, after.data


def test_elevator_read_carries_the_contract_status(firm):
    _, owner, elevator, contract = firm
    url = reverse("elevator-detail", args=[elevator.id])

    assert api_for(owner).get(url).json()["current_contract"]["status"] == "draft"
    activate(owner, contract)
    assert api_for(owner).get(url).json()["current_contract"]["status"] == "active"
