"""F1: collecting in the field, and handing the cash back to the office.

docs/superpowers/specs/2026-12-14-f1-field-collection-design.md.
"""

from __future__ import annotations

import importlib
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.billing.models import InvoiceDraft, InvoiceStatus
from apps.faults.models import Fault, FaultChannel
from apps.ledger.balances import account_balance, cash_balance
from apps.ledger.field import build_receipt_html
from apps.ledger.models import Account, CashAccount, CashAccountRole, Collection
from apps.maintenance.models import MaintenanceVisit, VisitStatus
from core.context import company_context, system_context
from core.scheduling import local_today
from tests.test_faults import Shop, api_for

TODAY = local_today()


@pytest.fixture
def shop(db: None) -> Shop:
    return Shop("F")


def keyed(user: Any, url: str, body: dict[str, Any], key: str | None = None) -> Any:
    return api_for(user).post(url, body, format="json", HTTP_IDEMPOTENCY_KEY=key or uuid4().hex)


def collect(shop: Shop, by: Any = None, key: str | None = None, **body: Any) -> Any:
    body.setdefault("customer", str(shop.customer.pk))
    body.setdefault("amount", "250.00")
    body.setdefault("method", "cash")
    return keyed(by or shop.tech, reverse("ledger-field-collection-list"), body, key)


def invoice(shop: Shop, total: str, days_ago: int, number: str) -> InvoiceDraft:
    with company_context(shop.company.id):
        return InvoiceDraft.objects.create(
            company=shop.company,
            contract=shop.contract,
            customer=shop.customer,
            period_start=TODAY - timedelta(days=days_ago + 30),
            period_end=TODAY - timedelta(days=days_ago),
            status=InvoiceStatus.ISSUED,
            currency="TRY",
            vat_rate="20.00",
            total=Decimal(total),
            invoice_number=number,
            invoice_date=TODAY - timedelta(days=days_ago),
        )


def account(shop: Shop) -> Account:
    with company_context(shop.company.id):
        return Account.objects.get(customer=shop.customer)


def pocket(shop: Shop, user: Any) -> CashAccount:
    with company_context(shop.company.id):
        return CashAccount.objects.get(role=CashAccountRole.POCKET, holder=user)


def till(shop: Shop) -> CashAccount:
    with company_context(shop.company.id):
        return CashAccount.objects.get(role=CashAccountRole.DEFAULT)


class TestCollecting:
    def test_cash_moves_the_customer_and_the_technicians_pocket_together(self, shop):
        response = collect(shop, amount="250.00")
        assert response.status_code == 201, response.data
        assert response.data["customer"] == str(shop.customer.pk)
        assert response.data["number"].startswith("T-")
        with company_context(shop.company.id):
            assert account_balance(account(shop)) == Decimal("-250.00")
            assert cash_balance(pocket(shop, shop.tech)) == Decimal("250.00")
            assert cash_balance(till(shop)) == Decimal("0.00")

    def test_a_transfer_or_card_goes_to_the_till_not_the_pocket(self, shop):
        assert collect(shop, method="transfer", amount="80.00").status_code == 201
        with company_context(shop.company.id):
            assert cash_balance(till(shop)) == Decimal("80.00")
            assert not CashAccount.objects.filter(role=CashAccountRole.POCKET).exists()

    def test_a_retry_with_the_same_key_arrives_once(self, shop):
        key = uuid4().hex
        first = collect(shop, key=key)
        again = collect(shop, key=key)
        assert first.status_code == 201
        assert again.data["id"] == first.data["id"]
        with company_context(shop.company.id):
            assert Collection.objects.count() == 1

    def test_it_pays_the_oldest_open_invoices_first(self, shop):
        old = invoice(shop, "100.00", 40, "F-1")
        new = invoice(shop, "300.00", 10, "F-2")
        assert collect(shop, amount="150.00").status_code == 201
        with company_context(shop.company.id):
            collection = Collection.objects.get()
            paid = {a.invoice_id: a.amount for a in collection.applications.all()}
        assert paid == {old.pk: Decimal("100.00"), new.pk: Decimal("50.00")}

    def test_a_technician_collects_only_from_an_assigned_customer(self, shop):
        response = collect(shop, by=shop.outsider)
        assert response.status_code == 400
        assert "customer" in str(response.data)

    def test_the_firms_limit_refuses_more(self, shop):
        shop.company.field_collection_limit = Decimal("100.00")
        shop.company.save(update_fields=["field_collection_limit"])
        response = collect(shop, amount="100.01")
        assert response.status_code == 400
        assert collect(shop, amount="100.00").status_code == 201

    def test_the_visit_must_be_the_customers(self, shop):
        with company_context(shop.company.id):
            visit = MaintenanceVisit.objects.create(
                company=shop.company,
                elevator=shop.elevator,
                contract=shop.contract,
                technician=shop.tech,
                visit_date=TODAY,
                status=VisitStatus.COMPLETED,
            )
            fault = Fault.objects.create(
                company=shop.company,
                elevator=shop.elevator,
                reference="A-1",
                channel=FaultChannel.STAFF,
                description="Door stuck",
                reported_at=timezone.now(),
            )
        response = collect(shop, visit=str(visit.pk), fault=str(fault.pk))
        assert response.status_code == 201, response.data
        assert response.data["visit"] == visit.pk
        with company_context(shop.company.id):
            other = shop.company.customers.exclude(pk=shop.customer.pk).get()
            shop.tech.customer_assignments.create(company=shop.company, customer=other)
        refused = collect(shop, customer=str(other.pk), visit=str(visit.pk))
        assert refused.status_code == 400
        assert "visit" in str(refused.data)
        # F2: the slip lists what was collected on this visit, and only that.
        collect(shop)
        url = reverse("ledger-field-collection-list")
        on_visit = api_for(shop.tech).get(url, {"visit": str(visit.pk)}).data["results"]
        assert [row["id"] for row in on_visit] == [response.data["id"]]
        on_fault = api_for(shop.tech).get(url, {"fault": str(fault.pk)}).data["results"]
        assert [row["id"] for row in on_fault] == [response.data["id"]]

    def test_a_technician_cannot_cancel(self, shop):
        created = collect(shop)
        url = reverse("ledger-collection-cancel", args=[created.data["id"]])
        assert keyed(shop.tech, url, {}).status_code == 403
        assert keyed(shop.accountant, url, {}).status_code == 200


