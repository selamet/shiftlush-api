"""An invoice draft says how many lifts missed their maintenance (GH-182).

A draft covers a period already over, so a planned visit still `planned` in
it is maintenance that did not happen, and the invoice would bill it unseen.
"""

from __future__ import annotations

from datetime import date

from django.urls import reverse

from apps.elevators.models import Elevator
from apps.maintenance.models import PlannedVisit, PlannedVisitStatus
from core.context import company_context
from tests.test_billing import Firm, run
from tests.test_billing import firm as firm
from tests.test_faults import api_for


def plan(
    firm: Firm, elevator: Elevator, due: date, status: str = PlannedVisitStatus.PLANNED
) -> None:
    with company_context(firm.company.id):
        PlannedVisit.objects.create(
            company=firm.company,
            elevator=elevator,
            period=due.strftime("%Y-%m"),
            due_date=due,
            status=status,
        )


def pending_of(firm: Firm) -> list[int]:
    response = api_for(firm.accountant).get(reverse("invoice-draft-list"))
    return [row["maintenance_pending"] for row in response.data["results"]]


def test_counts_each_lift_whose_visit_in_the_period_was_not_done(firm: Firm) -> None:
    done, missed, other_missed = firm.lift(), firm.lift(), firm.lift()
    firm.contract(
        start=date(2026, 9, 15),
        end=date(2027, 9, 14),
        lifts=[(lift, None, None, None) for lift in (done, missed, other_missed)],
    )
    plan(firm, done, date(2026, 9, 30), PlannedVisitStatus.DONE)
    plan(firm, missed, date(2026, 9, 30))
    plan(firm, other_missed, date(2026, 10, 10))
    # Outside the 15 Sep - 14 Oct period: not this invoice's business.
    plan(firm, done, date(2026, 10, 31))

    run(date(2026, 10, 15))

    assert pending_of(firm) == [2]


def test_zero_when_every_visit_was_done(firm: Firm) -> None:
    lift = firm.lift()
    firm.contract(start=date(2026, 9, 15), end=date(2027, 9, 14), lifts=[(lift, None, None, None)])
    plan(firm, lift, date(2026, 9, 30), PlannedVisitStatus.DONE)

    run(date(2026, 10, 15))

    assert pending_of(firm) == [0]


def test_a_lift_on_another_contract_is_not_counted(firm: Firm) -> None:
    ours, theirs = firm.lift(), firm.lift()
    firm.contract(start=date(2026, 9, 15), end=date(2027, 9, 14), lifts=[(ours, None, None, None)])
    plan(firm, theirs, date(2026, 9, 30))

    run(date(2026, 10, 15))

    assert pending_of(firm) == [0]


def test_the_detail_carries_it_too(firm: Firm) -> None:
    lift = firm.lift()
    firm.contract(start=date(2026, 9, 15), end=date(2027, 9, 14), lifts=[(lift, None, None, None)])
    plan(firm, lift, date(2026, 9, 30))
    run(date(2026, 10, 15))
    (draft,) = firm.drafts()

    response = api_for(firm.accountant).get(reverse("invoice-draft-detail", args=[draft.pk]))

    assert response.data["maintenance_pending"] == 1
