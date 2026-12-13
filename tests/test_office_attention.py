"""The office's home: what needs it today, as counts (GH-178).

Each count must match the list its card links to, and a section the role may
not read is null.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.urls import reverse

from apps.contracts.models import Contract, ContractStatus, PricingType, Scope
from apps.maintenance.models import ChecklistResult, PlannedVisit, PlannedVisitStatus
from apps.maintenance.services import period_of
from apps.users.models import Role
from core.context import company_context
from core.scheduling import local_today
from tests import test_maintenance_visits
from tests.test_faults import make_user
from tests.test_maintenance_visit_create import api_for, body, post

visit_fixture = test_maintenance_visits.visit_fixture


def attention(user: Any) -> Any:
    return api_for(user).get(reverse("attention"))


def flagged(elevator: Any, contract: Any, owner: Any) -> dict[str, Any]:
    payload = body(elevator, contract, owner)
    payload["items"][0]["result"] = ChecklistResult.ATTENTION_NEEDED
    return payload


class TestTheCounts:
    def test_an_empty_firm_has_nothing_waiting(self, visit_fixture):
        _, owner, _, _ = visit_fixture

        data = attention(owner).json()

        assert data["plan"] == {"period": period_of(local_today()), "overdue": 0, "unassigned": 0}
        assert data["faults"] == {"active": 0, "emergency": 0, "unassigned": 0}
        assert data["visits"]["attention_without_fault"] == 0
        assert data["contracts"] == {"ending": 0, "drafts": 0}
        assert data["billing"] == {"drafts": 0, "needs_price": 0}

    def test_each_kind_of_work_is_counted(self, visit_fixture):
        company, owner, elevator, contract = visit_fixture
        today = local_today()
        with company_context(company.id):
            PlannedVisit.objects.create(
                company=company,
                elevator=elevator,
                period=period_of(today),
                due_date=today - timedelta(days=1),
                status=PlannedVisitStatus.PLANNED,
            )
            Contract.objects.create(
                company=company,
                customer=contract.customer,
                contract_number="C-2",
                status=ContractStatus.ACTIVE,
                scope=Scope.MAINTENANCE_ONLY,
                start_date=today - timedelta(days=300),
                end_date=today + timedelta(days=10),
                pricing_type=PricingType.FLAT,
                monthly_fee="1000.00",
            )
        faults = reverse("fault-list")
        api_for(owner).post(
            faults,
            {"elevator": str(elevator.id), "description": "x", "someone_trapped": True},
            format="json",
        )
        visit = post(owner, flagged(elevator, contract, owner), key="k1")
        assert visit.status_code == 201, visit.data

        data = attention(owner).json()

        # The planned row is overdue and unassigned; the visit then closed it.
        assert data["faults"] == {"active": 1, "emergency": 1, "unassigned": 1}
        assert data["visits"]["attention_without_fault"] == 1
        assert data["contracts"]["ending"] == 1

    def test_a_fault_opened_from_the_visit_takes_it_off(self, visit_fixture):
        _, owner, elevator, contract = visit_fixture
        visit = post(owner, flagged(elevator, contract, owner), key="k1").data
        api_for(owner).post(
            reverse("fault-list"),
            {"elevator": str(elevator.id), "description": "x", "source_visit": visit["id"]},
            format="json",
        )

        assert attention(owner).json()["visits"]["attention_without_fault"] == 0

    def test_the_count_matches_the_list_it_links_to(self, visit_fixture):
        _, owner, elevator, contract = visit_fixture
        post(owner, flagged(elevator, contract, owner), key="k1")
        post(owner, body(elevator, contract, owner), key="k2")
        data = attention(owner).json()

        rows = api_for(owner).get(
            reverse("maintenance-visit-list"),
            {
                "attention": "true",
                "has_fault": "false",
                "visit_date_after": data["visits"]["since"],
            },
        )

        assert rows.data["pagination"]["total"] == data["visits"]["attention_without_fault"] == 1


class TestWhoSeesWhat:
    def test_an_accountant_sees_billing_and_not_the_plan(self, visit_fixture):
        company, _, _, _ = visit_fixture
        accountant = make_user(company, Role.ACCOUNTANT, "acct@example.com")

        data = attention(accountant).json()

        assert data["billing"] is not None
        assert data["plan"] is None
        assert data["faults"] is None

    def test_a_technician_is_refused(self, visit_fixture):
        company, _, _, _ = visit_fixture
        technician = make_user(company, Role.TECHNICIAN, "tech@example.com")

        assert attention(technician).status_code == 403
