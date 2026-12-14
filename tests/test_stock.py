"""F4: parts, stores, purchases owed to suppliers, parts used on jobs.

docs/superpowers/specs/2026-12-14-f4-stock-and-parts-design.md.
"""

from __future__ import annotations

import importlib
import uuid
from decimal import Decimal
from typing import Any

import pytest
from django.apps import apps as global_apps
from django.urls import reverse

from apps.faults.models import Fault, FaultStatus
from apps.ledger import services as ledger
from apps.ledger.balances import with_balance
from apps.ledger.models import Account
from apps.notifications.models import Notification, NotificationKind
from apps.stock import services as stock
from apps.stock.models import Part, StockLevel, Store
from apps.users.models import CompanyRole, RoleGrant
from core.context import company_context, system_context
from core.error_codes import ErrorCode
from tests.test_faults import Shop, api_for


def key() -> dict[str, Any]:
    return {"HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}


@pytest.fixture
def shop(db) -> Shop:
    return Shop("S")


def supplier_account(shop: Shop) -> Account:
    with company_context(shop.company.id):
        supplier = ledger.create_supplier(
            company_id=shop.company.id, by=shop.owner, name="Parca AS"
        )
        return Account.objects.get(supplier=supplier)


def make_part(shop: Shop, **extra: Any) -> dict[str, Any]:
    body = {"code": "KP-01", "name": "Kapı paleti", "sale_price": "150.00", **extra}
    response = api_for(shop.owner).post(reverse("stock-part-list"), body, format="json")
    assert response.status_code == 201, response.data
    return dict(response.data)


def level(shop: Shop, part_id: Any, store: Store) -> Decimal:
    with company_context(shop.company.id):
        row = StockLevel.objects.filter(part_id=part_id, store=store).first()
        return row.quantity if row else Decimal("0")


def buy(shop: Shop, part_id: Any, quantity: str = "10", cost: str = "100.00") -> dict[str, Any]:
    account = supplier_account(shop)
    response = api_for(shop.accountant).post(
        reverse("stock-purchase-list"),
        {
            "account": str(account.pk),
            "date": "2026-12-14",
            "document_no": "A-1",
            "lines": [{"part": str(part_id), "quantity": quantity, "unit_cost": cost}],
        },
        format="json",
        **key(),
    )
    assert response.status_code == 201, response.data
    return dict(response.data)


def main(shop: Shop) -> Store:
    with company_context(shop.company.id):
        return stock.main_store(shop.company.id)


class TestCatalogueAndPurchases:
    def test_a_purchase_fills_the_store_and_is_owed_to_the_supplier(self, shop):
        part = make_part(shop)
        purchase = buy(shop, part["id"])
        assert purchase["total"] == "1200.00"  # 10 x 100 plus 20% VAT
        assert level(shop, part["id"], main(shop)) == Decimal("10")
        with company_context(shop.company.id):
            account: Any = with_balance(Account.objects.filter(pk=purchase["account"])).get()
            assert account.balance == Decimal("-1200.00")
            assert Part.objects.get(pk=part["id"]).cost_price == Decimal("100.00")

        cancel = api_for(shop.owner).post(reverse("stock-purchase-cancel", args=[purchase["id"]]))
        assert cancel.status_code == 200, cancel.data
        assert level(shop, part["id"], main(shop)) == Decimal("0")
        with company_context(shop.company.id):
            after: Any = with_balance(Account.objects.filter(pk=purchase["account"])).get()
            assert after.balance == Decimal("0")
        again = api_for(shop.owner).post(reverse("stock-purchase-cancel", args=[purchase["id"]]))
        assert again.status_code == 409
        assert again.data["error"]["code"] == ErrorCode.ALREADY_REVERSED.value

    def test_a_code_is_one_part(self, shop):
        make_part(shop)
        again = api_for(shop.owner).post(
            reverse("stock-part-list"), {"code": "KP-01", "name": "Other"}, format="json"
        )
        assert again.status_code == 400

    def test_a_technician_reads_stock_but_does_not_buy(self, shop):
        make_part(shop)
        tech = api_for(shop.tech)
        assert tech.get(reverse("stock-part-list")).status_code == 200
        assert tech.get(reverse("stock-level-list")).status_code == 200
        refused = tech.post(reverse("stock-part-list"), {"code": "X", "name": "Y"}, format="json")
        assert refused.status_code == 403


class TestVansAndTransfers:
    def test_loading_a_van_and_running_short(self, shop):
        part = make_part(shop)
        buy(shop, part["id"], quantity="5")
        owner = api_for(shop.owner)
        van = owner.post(
            reverse("stock-store-list"), {"technician": str(shop.tech.id)}, format="json"
        )
        assert van.status_code == 201, van.data
        assert van.data["kind"] == "van"
        twice = owner.post(
            reverse("stock-store-list"), {"technician": str(shop.tech.id)}, format="json"
        )
        assert twice.status_code == 400

        moved = owner.post(
            reverse("stock-transfer"),
            {
                "part": part["id"],
                "store": str(main(shop).pk),
                "target": van.data["id"],
                "quantity": "3",
            },
            format="json",
            **key(),
        )
        assert moved.status_code == 201, moved.data
        assert level(shop, part["id"], main(shop)) == Decimal("2")
        short = owner.post(
            reverse("stock-transfer"),
            {
                "part": part["id"],
                "store": str(main(shop).pk),
                "target": van.data["id"],
                "quantity": "3",
            },
            format="json",
            **key(),
        )
        assert short.status_code == 409
        assert short.data["error"]["code"] == ErrorCode.STOCK_INSUFFICIENT.value

    def test_a_count_sets_what_the_store_holds(self, shop):
        part = make_part(shop)
        buy(shop, part["id"], quantity="5")
        owner = api_for(shop.owner)
        body = {"part": part["id"], "store": str(main(shop).pk), "counted": "4"}
        counted = owner.post(reverse("stock-count"), body, format="json", **key())
        assert counted.status_code == 201, counted.data
        assert counted.data["quantity"] == "-1.00"
        same = owner.post(reverse("stock-count"), body, format="json", **key())
        assert same.status_code == 204
        report = owner.get(reverse("stock-report")).data
        assert report["total_value"] == "400.00"
        assert report["rows"][0]["quantity"] == "4.00"


class TestUsedOnAJob:
    def test_a_technician_uses_a_part_from_their_van_and_the_fault_is_priced(self, shop):
        part = make_part(shop)
        buy(shop, part["id"], quantity="2")
        with company_context(shop.company.id):
            van = stock.open_van(technician=shop.tech, by=shop.owner)
        fault = shop.report()
        tech = api_for(shop.tech)
        used = tech.post(
            reverse("part-usage-list"),
            {"part": part["id"], "fault": fault["id"], "quantity": "2"},
            format="json",
        )
        assert used.status_code == 201, used.data
        assert used.data["store"] == van.pk
        assert used.data["unit_price"] == "150.00"
        # The van held none: it was used all the same, and the van is short.
        assert level(shop, part["id"], van) == Decimal("-2")
        assert shop.fault(fault["id"]).parts_amount == Decimal("300.00")

        listed = tech.get(reverse("part-usage-list"), {"fault": fault["id"]}).data
        assert listed["pagination"]["total"] == 1
        gone = tech.delete(reverse("part-usage-detail", args=[used.data["id"]]))
        assert gone.status_code == 204
        assert level(shop, part["id"], van) == Decimal("0")
        assert shop.fault(fault["id"]).parts_amount is None

    def test_a_technician_cannot_use_parts_on_anothers_customer(self, shop):
        part = make_part(shop)
        fault = shop.report()
        refused = api_for(shop.outsider).post(
            reverse("part-usage-list"),
            {"part": part["id"], "fault": fault["id"], "quantity": "1"},
            format="json",
        )
        assert refused.status_code == 404

    def test_a_closed_fault_takes_no_more_parts(self, shop):
        part = make_part(shop)
        fault = shop.report()
        with system_context():
            Fault.unscoped.filter(pk=fault["id"]).update(status=FaultStatus.CLOSED)
        refused = api_for(shop.owner).post(
            reverse("part-usage-list"),
            {"part": part["id"], "fault": fault["id"], "quantity": "1"},
            format="json",
        )
        assert refused.status_code == 409
        assert refused.data["error"]["code"] == ErrorCode.PART_USE_CLOSED.value


class TestCriticalLevel:
    def test_the_office_is_told_once_per_fall(self, shop, django_capture_on_commit_callbacks):
        part = make_part(shop, critical_level="3")
        with django_capture_on_commit_callbacks(execute=True):
            buy(shop, part["id"], quantity="5")
        owner = api_for(shop.owner)
        store = str(main(shop).pk)

        def adjust(quantity: str) -> None:
            with django_capture_on_commit_callbacks(execute=True):
                response = owner.post(
                    reverse("stock-adjustment"),
                    {"part": part["id"], "store": store, "quantity": quantity, "note": "broken"},
                    format="json",
                    **key(),
                )
            assert response.status_code == 201, response.data

        def told() -> int:
            return Notification.unscoped.filter(
                recipient=shop.admin, kind=NotificationKind.STOCK_CRITICAL
            ).count()

        adjust("-2")
        assert told() == 1
        adjust("-1")
        assert told() == 1
        adjust("5")
        adjust("-5")
        assert told() == 2
        assert not Notification.unscoped.filter(
            recipient=shop.tech, kind=NotificationKind.STOCK_CRITICAL
        ).exists()


def test_existing_firms_roles_get_the_stock_grants(shop):
    with system_context():
        RoleGrant.objects.filter(resource__in=["stock", "part_usage", "notify_stock"]).delete()
        migration = importlib.import_module("apps.stock.migrations.0002_grant_stock")
        migration.grant(global_apps, None)
        tech = CompanyRole._base_manager.get(company=shop.company, system_key="technician")
        usage = RoleGrant.objects.get(role=tech, resource="part_usage")
        assert (usage.can_read, usage.can_write, usage.can_delete) == (True, True, True)
        assert not RoleGrant.objects.get(role=tech, resource="stock").can_write
    shop.tech._perm_cache = None
    assert api_for(shop.tech).get(reverse("stock-level-list")).status_code == 200
