"""An emergency nobody has been sent to is escalated to the office (GH-186).

A second, always-e-mailed notice to the office when an emergency fault is
still unassigned fifteen minutes after it was reported, once per fault.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from apps.faults import services
from apps.faults.models import Fault, FaultPriority, FaultStatus
from apps.notifications.models import EMAIL_ALWAYS, Notification, NotificationKind
from core.context import company_context, system_context
from core.scheduling import get_interval_schedules
from tests.test_faults import Shop

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


@pytest.fixture
def shop(db: None) -> Shop:
    return Shop()


def emergency(shop: Shop, *, minutes_ago: int, **changes: Any) -> Fault:
    fault_id = shop.report(someone_trapped=True)["id"]
    Fault.unscoped.filter(pk=fault_id).update(
        reported_at=NOW - timedelta(minutes=minutes_ago), **changes
    )
    return shop.fault(fault_id)


def escalate() -> int:
    with system_context():
        return services.escalate_unassigned_emergencies(now=NOW)


def told(fault: Fault) -> set[str]:
    return {
        n.recipient.email
        for n in Notification.unscoped.filter(
            kind=NotificationKind.FAULT_ESCALATED, subject_id=fault.pk
        ).select_related("recipient")
    }


def test_an_emergency_waiting_fifteen_minutes_is_escalated_to_the_office(shop: Shop) -> None:
    fault = emergency(shop, minutes_ago=16)

    assert escalate() == 1

    assert shop.owner.email in told(fault)
    assert shop.tech.email not in told(fault)
    assert shop.fault(fault.pk).escalated_at == NOW


def test_only_once(shop: Shop) -> None:
    fault = emergency(shop, minutes_ago=16)
    escalate()

    assert escalate() == 0
    assert Notification.unscoped.filter(kind=NotificationKind.FAULT_ESCALATED).count() == len(
        told(fault)
    )


def test_not_before_fifteen_minutes(shop: Shop) -> None:
    emergency(shop, minutes_ago=10)

    assert escalate() == 0


def test_an_assigned_emergency_is_not_escalated(shop: Shop) -> None:
    fault = emergency(shop, minutes_ago=30)
    shop.act(fault.pk, "assign", technician=str(shop.tech.id))

    assert escalate() == 0


def test_an_ordinary_fault_is_not_escalated(shop: Shop) -> None:
    fault_id = shop.report()["id"]
    Fault.unscoped.filter(pk=fault_id).update(reported_at=NOW - timedelta(hours=2))

    assert escalate() == 0


def test_a_cancelled_emergency_is_not_escalated(shop: Shop) -> None:
    emergency(shop, minutes_ago=30, status=FaultStatus.CANCELLED)

    assert escalate() == 0


def test_the_message_says_how_long(shop: Shop) -> None:
    fault = emergency(shop, minutes_ago=22)
    escalate()

    with company_context(shop.company.id):
        note = Notification.objects.filter(kind=NotificationKind.FAULT_ESCALATED).first()
    assert note is not None
    assert note.data["minutes"] == 22
    assert note.data["priority"] == FaultPriority.EMERGENCY
    assert fault.reference == note.data["reference"]


def test_it_is_always_emailed() -> None:
    assert NotificationKind.FAULT_ESCALATED in EMAIL_ALWAYS


def test_it_runs_every_five_minutes() -> None:
    (schedule,) = [s for s in get_interval_schedules() if s.name == "escalate_emergencies"]
    local = datetime(2026, 12, 14, 12, 7, 30)
    assert schedule.period(local) == "2026-12-14T12:05"
    assert schedule.is_due(local)


def test_old_interval_claims_are_pruned_and_daily_ones_kept(db: None) -> None:
    from django.utils import timezone

    from core.models import ScheduledRun
    from core.tasks import prune_interval_claims

    old = timezone.now() - timedelta(days=8)
    for job, period in [
        ("escalate_emergencies", "2026-12-01T10:05"),
        ("draft_invoices", "2026-12-01"),
        ("escalate_emergencies", "2026-12-13T10:05"),
    ]:
        ScheduledRun.objects.create(job=job, period=period)
    ScheduledRun.objects.exclude(period="2026-12-13T10:05").update(created_at=old)

    assert prune_interval_claims() == 1
    assert sorted(ScheduledRun.objects.values_list("period", flat=True)) == [
        "2026-12-01",
        "2026-12-13T10:05",
    ]
