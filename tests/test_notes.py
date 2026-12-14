"""F6: cheques and promissory notes, and what each step posts.

docs/superpowers/specs/2026-12-14-f6-cheques-and-notes-design.md.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.ledger import services as ledger
from apps.ledger.balances import account_balance, cash_balance
from apps.ledger.models import Account, CashAccount, CashAccountRole, CashKind
from apps.notes.models import Note
from apps.notes.tasks import note_due_notice_in_scope
from apps.notifications.models import Notification
from core.context import company_context
from core.scheduling import local_today
from tests.test_faults import Shop, api_for

TODAY = local_today()


class Books:
    def __init__(self, letter: str = "") -> None:
        self.shop = Shop(letter)
        company = self.shop.company
        with company_context(company.id):
            self.customer = Account.objects.get(customer=self.shop.customer)
            supplier = ledger.create_supplier(
                company_id=company.id, by=self.shop.owner, name="Kabin AS"
            )
            self.supplier = Account.objects.get(supplier=supplier)
            self.bank = CashAccount.objects.create(
                company=company, kind=CashKind.BANK, name="Banka"
            )

    def post(self, user, url, body):
        return api_for(user).post(url, body, format="json", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()))

    def receive(self, amount="1000.00", due=None):
        response = self.post(
            self.shop.owner,
            reverse("note-list"),
            {
                "side": "received",
                "kind": "cheque",
                "number": "CK-1",
                "bank": "Ziraat",
                "account": str(self.customer.id),
                "amount": amount,
                "due_date": str(due or TODAY + timedelta(days=30)),
            },
        )
        assert response.status_code == 201, response.data
        return response.data

    def move(self, note_id, to, user=None, **extra):
        return self.post(
            user or self.shop.owner, reverse("note-move", args=[note_id]), {"to": to, **extra}
        )

    def balances(self):
        with company_context(self.shop.company.id):
            held = CashAccount.objects.filter(role=CashAccountRole.NOTES_IN).first()
            given = CashAccount.objects.filter(role=CashAccountRole.NOTES_OUT).first()
            return {
                "customer": account_balance(self.customer),
                "supplier": account_balance(self.supplier),
                "bank": cash_balance(self.bank),
                "held": cash_balance(held) if held else Decimal("0"),
                "given": cash_balance(given) if given else Decimal("0"),
            }


@pytest.fixture
def books(db) -> Books:
    return Books()


def test_a_received_cheque_credits_the_customer_into_the_portfolio(books):
    data = books.receive()
    assert data["status"] == "in_hand" and data["drawer"]
    assert data["party_name"] == books.customer.name
    after = books.balances()
    assert after["customer"] == Decimal("-1000.00")
    assert after["held"] == Decimal("1000.00")


def test_collecting_moves_the_money_to_the_bank(books):
    note = books.receive()
    assert books.move(note["id"], "at_bank").status_code == 200
    response = books.move(note["id"], "collected", cash_account=str(books.bank.id))
    assert response.status_code == 200, response.data
    assert response.data["settled_through_name"] == "Banka"
    after = books.balances()
    assert after["held"] == 0 and after["bank"] == Decimal("1000.00")
    assert [event["status"] for event in response.data["events"]] == [
        "in_hand",
        "at_bank",
        "collected",
    ]


def test_collecting_needs_a_bank_or_till(books):
    note = books.receive()
    assert books.move(note["id"], "collected").status_code == 400
    with company_context(books.shop.company.id):
        held = CashAccount.objects.get(role=CashAccountRole.NOTES_IN)
    assert books.move(note["id"], "collected", cash_account=str(held.id)).status_code == 400


def test_an_endorsed_cheque_pays_the_supplier_and_a_bounce_undoes_both(books):
    note = books.receive()
    response = books.move(note["id"], "endorsed", endorsed_to=str(books.supplier.id))
    assert response.status_code == 200, response.data
    mid = books.balances()
    assert mid["supplier"] == Decimal("1000.00") and mid["held"] == 0
    assert books.move(note["id"], "bounced").status_code == 200
    after = books.balances()
    assert after["customer"] == 0 and after["supplier"] == 0 and after["held"] == 0


def test_a_returned_cheque_puts_the_debt_back(books):
    note = books.receive()
    assert books.move(note["id"], "returned").status_code == 200
    assert books.balances()["customer"] == 0


def test_a_closed_note_moves_no_further(books):
    note = books.receive()
    books.move(note["id"], "collected", cash_account=str(books.bank.id))
    response = books.move(note["id"], "bounced")
    assert response.status_code == 409
    assert response.data["error"]["code"] == "NOTE_MOVE_NOT_ALLOWED"


def test_a_given_note_is_owed_until_paid(books):
    response = books.post(
        books.shop.owner,
        reverse("note-list"),
        {
            "side": "given",
            "kind": "promissory",
            "number": "S-7",
            "account": str(books.supplier.id),
            "amount": "250.00",
            "due_date": str(TODAY + timedelta(days=10)),
        },
    )
    assert response.status_code == 201, response.data
    assert response.data["status"] == "given"
    mid = books.balances()
    assert mid["supplier"] == Decimal("250.00") and mid["given"] == Decimal("-250.00")
    paid = books.move(response.data["id"], "paid", cash_account=str(books.bank.id))
    assert paid.status_code == 200, paid.data
    after = books.balances()
    assert after["given"] == 0 and after["bank"] == Decimal("-250.00")


def test_a_note_sits_on_the_right_kind_of_account(books):
    response = books.post(
        books.shop.owner,
        reverse("note-list"),
        {
            "side": "given",
            "kind": "cheque",
            "number": "X",
            "account": str(books.customer.id),
            "amount": "10.00",
            "due_date": str(TODAY),
        },
    )
    assert response.status_code == 400


def test_the_portfolio_cannot_be_made_by_hand(books):
    response = api_for(books.shop.owner).post(
        reverse("ledger-cash-account-list"),
        {"kind": "notes", "name": "Mine"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert response.status_code == 400


def test_the_calendar_filters_by_due_date_and_open(books):
    soon = books.receive(due=TODAY + timedelta(days=2))
    later = books.receive(due=TODAY + timedelta(days=60))
    books.move(later["id"], "returned")
    client = api_for(books.shop.owner)
    rows = client.get(reverse("note-list"), {"open": "true"}).data["results"]
    assert [row["id"] for row in rows] == [soon["id"]]
    rows = client.get(
        reverse("note-list"), {"due_from": str(TODAY), "due_to": str(TODAY + timedelta(days=7))}
    ).data["results"]
    assert [row["id"] for row in rows] == [soon["id"]]


def test_the_reminder_comes_once_before_the_due_date(books):
    books.receive(due=TODAY + timedelta(days=2))
    books.receive(due=TODAY + timedelta(days=20))
    with company_context(books.shop.company.id):
        first = note_due_notice_in_scope(today=TODAY)
        again = note_due_notice_in_scope(today=TODAY)
    assert first >= 1 and again == 0
    assert Notification.unscoped.filter(kind="note_due").count() == first


def test_operations_and_technicians_stay_out(books):
    assert api_for(books.shop.ops).get(reverse("note-list")).status_code == 403
    assert api_for(books.shop.tech).get(reverse("note-list")).status_code == 403
    assert api_for(books.shop.accountant).get(reverse("note-list")).status_code == 200


def test_the_list_is_the_firms_own(books):
    books.receive()
    other = Books("N")
    with company_context(other.shop.company.id):
        assert Note.objects.count() == 0
    assert api_for(other.shop.owner).get(reverse("note-list")).data["results"] == []
