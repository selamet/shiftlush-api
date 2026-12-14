"""F6: a reminder before a cheque or note falls due, run daily (core/scheduling.py)."""

from __future__ import annotations

from datetime import date, timedelta

from django.tasks import task

from apps.notes.models import OPEN_STATUSES, Note
from apps.notifications.models import NotificationKind
from apps.notifications.services import notify
from core.context import system_context
from core.permission_catalogue import RECEIVE
from core.permissions import holders
from core.scheduling import local_today

#: How many days ahead the reminder comes.
NOTICE_DAYS = 3


@task
def note_due_notice() -> int:
    with system_context():
        return note_due_notice_in_scope(today=local_today())


def note_due_notice_in_scope(*, today: date) -> int:
    """Remind whoever is told about billing, once per note and due date."""
    raised = 0
    due = (
        Note.objects.filter(
            is_deleted=False,
            status__in=OPEN_STATUSES,
            due_date__gte=today,
            due_date__lte=today + timedelta(days=NOTICE_DAYS),
        )
        .select_related("account")
        .order_by("due_date", "id")
    )
    for note in due:
        raised += len(
            notify(
                kind=NotificationKind.NOTE_DUE,
                recipients=holders(note.company_id, "notify_billing", RECEIVE),
                subject_type="note",
                subject_id=note.id,
                data={
                    "side": note.side,
                    "note_kind": note.kind,
                    "number": note.number,
                    "party_name": note.account.name,
                    "amount": str(note.amount),
                    "currency": note.currency,
                    "due_date": note.due_date.isoformat(),
                },
                dedupe_key=f"note_due:{note.id}:{note.due_date.isoformat()}",
            )
        )
    return raised