class TestReading:
    def test_a_technician_reads_their_own_collections_the_office_reads_all(self, shop):
        collect(shop, by=shop.tech)
        collect(shop, by=shop.tech2)
        url = reverse("ledger-field-collection-list")
        mine = api_for(shop.tech).get(url)
        assert [str(row["collected_by"]) for row in mine.data["results"]] == [str(shop.tech.pk)]
        everyone = api_for(shop.accountant).get(url)
        assert everyone.status_code == 200, everyone.data
        assert everyone.data["pagination"]["total"] == 2

    def test_the_pocket_says_what_is_held_and_collected_today(self, shop):
        collect(shop, amount="100.00")
        collect(shop, amount="50.00", method="card")
        response = api_for(shop.tech).get(reverse("ledger-field-collection-pocket"))
        assert response.data["balance"] == "100.00"
        assert response.data["today_total"] == "150.00"
        assert response.data["today_count"] == 2

    def test_the_receipt_names_the_payer_the_amount_and_the_collector(self, shop):
        created = collect(shop, amount="1250.50", note="Kapi tamiri")
        with company_context(shop.company.id):
            html = build_receipt_html(Collection.objects.get(pk=created.data["id"]))
        assert created.data["number"] in html
        assert "1.250,50" in html
        assert shop.customer.legal_name in html
        assert "Ali" in html
        assert "Nakit" in html

    def test_a_technician_may_see_the_customers_balance(self, shop):
        collect(shop, amount="40.00")
        response = api_for(shop.tech).get(reverse("customer-detail", args=[shop.customer.pk]))
        assert response.data["accounts"][0]["balance"] == "-40.00"


class TestHandover:
    def test_a_handover_empties_the_pocket_into_the_till(self, shop):
        collect(shop, amount="300.00")
        held = pocket(shop, shop.tech)
        response = keyed(shop.accountant, reverse("ledger-handover"), {"pocket": str(held.pk)})
        assert response.status_code == 201, response.data
        with company_context(shop.company.id):
            assert cash_balance(held) == Decimal("0.00")
            assert cash_balance(till(shop)) == Decimal("300.00")

    def test_part_of_it_and_never_more_than_is_held(self, shop):
        collect(shop, amount="300.00")
        held = str(pocket(shop, shop.tech).pk)
        url = reverse("ledger-handover")
        assert keyed(shop.accountant, url, {"pocket": held, "amount": "301.00"}).status_code == 400
        assert keyed(shop.accountant, url, {"pocket": held, "amount": "100.00"}).status_code == 201
        with company_context(shop.company.id):
            assert cash_balance(pocket(shop, shop.tech)) == Decimal("200.00")

    def test_an_empty_pocket_has_nothing_to_hand_over(self, shop):
        collect(shop, amount="10.00")
        held = str(pocket(shop, shop.tech).pk)
        url = reverse("ledger-handover")
        assert keyed(shop.accountant, url, {"pocket": held}).status_code == 201
        assert keyed(shop.accountant, url, {"pocket": held}).status_code == 400

    def test_the_technician_cannot_hand_over_to_themselves(self, shop):
        collect(shop, amount="10.00")
        held = str(pocket(shop, shop.tech).pk)
        assert keyed(shop.tech, reverse("ledger-handover"), {"pocket": held}).status_code == 403

    def test_a_pocket_shows_its_holder_on_the_cash_list(self, shop):
        collect(shop, amount="10.00")
        data = api_for(shop.accountant).get(reverse("ledger-cash-account-list")).data
        rows = data["results"] if isinstance(data, dict) else data
        held = next(row for row in rows if row["role"] == "pocket")
        assert held["holder"] == shop.tech.pk
        assert held["holder_name"].startswith("Ali")
        assert held["balance"] == "10.00"


class TestSettings:
    def test_the_owner_sets_and_lifts_the_limit_without_touching_the_closed_date(self, shop):
        url = reverse("ledger-settings")
        client = api_for(shop.owner)
        response = client.patch(url, {"field_collection_limit": "500.00"}, format="json")
        assert response.status_code == 200
        assert response.data == {"closed_through": None, "field_collection_limit": "500.00"}
        response = client.patch(url, {"field_collection_limit": None}, format="json")
        assert response.data["field_collection_limit"] is None


class TestExistingFirms:
    def test_the_migration_grants_f1_to_roles_made_before_it(self, shop):
        from django.apps import apps as global_apps

        from apps.users.models import RoleGrant
        from core.permissions import WRITE, may

        migration = importlib.import_module("apps.ledger.migrations.0010_grant_field_collection")
        RoleGrant.objects.filter(resource__in=migration.GRANTS).delete()
        shop.tech._perm_cache = None
        assert not may(shop.tech, "field_collection", WRITE)

        with system_context():  # a migration runs with no firm in context
            migration.grant(global_apps, None)
            migration.grant(global_apps, None)  # idempotent
        for user in (shop.tech, shop.accountant):
            user._perm_cache = None
        assert may(shop.tech, "field_collection", WRITE)
        assert may(shop.accountant, "ledger_handover", WRITE)
        assert not may(shop.accountant, "field_collection", WRITE)
