"""F6: cheques and promissory notes (cek ve senet), received and given.

docs/superpowers/specs/2026-12-14-f6-cheques-and-notes-design.md. A note posts
to the ledger (F0) through apps.ledger.posting at every status change that
moves money, with the note as the document; it is never edited after that, only
moved on. Bouncing or returning one reverses everything it posted.
"""

from __future__ import annotations

from django.db import models

from apps.ledger.models import Account, CashAccount
from core.models import CompanyOwnedModel


class NoteSide(models.TextChoices):
    #: From a customer (alinan): the firm holds it.
    RECEIVED = "received", "Received"
    #: The firm's own, to a supplier (verilen).
    GIVEN = "given", "Given"


class NoteKind(models.TextChoices):
    CHEQUE = "cheque", "Cheque"
    PROMISSORY = "promissory", "Promissory note"


class NoteStatus(models.TextChoices):
    #: Received and held (portfoyde).
    IN_HAND = "in_hand", "In hand"
    #: Handed to the bank to collect (tahsile verildi).
    AT_BANK = "at_bank", "Sent for collection"
    #: Passed on to a supplier as payment (ciro edildi).
    ENDORSED = "endorsed", "Endorsed"
    #: Paid into a cash account (tahsil edildi).
    COLLECTED = "collected", "Collected"
    #: The firm's own, given and not yet paid (verildi).
    GIVEN = "given", "Given"
    #: The firm's own, paid at its due date (odendi).
    PAID = "paid", "Paid"
    #: Not honoured (karsiliksiz).
    BOUNCED = "bounced", "Bounced"
    #: Handed back (iade).
    RETURNED = "returned", "Returned"


#: Where a note may go from each status. The closing ones go nowhere.
MOVES: dict[str, tuple[str, ...]] = {
    NoteStatus.IN_HAND: (
        NoteStatus.AT_BANK,
        NoteStatus.ENDORSED,
        NoteStatus.COLLECTED,
        NoteStatus.BOUNCED,
        NoteStatus.RETURNED,
    ),
    NoteStatus.AT_BANK: (NoteStatus.IN_HAND, NoteStatus.COLLECTED, NoteStatus.BOUNCED),
    # The supplier brings an endorsed note back unpaid.
    NoteStatus.ENDORSED: (NoteStatus.BOUNCED,),
    NoteStatus.GIVEN: (NoteStatus.PAID, NoteStatus.BOUNCED, NoteStatus.RETURNED),
}
#: Still waiting on a due date: what the calendar and the reminder are about.
OPEN_STATUSES = (NoteStatus.IN_HAND, NoteStatus.AT_BANK, NoteStatus.GIVEN)


class Note(CompanyOwnedModel):
    side = models.CharField(max_length=10, choices=NoteSide.choices)
    kind = models.CharField(max_length=12, choices=NoteKind.choices)
    #: The cheque or note's own serial number.
    number = models.CharField(max_length=40)
    #: The drawee bank, for a cheque.
    bank = models.CharField(max_length=100, blank=True)
    branch = models.CharField(max_length=100, blank=True)
    #: Who signed it (kesideci). The customer, unless it was endorsed to them.
    drawer = models.CharField(max_length=200, blank=True)
    #: The customer it came from, or the supplier it went to.
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="notes")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    #: When it was received or given.
    date = models.DateField()
    due_date = models.DateField()
    status = models.CharField(max_length=12, choices=NoteStatus.choices)
    #: Set when endorsed: the supplier it went to.
    endorsed_to = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="endorsed_notes", null=True, blank=True
    )
    #: Set when collected or paid: the cash account the money moved through.
    settled_through = models.ForeignKey(
        CashAccount, on_delete=models.PROTECT, related_name="settled_notes", null=True, blank=True
    )
    note = models.TextField(blank=True)

    class Meta:
        db_table = "notes_note"
        ordering = ["due_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="notes_note_amount_positive"
            ),
            models.CheckConstraint(
                condition=models.Q(side__in=NoteSide.values), name="notes_note_side_valid"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=NoteStatus.values), name="notes_note_status_valid"
            ),
        ]
        indexes = [models.Index(fields=["company", "status", "due_date"])]

    def __str__(self) -> str:
        return f"{self.kind} {self.number} {self.amount} {self.currency}"


class NoteEvent(CompanyOwnedModel):
    """One step in a note's life, for its history."""

    note_ref = models.ForeignKey(Note, on_delete=models.CASCADE, related_name="events")
    status = models.CharField(max_length=12, choices=NoteStatus.choices)
    date = models.DateField()
    comment = models.CharField(max_length=300, blank=True)

    class Meta:
        db_table = "notes_note_event"
        ordering = ["created_at", "id"]
