"""What an attention answer leads to (GH-176).

The office hears about a visit recorded with attention answers, and a fault
opened for them is linked to the visit it came from.
"""

from __future__ import annotations

from typing import Any

from django.urls import reverse

from apps.elevators.models import Elevator
from apps.faults.models import Fault
from apps.maintenance.models import ChecklistResult
from apps.notifications.models import Notification, NotificationKind
from apps.users.models import Role
from core.context import company_context
from core.error_codes import ErrorCode
from tests import test_maintenance_visits
from tests.test_faults import make_user
from tests.test_maintenance_visit_create import api_for, body, post

visit_fixture = test_maintenance_visits.visit_fixture


def flagged_body(elevator: Any, contract: Any, owner: Any, flagged: int) -> dict[str, Any]:
    payload = body(elevator, contract, owner)
    for answer in payload["items"][:flagged]:
        answer["result"] = ChecklistResult.ATTENTION_NEEDED
        # F5: some default items ask why.
        answer["note"] = "worn"
    return payload


def notices(user: Any) -> list[Notification]:
    return list(Notification.unscoped.filter(recipient=user, kind=NotificationKind.VISIT_ATTENTION))


class TestTheOfficeHears:
    def test_a_visit_with_attention_answers_notifies_the_office(self, visit_fixture):
        company, owner, elevator, contract = visit_fixture
        admin = make_user(company, Role.ADMIN, "admin@example.com")

        response = post(owner, flagged_body(elevator, contract, owner, 7), key="k1")

        assert response.status_code == 201, response.data
        [notice] = notices(admin)
        assert notice.subject_type == "maintenance_visit"
        assert str(notice.subject_id) == response.data["id"]
        assert notice.data["count"] == 7
        assert len(notice.data["items"]) == 5
        assert all(notice.data["items"])
        # The person who recorded it wrote the answers.
        assert notices(owner) == []

    def test_a_visit_without_one_notifies_nobody(self, visit_fixture):
        company, owner, elevator, contract = visit_fixture
        admin = make_user(company, Role.ADMIN, "admin@example.com")

        response = post(owner, body(elevator, contract, owner), key="k1")

        assert response.status_code == 201, response.data
        assert notices(admin) == []


class TestAFaultFromAVisit:
    def test_the_fault_is_linked_and_shown_on_the_visit(self, visit_fixture):
        _, owner, elevator, contract = visit_fixture
        visit = post(owner, flagged_body(elevator, contract, owner, 1), key="k1").data

        created = api_for(owner).post(
            reverse("fault-list"),
            {
                "elevator": str(elevator.id),
                "description": "Kabin aydınlatması çalışmıyor.",
                "source_visit": visit["id"],
            },
            format="json",
        )

        assert created.status_code == 201, created.data
        assert str(created.data["source_visit"]) == visit["id"]
        read = api_for(owner).get(reverse("maintenance-visit-detail", args=[visit["id"]]))
        assert read.data["opened_faults"] == [
            {
                "id": str(created.data["id"]),
                "reference": created.data["reference"],
                "status": created.data["status"],
            }
        ]

    def test_a_visit_of_another_lift_is_refused(self, visit_fixture):
        company, owner, elevator, contract = visit_fixture
        visit = post(owner, flagged_body(elevator, contract, owner, 1), key="k1").data
        with company_context(company.id):
            other = Elevator.objects.create(
                company=company, building=elevator.building, qr_token="c" * 24
            )

        response = api_for(owner).post(
            reverse("fault-list"),
            {"elevator": str(other.id), "description": "x", "source_visit": visit["id"]},
            format="json",
        )

        assert response.status_code == 400, response.data
        details = response.data["error"]["details"]
        assert [d["code"] for d in details if d["field"] == "source_visit"] == [
            ErrorCode.FAULT_VISIT_OTHER_ELEVATOR.value
        ]
        assert not Fault.unscoped.filter(elevator=other).exists()

    def test_a_fault_without_a_visit_has_none(self, visit_fixture):
        _, owner, elevator, _ = visit_fixture

        created = api_for(owner).post(
            reverse("fault-list"),
            {"elevator": str(elevator.id), "description": "x"},
            format="json",
        )

        assert created.status_code == 201, created.data
        assert created.data["source_visit"] is None
