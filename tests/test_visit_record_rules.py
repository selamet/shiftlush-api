"""The maintenance record rules of GH-174.

A visit cannot be dated after today, every visit says whose lift it was, and
the visits with an attention answer can be asked for.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.urls import reverse

from apps.maintenance.models import ChecklistResult
from core.error_codes import ErrorCode
from core.scheduling import local_today
from tests import test_maintenance_visits
from tests.test_maintenance_visit_create import api_for, body, post

visit_fixture = test_maintenance_visits.visit_fixture


def field_code(response: Any, field: str) -> str:
    details = response.data["error"]["details"]
    return next(d["code"] for d in details if d["field"].split(".")[0] == field)


def record(owner: Any, elevator: Any, contract: Any, key: str, **extra: Any) -> Any:
    return post(owner, body(elevator, contract, owner, **extra), key=key)


class TestTheVisitDate:
    def test_tomorrow_is_refused(self, visit_fixture):
        _, owner, elevator, contract = visit_fixture

        response = record(
            owner, elevator, contract, "k1", visit_date=str(local_today() + timedelta(days=1))
        )

        assert response.status_code == 400, response.data
        assert field_code(response, "visit_date") == ErrorCode.VISIT_DATE_IN_FUTURE.value

    def test_an_earlier_day_is_accepted(self, visit_fixture):
        # The office types in paper forms after the fact, and the outbox may
        # send a visit days late.
        _, owner, elevator, contract = visit_fixture

        response = record(
            owner, elevator, contract, "k1", visit_date=str(local_today() - timedelta(days=3))
        )

        assert response.status_code == 201, response.data

    def test_an_edit_cannot_move_a_visit_into_the_future(self, visit_fixture):
        _, owner, elevator, contract = visit_fixture
        created = record(owner, elevator, contract, "k1")
        assert created.status_code == 201, created.data

        response = api_for(owner).patch(
            reverse("maintenance-visit-detail", args=[created.data["id"]]),
            {"visit_date": str(local_today() + timedelta(days=2))},
            format="json",
        )

        assert response.status_code == 400, response.data
        assert field_code(response, "visit_date") == ErrorCode.VISIT_DATE_IN_FUTURE.value


class TestTheCustomer:
    def test_every_visit_says_whose_lift_it_was(self, visit_fixture):
        _, owner, elevator, contract = visit_fixture
        created = record(owner, elevator, contract, "k1")

        listed = api_for(owner).get(reverse("maintenance-visit-list")).data["results"][0]

        customer = elevator.building.customer
        for data in (created.data, listed):
            assert str(data["customer"]) == str(customer.id)
            assert data["customer_name"] == customer.legal_name


class TestTheAttentionFilter:
    def test_it_separates_visits_with_an_attention_answer(self, visit_fixture):
        company, owner, elevator, contract = visit_fixture
        clean = record(owner, elevator, contract, "k1")
        flagged = record(
            owner,
            elevator,
            contract,
            "k2",
            visit_date=str(local_today() - timedelta(days=1)),
        )
        assert clean.status_code == flagged.status_code == 201
        # One answer turned to attention on the second visit.
        item = flagged.data["items"][0]
        response = api_for(owner).patch(
            reverse("maintenance-visit-detail", args=[flagged.data["id"]]),
            {
                "items": [
                    {
                        "template_item": str(answer["template_item"]),
                        "result": ChecklistResult.ATTENTION_NEEDED
                        if answer["id"] == item["id"]
                        else answer["result"],
                        "note": answer["note"],
                    }
                    for answer in flagged.data["items"]
                ]
            },
            format="json",
        )
        assert response.status_code == 200, response.data

        url = reverse("maintenance-visit-list")
        with_attention = api_for(owner).get(url, {"attention": "true"}).data["results"]
        without = api_for(owner).get(url, {"attention": "false"}).data["results"]

        assert [row["id"] for row in with_attention] == [flagged.data["id"]]
        assert [row["id"] for row in without] == [clean.data["id"]]
