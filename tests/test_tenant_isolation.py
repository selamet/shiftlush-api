"""The tenant boundary.

This is the first acceptance criterion in the specification and the one whose
failure is worst: two companies must not be able to reach each other's records
under any circumstance. The layer is only worth having if it is proven, so it is
tested before anything is built on top of it.

Four boundaries live here, from the outside in:

  - **the manager**, which decides whose rows exist at all (TestReadIsolation
    and below);
  - **the HTTP surface**, which is the only place the manager's answer counts —
    parametrised over every detail route the routers publish, so a resource
    added tomorrow is covered on the day it is registered rather than on the day
    somebody remembers (TestEveryRoutedResource);
  - **the assignment boundary inside a company**, which is what a technician
    sees of their own firm (TestTechnicianAssignments);
  - **`system_context()`**, the one place the tenant filter is deliberately off,
    and therefore the place that needs the most proof (TestSystemContextCallers).

Then one test that covers code nobody has written yet: every company-owned model
must default to the tenant manager (TestEveryModelIsScoped). A new model with a
plain ``models.Manager`` passes every other test in this suite.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.apps import apps
from django.urls import NoReverseMatch, get_resolver, reverse
from django.urls.resolvers import URLResolver
from django.utils import timezone
from rest_framework.test import APIClient

from apps.attachments.models import Attachment, AttachmentCategory, ObjectType
from apps.audit.models import AuditAction, AuditLog
from apps.billing.models import InvoiceDraft, InvoiceLine, InvoiceLineKind
from apps.companies.models import Company
from apps.contracts.models import Contract, ContractElevator, PricingType, Scope
from apps.customers.models import Customer, CustomerAddress, CustomerContact, CustomerType
from apps.elevators.models import Elevator
from apps.elevators.services import assign_qr_token
from apps.faults.models import Fault, FaultChannel
from apps.inspections.models import Inspection, Label, NonConformity
from apps.ledger import services as ledger
from apps.ledger.models import (
    Account,
    CashAccount,
    CashAccountRole,
    CashKind,
    Direction,
    Movement,
    PaymentMethod,
    TransferKind,
)
from apps.maintenance.models import MaintenanceVisit, PlannedVisit, VisitStatus
from apps.notifications.models import Notification, NotificationKind
from apps.portal.authentication import PortalJWTAuthentication
from apps.properties.models import Building, BuildingType, Complex
from apps.quotes.models import RepairQuote
from apps.reports.models import CustomerReport
from apps.sharing import services as sharing
from apps.stock import services as stock
from apps.stock.models import Part
from apps.users import services
from apps.users.models import Invitation, Role, User, UserCustomer
from core.context import company_context, system_context
from core.error_codes import ErrorCode
from core.exceptions import BusinessRuleError
from core.managers import TenantManager
from core.models import TenantMismatchError
from core.permissions import TechnicianScopedQueryset
from core.scheduling import local_today
from tests.identifiers import tax_number

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "staple-battery-horse"
# The firm's calendar, not the machine's: the finance summary's "today" is
# local_today(), and between 21:00 and 24:00 UTC the two are different days.
TODAY = local_today()


@pytest.fixture
def two_companies(db) -> tuple[Company, Company]:
    with system_context():
        first = Company.objects.create(legal_name="First Ltd", display_name="First")
        second = Company.objects.create(legal_name="Second Ltd", display_name="Second")
    return first, second


def make_customer(company: Company, name: str) -> Customer:
    with company_context(company.id):
        return Customer.objects.create(
            company=company, type=CustomerType.CORPORATE, legal_name=name
        )


class TestReadIsolation:
    def test_company_sees_only_its_own_rows(self, two_companies):
        first, second = two_companies
        make_customer(first, "Customer of first")
        make_customer(second, "Customer of second")

        with company_context(first.id):
            names = list(Customer.objects.values_list("legal_name", flat=True))
        assert names == ["Customer of first"]

    def test_other_companys_row_is_not_reachable_by_id(self, two_companies):
        first, second = two_companies
        theirs = make_customer(second, "Customer of second")

        with company_context(first.id), pytest.raises(Customer.DoesNotExist):
            Customer.objects.get(pk=theirs.pk)

    def test_no_context_returns_nothing_rather_than_everything(self, two_companies):
        first, second = two_companies
        make_customer(first, "Customer of first")
        make_customer(second, "Customer of second")

        # A missing context is a bug either way, but it has to fail closed: an
        # unfiltered queryset here would be a cross-tenant read.
        assert Customer.objects.count() == 0

    def test_unscoped_is_the_only_way_across(self, two_companies):
        first, second = two_companies
        make_customer(first, "Customer of first")
        make_customer(second, "Customer of second")

        with company_context(first.id):
            assert Customer.unscoped.count() == 2


class TestWriteIsolation:
    def test_saving_under_the_wrong_company_raises(self, two_companies):
        first, second = two_companies
        theirs = make_customer(second, "Customer of second")

        # Filtering reads is only half of it: without the save guard a row could
        # still be attached to another company by setting the FK directly.
        with company_context(first.id), pytest.raises(TenantMismatchError):
            theirs.legal_name = "Renamed by the wrong company"
            theirs.save()

    def test_creating_under_the_wrong_company_raises(self, two_companies):
        first, second = two_companies
        with company_context(first.id), pytest.raises(TenantMismatchError):
            Customer.objects.create(
                company=second, type=CustomerType.CORPORATE, legal_name="Smuggled"
            )


class TestSoftDelete:
    def test_delete_marks_rather_than_removes(self, two_companies):
        first, _ = two_companies
        customer = make_customer(first, "To be deleted")

        with company_context(first.id):
            customer.delete()
            assert Customer.objects.count() == 0
            # The row is still there; only the default manager hides it.
            assert Customer.unscoped.filter(pk=customer.pk, is_deleted=True).exists()

    def test_queryset_delete_also_soft_deletes(self, two_companies):
        first, _ = two_companies
        make_customer(first, "Bulk deleted")

        # QuerySet.delete() bypasses the model's delete(), so without the
        # manager override a bulk delete would destroy rows for real.
        with company_context(first.id):
            Customer.objects.all().delete()
            assert Customer.unscoped.filter(is_deleted=True).count() == 1

    def test_relation_traversal_is_filtered_too(self, two_companies):
        first, _ = two_companies
        customer = make_customer(first, "Parent")

        with company_context(first.id):
            customer.contacts.create(company=first, full_name="Contact")
            assert customer.contacts.count() == 1
            customer.contacts.all().delete()
            # base_manager_name is what makes this hold: without it, following a
            # relation would step around both filters.
            assert customer.contacts.count() == 0


class TestSystemContext:
    def test_registration_can_run_without_a_company(self, db):
        # Company registration and invitation acceptance create the very rows
        # the tenant filter keys on, so they must be able to run with no company
        # in context. Without this escape hatch the save guard would reject the
        # first write a new customer ever makes.
        with system_context():
            company = Company.objects.create(legal_name="Brand New Ltd", display_name="Brand New")
            Customer.objects.create(
                company=company, type=CustomerType.CORPORATE, legal_name="First customer"
            )

        with company_context(company.id):
            assert Customer.objects.count() == 1


# ---------------------------------------------------------------------------
# The same boundary over HTTP, across every resource the routers publish
# ---------------------------------------------------------------------------


def api_for(user: User) -> APIClient:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {services.issue_tokens(user).access}")
    return client


def error_code(response: Any) -> str:
    """The code the client actually switches on.

    Asserted everywhere below instead of the status alone. A 404 from a mistyped
    URL and a 404 from the tenant filter are the same status and different
    events: without this, renaming a route would leave every isolation test in
    this file passing while proving nothing.
    """
    return str(response.data["error"]["code"])


def _named_views() -> dict[str, Any]:
    """Every named URL in the project, with the view that answers it."""

    def walk(resolver: Any) -> Any:
        for pattern in resolver.url_patterns:
            if isinstance(pattern, URLResolver):
                yield from walk(pattern)
            elif pattern.name:
                yield pattern.name, pattern.callback

    return dict(walk(get_resolver()))


def _detail_routes() -> dict[str, frozenset[str]]:
    """Router basename -> the verbs its detail route answers.

    Read from the URL conf rather than written out by hand. That is the whole
    point: the next resource somebody registers is covered by the tests below on
    the day it is registered, and a resource that quietly loses its tenant
    filter has nowhere to hide.

    The routed actions are intersected with ``http_method_names`` because the
    router maps PUT onto every viewset with an update method, while
    TenantViewSet refuses PUT — asking for it would prove a 405, not a boundary.
    """
    routes: dict[str, frozenset[str]] = {}
    for name, callback in _named_views().items():
        if not name.endswith("-detail") or not hasattr(callback, "actions"):
            continue
        # The customer portal's routes take portal tokens only, so a staff
        # owner reaching for them proves a 401, not a boundary. They have a
        # sweep of their own, firm and customer both, in tests/test_portal.py.
        if PortalJWTAuthentication in callback.cls.authentication_classes:
            continue
        allowed = set(callback.cls.http_method_names)
        routes[name.removesuffix("-detail")] = frozenset(set(callback.actions) & allowed)
    return routes


DETAIL_ROUTES = _detail_routes()

# The query a list cannot be read without. The plan is always read a month at a
# time, so `?period=` is required; without it the sweep below would prove a 400
# rather than the boundary.
LIST_PARAMS: dict[str, dict[str, str]] = {
    "planned-visit": {"period": f"{TODAY:%Y-%m}"},
}


@dataclass(frozen=True)
class Firm:
    """A company with one row of every resource that has a detail route."""

    company: Company
    owner: User
    records: dict[str, Any]


def _build_firm(letter: str, seed: int) -> Firm:
    company, owner = services.register_company(
        legal_name=f"Firm {letter} Ltd",
        display_name=f"Firm {letter}",
        first_name=letter,
        last_name="Owner",
        email=f"owner-{letter.lower()}@example.com",
        password=PASSWORD,
    )
    with company_context(company.id):
        customer = Customer.objects.create(
            company=company,
            type=CustomerType.CORPORATE,
            legal_name=f"Customer of {letter}",
            tax_number=tax_number(seed),
        )
        contact = CustomerContact.objects.create(
            company=company, customer=customer, full_name=f"Contact of {letter}"
        )
        address = CustomerAddress.objects.create(
            company=company, customer=customer, label=f"Address of {letter}", street="Main St."
        )
        estate = Complex.objects.create(
            company=company, customer=customer, name=f"Complex of {letter}"
        )
        building = Building.objects.create(
            company=company,
            customer=customer,
            name=f"Building of {letter}",
            type=BuildingType.RESIDENTIAL,
            address_note="Behind the market",
        )
        elevator = Elevator(
            company=company,
            building=building,
            registration_number=f"34-2020-00000{seed}",
            name=f"Elevator of {letter}",
        )
        assign_qr_token(elevator)
        elevator.save()
        contract = Contract.objects.create(
            company=company,
            customer=customer,
            contract_number=f"{TODAY.year}-000{seed}",
            scope=Scope.MAINTENANCE_AND_REPAIR,
            start_date=TODAY,
            end_date=TODAY + timedelta(days=365),
            pricing_type=PricingType.PER_ELEVATOR,
        )
        ContractElevator.objects.create(
            company=company, contract=contract, elevator=elevator, added_at=TODAY
        )
        attachment = Attachment.objects.create(
            company=company,
            object_type=ObjectType.ELEVATOR,
            object_id=elevator.id,
            category=AttachmentCategory.PHOTO,
            original_filename=f"{letter}.jpg",
            mime_type="image/jpeg",
            size_bytes=1024,
            storage_key=f"{company.id}/{letter}.jpg",
        )
        invitation = Invitation.objects.create(
            company=company,
            email=f"invited-{letter.lower()}@example.com",
            first_name="Nur",
            last_name=letter,
            # The compat `role` property; the type checker only knows fields.
            role=Role.OPERATIONS,  # type: ignore[misc]
            token_hash=f"hash-of-{letter}",
            expires_at=timezone.now() + timedelta(hours=72),
            invited_by=owner,
        )
        colleague = User.objects.create_user(
            email=f"tech-{letter.lower()}@example.com",
            password=PASSWORD,
            company=company,
            first_name="Field",
            last_name=letter,
            role=Role.TECHNICIAN,
            is_email_verified=True,
        )
        visit = MaintenanceVisit.objects.create(
            company=company,
            elevator=elevator,
            contract=contract,
            technician=colleague,
            visit_date=TODAY,
            status=VisitStatus.COMPLETED,
        )
        fault = Fault.objects.create(
            company=company,
            elevator=elevator,
            reference=f"FLT{seed:03d}",
            channel=FaultChannel.STAFF,
            reported_by=owner,
            description=f"Fault of {letter}",
        )
        inspection = Inspection.objects.create(
            company=company,
            elevator=elevator,
            inspected_on=TODAY,
            label=Label.YELLOW,
            next_inspection_due=TODAY + timedelta(days=365),
            correction_deadline=TODAY + timedelta(days=120),
        )
        nonconformity = NonConformity.objects.create(
            company=company, inspection=inspection, description="Kapi kilidi", severity=Label.YELLOW
        )
        quote = RepairQuote.objects.create(
            company=company,
            customer=customer,
            elevator=elevator,
            nonconformity=nonconformity,
            number=f"T{TODAY.year}-000{seed}",
            description="Kapi kilidi",
            labour_amount=Decimal("100.00"),
        )
        draft = InvoiceDraft.objects.create(
            company=company,
            contract=contract,
            customer=customer,
            period_start=TODAY,
            period_end=TODAY + timedelta(days=30),
            currency="TRY",
            vat_rate="20.00",
        )
        line = InvoiceLine.objects.create(
            company=company,
            draft=draft,
            kind=InvoiceLineKind.MANUAL,
            description="Manual",
            quantity="1.0000",
            unit_price="100.00",
            amount="100.00",
        )
        planned = PlannedVisit.objects.create(
            company=company,
            elevator=elevator,
            period=f"{TODAY:%Y-%m}",
            due_date=TODAY,
            technician=colleague,
        )
        report = CustomerReport.objects.create(
            company=company, customer=customer, period=f"{TODAY:%Y-%m}"
        )
        document_link = sharing.share(visit, by=owner)
        # The ledger: one of each document, through the services that post them.
        account = Account.objects.get(customer=customer)
        till = CashAccount.objects.get(role=CashAccountRole.DEFAULT)
        bank = CashAccount.objects.create(company=company, kind=CashKind.BANK, name="Bank")
        supplier = ledger.create_supplier(
            company_id=company.id, by=owner, name=f"Supplier of {letter}"
        )
        supplier_account = Account.objects.get(supplier=supplier)
        opening = ledger.record_opening(
            cash_account=bank,
            direction=Direction.DEBIT,
            amount=Decimal("500.00"),
            date=TODAY,
            by=owner,
        )
        collection = ledger.record_collection(
            account=account,
            cash_account=till,
            amount=Decimal("100.00"),
            method=PaymentMethod.CASH,
            date=TODAY,
            note="",
            applies=[],
            by=owner,
        )
        payment_out = ledger.record_payment_out(
            account=supplier_account,
            cash_account=till,
            amount=Decimal("40.00"),
            method=PaymentMethod.CASH,
            date=TODAY,
            note="",
            by=owner,
        )
        manual_entry = ledger.record_manual_entry(
            account=account,
            direction=Direction.DEBIT,
            amount=Decimal("25.00"),
            date=TODAY,
            reason="Late fee",
            by=owner,
        )
        transfer = ledger.record_transfer(
            kind=TransferKind.CASH,
            from_cash=bank,
            to_cash=till,
            amount=Decimal("10.00"),
            date=TODAY,
            note="",
            by=owner,
        )
        # F4: a part bought into the main store and one used on the fault.
        part = Part.objects.create(company=company, code=f"P-{letter}", name="Palet")
        store = stock.main_store(company.id, by=owner)
        purchase = stock.record_purchase(
            account=supplier_account,
            store=store,
            date=TODAY,
            lines=[stock.LineInput(part=part, quantity=Decimal("3"), unit_cost=Decimal("10"))],
            by=owner,
        )
        usage = stock.use_part(part=part, quantity=Decimal("1"), fault=fault, by=owner)
        # F6: a cheque, as a bare row: posting it would move the totals the
        # ledger assertions below are written against.
        from apps.notes.models import Note

        cheque = Note.objects.create(
            company=company,
            side="received",
            kind="cheque",
            number=f"CK-{letter}",
            account=account,
            amount=Decimal("40.00"),
            currency="TRY",
            date=TODAY,
            due_date=TODAY,
            status="in_hand",
        )
        # F9: an e-invoice, as a bare row on the draft.
        from django.utils import timezone as tz

        from apps.einvoice.models import EInvoice

        einvoice = EInvoice.objects.create(
            company=company,
            draft=draft,
            kind="e_arsiv",
            status="sent",
            number=f"EAR{letter}",
            ettn=f"ettn-{letter}",
            provider_ref=f"ref-{letter}",
            sent_at=tz.now(),
        )
        # F10: a check-in on the visit, as a bare row.
        from apps.checkins.models import CheckIn

        check_in = CheckIn.objects.create(
            company=company,
            user=owner,
            elevator=visit.elevator,
            visit=visit,
            latitude=Decimal("41.000000"),
            longitude=Decimal("29.000000"),
            accuracy_m=10,
            verdict="unknown",
            recorded_at=tz.now(),
        )
        # F11: an installation project for the lift's building.
        from apps.projects.models import Project, ProjectInstalment, ProjectStep

        project = Project.objects.create(
            company=company,
            customer=visit.elevator.building.customer,
            building=visit.elevator.building,
            kind="installation",
            title=f"Project {letter}",
            amount=Decimal("1000.00"),
        )
        ProjectStep.objects.create(company=company, project=project, stage="quote", position=0)
        ProjectInstalment.objects.create(
            company=company,
            project=project,
            label="All",
            due_date=tz.localdate(),
            amount=Decimal("1000.00"),
        )

    return Firm(
        company=company,
        owner=owner,
        records={
            "customer": customer,
            "customer-contact": contact,
            "customer-address": address,
            "complex": estate,
            "building": building,
            "elevator": elevator,
            "contract": contract,
            "attachment": attachment,
            "invitation": invitation,
            "user": colleague,
            "maintenance-visit": visit,
            "planned-visit": planned,
            "fault": fault,
            "inspection": inspection,
            "nonconformity": nonconformity,
            "repair-quote": quote,
            "invoice-draft": draft,
            "invoice-line": line,
            "customer-report": report,
            "ledger-account": account,
            "ledger-cash-account": bank,
            "ledger-supplier": supplier,
            "ledger-collection": collection,
            "ledger-field-collection": collection,
            "document-link": document_link,
            "ledger-payment-out": payment_out,
            "ledger-manual-entry": manual_entry,
            "ledger-transfer": transfer,
            "ledger-opening": opening,
            "stock-part": part,
            "stock-store": store,
            "stock-purchase": purchase,
            "part-usage": usage,
            "note": cheque,
            "e-invoice": einvoice,
            "check-in": check_in,
            "project": project,
        },
    )


@pytest.fixture
def two_firms(db) -> tuple[Firm, Firm]:
    """Two complete firms — one row of every routed resource, twice over."""
    return _build_firm("A", 1), _build_firm("B", 2)


class TestEveryRoutedResource:
    """One firm reaching for another firm's record, on every route there is."""

    def test_the_fixture_covers_every_detail_route(self, two_firms):
        # This is the test that catches the *next* resource. A viewset registered
        # tomorrow appears in DETAIL_ROUTES the moment its router line is
        # written, and this fails until somebody gives it a record to be denied.
        # Fixing it by deleting the assertion is the one wrong answer.
        ours, _ = two_firms
        assert set(ours.records) == set(DETAIL_ROUTES), (
            "A resource is registered on the router with no record in the "
            "cross-tenant fixture, so nothing checks that one firm cannot reach "
            "another firm's copy of it. Add it to _build_firm."
        )

    @pytest.mark.parametrize("basename", sorted(DETAIL_ROUTES))
    def test_another_firms_record_is_not_found(self, basename, two_firms):
        ours, theirs = two_firms
        url = reverse(f"{basename}-detail", args=[theirs.records[basename].pk])
        client = api_for(ours.owner)
        verbs = DETAIL_ROUTES[basename]
        assert verbs, f"{basename}-detail answers no verb, so nothing was tested"

        for verb in sorted(verbs):
            if verb in ("get", "delete"):
                response = getattr(client, verb)(url)
            else:
                response = getattr(client, verb)(url, {}, format="json")

            # 404 rather than 403: a 403 confirms the record exists, which lets
            # an outsider probe for valid ids and count a competitor's estate.
            assert response.status_code == 404, (
                f"{verb.upper()} {basename}-detail answered {response.status_code} "
                f"for another firm's record"
            )
            # And the code, not just the status. A 404 from a route that no
            # longer exists looks identical from the outside; only the body says
            # which of the two happened.
            assert error_code(response) == ErrorCode.NOT_FOUND.value

    @pytest.mark.parametrize("basename", sorted(DETAIL_ROUTES))
    def test_the_other_firms_record_is_untouched(self, basename, two_firms):
        ours, theirs = two_firms
        record = theirs.records[basename]
        url = reverse(f"{basename}-detail", args=[record.pk])
        client = api_for(ours.owner)
        for verb in sorted(DETAIL_ROUTES[basename] - {"get"}):
            if verb == "delete":
                client.delete(url)
            else:
                getattr(client, verb)(url, {}, format="json")

        # A refused write that nevertheless wrote is the failure mode a status
        # code alone would never show.
        with system_context():
            survivor = type(record).unscoped.get(pk=record.pk)
        assert survivor.company_id == theirs.company.id
        assert getattr(survivor, "is_deleted", False) is False

    def test_a_list_never_carries_another_firms_rows(self, two_firms):
        ours, theirs = two_firms
        client = api_for(ours.owner)
        for basename in sorted(DETAIL_ROUTES):
            if "get" not in DETAIL_ROUTES[basename]:
                continue
            try:
                url = reverse(f"{basename}-list")
            except NoReverseMatch:  # pragma: no cover - every router has a list
                continue
            response = client.get(url, LIST_PARAMS.get(basename, {}))
            assert response.status_code == 200, f"{basename}-list: {response.data}"
            rows = response.data["results"]
            theirs_pk = str(theirs.records[basename].pk)
            assert theirs_pk not in {str(row.get("id")) for row in rows}, (
                f"{basename}-list carried another firm's row"
            )


class TestRoutesWithoutADetailView:
    """The four resources the sweep above cannot reach, each on its own terms."""

    def test_a_contract_line_of_another_firm_cannot_be_removed(self, two_firms):
        ours, theirs = two_firms
        response = api_for(ours.owner).delete(
            reverse(
                "contract-remove-elevator",
                args=[theirs.records["contract"].pk, theirs.records["elevator"].pk],
            )
        )
        assert response.status_code == 404
        assert error_code(response) == ErrorCode.NOT_FOUND.value

        with system_context():
            line = ContractElevator.unscoped.get(contract=theirs.records["contract"])
        assert line.removed_at is None

    def test_another_firms_elevator_cannot_be_removed_from_our_own_contract(self, two_firms):
        ours, theirs = two_firms
        response = api_for(ours.owner).delete(
            reverse(
                "contract-remove-elevator",
                args=[ours.records["contract"].pk, theirs.records["elevator"].pk],
            )
        )
        # 422 rather than 404 here, and deliberately so: the contract in the path
        # is ours and does exist, and what is missing is a line on it. The code
        # is still NOT_FOUND, which is what the client acts on.
        assert response.status_code == 422
        assert error_code(response) == ErrorCode.NOT_FOUND.value

    def test_a_qr_token_from_another_firm_resolves_to_nothing(self, two_firms):
        ours, theirs = two_firms
        response = api_for(ours.owner).get(
            reverse("elevator-by-qr", args=[theirs.records["elevator"].qr_token])
        )
        # The sticker is physical and the token is short. A 403 would confirm it
        # is real and let someone map a competitor's estate by trying tokens.
        assert response.status_code == 404
        assert error_code(response) == ErrorCode.NOT_FOUND.value

    def test_the_audit_trail_stops_at_the_company_boundary(self, two_firms):
        ours, theirs = two_firms
        with system_context():
            AuditLog.objects.create(
                company_id=theirs.company.id,
                user_id=theirs.owner.id,
                table_name="customer",
                record_id=theirs.records["customer"].pk,
                action=AuditAction.UPDATE,
            )

        response = api_for(ours.owner).get(reverse("audit-log-list"))
        assert response.status_code == 200
        rows = response.data["results"]
        assert rows, "no entries at all, so nothing was actually filtered"
        assert {row["company_id"] for row in rows} == {str(ours.company.id)}

    def test_another_firms_notification_cannot_be_read_or_marked(self, two_firms):
        # Notifications have no detail route — only `{id}/read/` — so the sweep
        # above does not reach them. The id is real and belongs to their owner.
        ours, theirs = two_firms
        with company_context(theirs.company.id):
            theirs_notification = Notification.objects.create(
                company=theirs.company,
                recipient=theirs.owner,
                kind=NotificationKind.CONTRACT_EXPIRED,
                subject_type="contract",
                subject_id=theirs.records["contract"].pk,
                dedupe_key="isolation",
            )
        client = api_for(ours.owner)

        response = client.post(reverse("notification-read", args=[theirs_notification.pk]))
        assert response.status_code == 404
        assert error_code(response) == ErrorCode.NOT_FOUND.value

        client.post(reverse("notification-read-all"))
        listed = client.get(reverse("notification-list")).data["results"]
        assert str(theirs_notification.pk) not in {row["id"] for row in listed}
        with system_context():
            assert Notification.unscoped.get(pk=theirs_notification.pk).read_at is None

    def test_a_firm_never_sees_anothers_ledger(self, two_firms):
        # Cancelling is a POST on a detail action, which the sweep above does
        # not reach; the totals and the finance summary are sums, where another
        # firm's rows would hide as a wrong number rather than a stray row.
        ours, theirs = two_firms
        client = api_for(ours.owner)
        for basename in (
            "ledger-collection",
            "ledger-payment-out",
            "ledger-manual-entry",
            "ledger-transfer",
            "ledger-opening",
        ):
            document = theirs.records[basename]
            response = client.post(reverse(f"{basename}-cancel", args=[document.pk]))
            assert response.status_code == 404, basename
            assert error_code(response) == ErrorCode.NOT_FOUND.value
            with system_context():
                assert type(document).unscoped.get(pk=document.pk).cancelled_at is None

        response = client.get(
            reverse(
                "ledger-cash-account-movements", args=[theirs.records["ledger-cash-account"].pk]
            )
        )
        assert response.status_code == 404
        assert error_code(response) == ErrorCode.NOT_FOUND.value

        # Their account's statement, in every form, and sending it.
        their_account = theirs.records["ledger-account"].pk
        for name in ("statement", "statement-csv", "statement-pdf"):
            response = client.get(reverse(f"ledger-account-{name}", args=[their_account]))
            assert response.status_code == 404, name
            assert error_code(response) == ErrorCode.NOT_FOUND.value
        response = client.post(
            reverse("ledger-account-statement-send", args=[their_account]),
            {},
            format="json",
            HTTP_IDEMPOTENCY_KEY="their-statement",
        )
        assert response.status_code == 404
        assert error_code(response) == ErrorCode.NOT_FOUND.value

        with company_context(ours.company.id):
            our_movements = set(Movement.objects.values_list("pk", flat=True))
        with system_context():
            assert Movement.unscoped.exclude(pk__in=our_movements).exists()

        # Both firms hold the same documents, so a leak would double every sum.
        # Ours alone: the customer paid 100 and was charged 25, the supplier
        # was paid 40 and is owed 36 for parts (F4: 30 net plus 6 VAT).
        totals = client.get(reverse("ledger-account-list")).data["totals"]
        assert totals == {"receivables": "4.00", "payables": "75.00", "net": "-71.00"}
        (summary,) = client.get(reverse("ledger-finance-summary")).data["currencies"]
        assert {row["name"] for row in summary["cash_accounts"]} == {"Merkez kasa", "Bank"}
        their_bank = str(theirs.records["ledger-cash-account"].pk)
        assert their_bank not in {str(row["id"]) for row in summary["cash_accounts"]}
        assert (summary["money_in"], summary["money_out"]) == ("100.00", "40.00")
        assert (summary["receivables"], summary["payables"]) == ("4.00", "75.00")

        # The closed-through date is a singleton: it can only be our own.
        client.patch(reverse("ledger-settings"), {"closed_through": str(TODAY)}, format="json")
        with system_context():
            assert Company.unscoped.get(pk=theirs.company.pk).ledger_closed_through is None
            assert Company.unscoped.get(pk=ours.company.pk).ledger_closed_through == TODAY

    def test_the_company_endpoint_answers_only_for_your_own(self, two_firms):
        ours, theirs = two_firms
        response = api_for(ours.owner).get(reverse("company"))
        assert response.status_code == 200
        assert response.data["display_name"] == "Firm A"
        assert response.data["id"] != str(theirs.company.id)

    def test_there_is_no_route_that_takes_a_company_id(self):
        # The endpoint is a singleton on purpose: the only company a request can
        # address is the one already named in its token. A collection would
        # invite a client to try another id, and the only correct answer to that
        # is a 404 — so the route that would produce it does not exist.
        with pytest.raises(NoReverseMatch):
            reverse("company-detail", args=["00000000-0000-7000-8000-000000000000"])

    def test_settings_of_another_firm_cannot_be_written_through_our_own(self, two_firms):
        ours, theirs = two_firms
        api_for(ours.owner).patch(reverse("company"), {"display_name": "Renamed"}, format="json")
        with system_context():
            assert Company.unscoped.get(pk=theirs.company.pk).display_name == "Firm B"


# ---------------------------------------------------------------------------
# The boundary inside a company: what a technician sees of their own firm
# ---------------------------------------------------------------------------


@pytest.fixture
def firm_with_a_technician(db):
    """One firm, two customers, and a technician assigned to exactly one."""
    company, owner = services.register_company(
        legal_name="Assignment Ltd",
        display_name="Assignment",
        first_name="A",
        last_name="Owner",
        email="assignments@example.com",
        password=PASSWORD,
    )
    with company_context(company.id):
        assigned = Customer.objects.create(
            company=company, type=CustomerType.CORPORATE, legal_name="Assigned"
        )
        unassigned = Customer.objects.create(
            company=company, type=CustomerType.CORPORATE, legal_name="Unassigned"
        )
        for customer in (assigned, unassigned):
            Building.objects.create(
                company=company,
                customer=customer,
                name=f"Block of {customer.legal_name}",
                type=BuildingType.RESIDENTIAL,
                address_note="",
            )
        technician = User.objects.create_user(
            email="tech@example.com",
            password=PASSWORD,
            company=company,
            first_name="Field",
            last_name="Tech",
            role=Role.TECHNICIAN,
            is_email_verified=True,
        )
        UserCustomer.objects.create(
            company=company, user=technician, customer=assigned, assigned_by=owner
        )
    return company, owner, technician, assigned, unassigned


class TestTechnicianAssignments:
    """The second boundary: the company filter holds, the assignment must too.

    Note that `TechnicianScopedQueryset` is not currently mixed into any viewset
    — the narrowing that runs in production lives in `TenantViewSet.get_queryset`
    — so both are exercised here. A mixin nothing calls is still a mixin the next
    viewset will call.
    """

    def test_the_mixin_narrows_to_the_assigned_customers(self, firm_with_a_technician):
        company, _, technician, assigned, unassigned = firm_with_a_technician
        scoper = TechnicianScopedQueryset()
        scoper.customer_path = "customer"

        with company_context(company.id):
            visible = scoper.scope_to_assignments(Building.objects.all(), technician)
            names = {building.customer.legal_name for building in visible}

        # Remove the .filter() and this reads {"Assigned", "Unassigned"}: the
        # company boundary would still hold and the assignment boundary would
        # be gone, silently.
        assert names == {"Assigned"}

    def test_the_mixin_leaves_every_other_role_alone(self, firm_with_a_technician):
        company, owner, _, _, _ = firm_with_a_technician
        scoper = TechnicianScopedQueryset()
        scoper.customer_path = "customer"

        with company_context(company.id):
            visible = scoper.scope_to_assignments(Building.objects.all(), owner)
            assert visible.count() == 2

    def test_a_technician_with_no_assignments_sees_nothing_rather_than_everything(
        self, firm_with_a_technician
    ):
        company, _, _, _, _ = firm_with_a_technician
        with company_context(company.id):
            spare = User.objects.create_user(
                email="spare@example.com",
                password=PASSWORD,
                company=company,
                first_name="New",
                last_name="Tech",
                role=Role.TECHNICIAN,
            )
            scoper = TechnicianScopedQueryset()
            scoper.customer_path = "customer"
            assert scoper.scope_to_assignments(Building.objects.all(), spare).count() == 0

    def test_an_unassigned_customer_of_our_own_firm_is_a_404(self, firm_with_a_technician):
        _, _, technician, _, unassigned = firm_with_a_technician
        response = api_for(technician).get(reverse("customer-detail", args=[unassigned.pk]))
        # Same answer as another company's record, and for the same reason: the
        # narrowing changes what exists, not what is permitted.
        assert response.status_code == 404
        assert error_code(response) == ErrorCode.NOT_FOUND.value

    def test_a_list_shows_only_the_assigned_customers(self, firm_with_a_technician):
        _, _, technician, _, _ = firm_with_a_technician
        response = api_for(technician).get(reverse("customer-list"))
        assert [row["legal_name"] for row in response.data["results"]] == ["Assigned"]

    def test_an_unassigned_building_is_out_of_reach_too(self, firm_with_a_technician):
        company, _, technician, _, unassigned = firm_with_a_technician
        with company_context(company.id):
            building = Building.objects.get(customer=unassigned)
        response = api_for(technician).get(reverse("building-detail", args=[building.pk]))
        assert response.status_code == 404
        assert error_code(response) == ErrorCode.NOT_FOUND.value


# ---------------------------------------------------------------------------
# system_context(): the one place the filter is deliberately off
# ---------------------------------------------------------------------------


class TestSystemContextCallers:
    """One test per call site that a foreign identifier can reach.

    `apps/users/services.py` opens `system_context()` fourteen times. The ones
    below are those an outsider can steer with an identifier belonging to
    somebody else — an e-mail address, a refresh token, a session id, a one-time
    token, an invitation link. The remaining call sites take a `User` object the
    server has already resolved, and are exercised through the ones that do.

    Session revocation by id is covered next door, in test_account_security.
    """

    def test_signing_in_scopes_the_session_to_the_signers_own_company(self, two_firms):
        # authenticate() at services.py:147 looks a user up by e-mail with no
        # company bound, because the company comes *from* the user. What must
        # not follow is a session that can see anybody else.
        ours, theirs = two_firms
        client = APIClient()
        response = client.post(
            reverse("auth:login"), {"email": theirs.owner.email, "password": PASSWORD}
        )
        assert response.status_code == 200, response.data
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")

        listed = client.get(reverse("customer-list")).data["results"]
        assert [row["legal_name"] for row in listed] == ["Customer of B"]

    def test_a_reset_token_changes_only_the_account_it_was_issued_for(self, two_firms):
        # request_password_reset() at :429 and _consume_one_time_token() at :412.
        # Both are reached with an identifier chosen by whoever is asking.
        ours, theirs = two_firms
        with company_context(ours.company.id):
            token = services.request_password_reset(theirs.owner.email)
        assert token is not None

        services.confirm_password_reset(token=token, new_password=NEW_PASSWORD)

        theirs.owner.refresh_from_db()
        ours.owner.refresh_from_db()
        assert theirs.owner.check_password(NEW_PASSWORD)
        assert ours.owner.check_password(PASSWORD), "a reset reached across the boundary"

    def test_a_reset_token_cannot_be_spent_twice(self, two_firms):
        _, theirs = two_firms
        token = services.request_password_reset(theirs.owner.email)
        assert token is not None
        services.confirm_password_reset(token=token, new_password=NEW_PASSWORD)
        with pytest.raises(BusinessRuleError):
            services.confirm_password_reset(token=token, new_password="third-password-here")

    def test_an_unknown_address_yields_no_token_at_all(self, two_firms):
        # The unfiltered lookup must not become an account-enumeration tool. The
        # view answers the same way either way; what is checked here is that the
        # service found nobody rather than somebody it should not have.
        assert services.request_password_reset("nobody@example.com") is None

    def test_an_invitation_lands_the_account_in_the_inviting_company(self, two_firms):
        # invitation_for_token() at :555 and accept_invitation() at :571. These
        # two are the call sites where the system context is load-bearing rather
        # than defensive: Invitation *is* tenant-scoped, so without it the lookup
        # returns nothing and no invitation is ever acceptable.
        ours, theirs = two_firms
        with company_context(theirs.company.id):
            _, token = services.create_invitation(
                company=theirs.company,
                email="joiner@example.com",
                first_name="Yeni",
                last_name="Kisi",
                role=Role.OPERATIONS,
                invited_by=theirs.owner,
            )

        # Accepted while a different company happens to be bound — a warm worker,
        # a background job, a future endpoint that authenticates first. The
        # invitation decides the company; the ambient context never does.
        with company_context(ours.company.id):
            preview = services.invitation_for_token(token)
            joined = services.accept_invitation(token=token, password=PASSWORD)

        assert preview.company_id == theirs.company.id
        assert joined.company_id == theirs.company.id

        listed = api_for(joined).get(reverse("customer-list")).data["results"]
        assert [row["legal_name"] for row in listed] == ["Customer of B"]

    def test_an_accepted_invitation_stops_working(self, two_firms):
        _, theirs = two_firms
        with company_context(theirs.company.id):
            _, token = services.create_invitation(
                company=theirs.company,
                email="joiner2@example.com",
                first_name="Yeni",
                last_name="Kisi",
                role=Role.OPERATIONS,
                invited_by=theirs.owner,
            )
        services.accept_invitation(token=token, password=PASSWORD)
        with pytest.raises(BusinessRuleError):
            services.accept_invitation(token=token, password=PASSWORD)

    def test_a_refresh_token_from_another_company_is_not_our_session(self, two_firms):
        # session_for_refresh_token() at :277. The lookup is scoped to the user
        # as well as the token, so a cookie belonging to somebody else cannot
        # mark one of their chains as ours.
        ours, theirs = two_firms
        theirs_pair = services.issue_tokens(theirs.owner)
        assert services.session_for_refresh_token(ours.owner, theirs_pair.refresh) is None
        assert services.session_for_refresh_token(theirs.owner, theirs_pair.refresh) is not None

    def test_rotating_another_companys_token_leaves_our_sessions_alone(self, two_firms):
        # rotate_refresh_token() at :207, including the replay defence, which
        # revokes every session of the token's own user and nobody else's.
        ours, theirs = two_firms
        ours_pair = services.issue_tokens(ours.owner)
        theirs_pair = services.issue_tokens(theirs.owner)

        services.rotate_refresh_token(refresh_token=theirs_pair.refresh)
        with pytest.raises(BusinessRuleError):
            services.rotate_refresh_token(refresh_token=theirs_pair.refresh)

        # Their replay took out their sessions. Ours is still good.
        assert services.rotate_refresh_token(refresh_token=ours_pair.refresh)

    def test_signing_out_of_another_companys_session_is_not_signing_out_of_ours(self, two_firms):
        # revoke_refresh_token() at :250.
        ours, theirs = two_firms
        ours_pair = services.issue_tokens(ours.owner)
        theirs_pair = services.issue_tokens(theirs.owner)

        services.revoke_refresh_token(theirs_pair.refresh)

        with pytest.raises(BusinessRuleError):
            services.rotate_refresh_token(refresh_token=theirs_pair.refresh)
        assert services.rotate_refresh_token(refresh_token=ours_pair.refresh)

    def test_the_session_list_never_shows_another_companys_devices(self, two_firms):
        # live_sessions() at :296.
        ours, theirs = two_firms
        services.issue_tokens(theirs.owner)
        services.issue_tokens(theirs.owner)
        services.issue_tokens(ours.owner)

        chains = {session.user_id for session in services.live_sessions(ours.owner)}
        assert chains == {ours.owner.id}

    def test_ending_every_other_session_ends_none_of_theirs(self, two_firms):
        # revoke_other_sessions() at :330.
        ours, theirs = two_firms
        services.issue_tokens(ours.owner)
        services.issue_tokens(ours.owner)
        theirs_pair = services.issue_tokens(theirs.owner)

        services.revoke_other_sessions(user=ours.owner, keep=None)

        assert services.live_sessions(ours.owner) == []
        assert services.rotate_refresh_token(refresh_token=theirs_pair.refresh)


# ---------------------------------------------------------------------------
# The test that covers code nobody has written yet
# ---------------------------------------------------------------------------


# Models that carry a company and are deliberately not tenant-managed. Each
# entry is a decision with a reason; adding one is how the decision gets
# reviewed, and the test below refuses entries that no longer name a model.
NOT_TENANT_MANAGED: dict[str, str] = {
    "users.User": (
        "Authentication has to find a user before the company is known, because "
        "the company comes from the user. Scoped by hand in UserViewSet."
    ),
    "audit.AuditLog": (
        "Append-only, and company_id is a plain UUID rather than a foreign key "
        "so an entry outlives its subject. Scoped by hand in AuditLogViewSet."
    ),
    "core.IdempotencyKey": (
        "Infrastructure rather than a business record, hard-deleted when it "
        "expires. Every read already keys on company and user together."
    ),
}


def _carries_a_company(model: Any) -> bool:
    names = {field.name for field in model._meta.get_fields()}
    return bool(names & {"company", "company_id"})


class TestEveryModelIsScoped:
    """Worth more than any individual case: it covers the models not yet written.

    A model declared tomorrow with a plain ``models.Manager`` passes every other
    test in this suite — there is no endpoint yet, so nothing calls it, so
    nothing fails. It fails here, on the day the model is added, which is the
    only day the fix is cheap.
    """

    def test_every_company_owned_model_defaults_to_the_tenant_manager(self):
        offenders = []
        for model in apps.get_models():
            if not _carries_a_company(model) or model._meta.label in NOT_TENANT_MANAGED:
                continue
            if not isinstance(model._default_manager, TenantManager):
                offenders.append(
                    f"{model._meta.label}: default manager is "
                    f"{type(model._default_manager).__name__}, not TenantManager"
                )
        assert offenders == [], (
            "A model owned by a company is readable without the company filter. "
            "Derive it from CompanyOwnedModel, or add it to NOT_TENANT_MANAGED "
            "with the reason: " + "; ".join(offenders)
        )

    def test_every_company_owned_model_is_scoped_through_its_relations_too(self):
        # base_manager is what a traversal uses — building.elevator_set and
        # every forward FK fetch. A model whose default manager is scoped and
        # whose base manager is not leaks the moment somebody follows a relation
        # instead of querying the model.
        offenders = []
        for model in apps.get_models():
            if not _carries_a_company(model) or model._meta.label in NOT_TENANT_MANAGED:
                continue
            if not isinstance(model._meta.base_manager, TenantManager):
                offenders.append(
                    f"{model._meta.label}: base manager is "
                    f"{type(model._meta.base_manager).__name__}, not TenantManager"
                )
        assert offenders == [], (
            "base_manager_name has been lost, so following a relation steps "
            "around the tenant boundary: " + "; ".join(offenders)
        )

    def test_the_exemption_list_names_only_real_models(self):
        # Otherwise the list rots into a place to hide things: a model renamed
        # or removed leaves a stale entry that silently exempts nothing, and the
        # next model to take that label inherits the exemption.
        carrying = {model._meta.label for model in apps.get_models() if _carries_a_company(model)}
        assert set(NOT_TENANT_MANAGED) <= carrying, (
            "NOT_TENANT_MANAGED names something that is not a model carrying a "
            f"company: {sorted(set(NOT_TENANT_MANAGED) - carrying)}"
        )

    def test_the_models_this_suite_knows_about_are_all_of_them(self):
        # A guard on the guard. If someone adds a company-owned model and gives
        # it a TenantManager, the tests above pass and nothing tells anyone the
        # HTTP sweep has not been extended. This names the set out loud, so
        # adding a model is a two-line diff that has to be looked at.
        expected = {
            "attachments.Attachment",
            "audit.AuditLog",
            # Over HTTP in the sweep above, and in tests/test_billing.py.
            "billing.InvoiceDraft",
            "billing.InvoiceLine",
            "contracts.Contract",
            "contracts.ContractElevator",
            "core.IdempotencyKey",
            "customers.Customer",
            "customers.CustomerAddress",
            "customers.CustomerContact",
            "elevators.Elevator",
            # Over HTTP in the sweep above; the public report in
            # tests/test_public_fault_report.py.
            "faults.Fault",
            # Over HTTP in the sweep above, and in tests/test_inspections.py.
            "inspections.Inspection",
            "inspections.NonConformity",
            # F0. Over HTTP in the sweep above (every routed document, account,
            # cash account and supplier) and in TestRoutesWithoutADetailView
            # (cancel, totals, the finance summary); the rest at the manager in
            # tests/test_ledger.py.
            "ledger.Account",
            "ledger.CashAccount",
            "ledger.Collection",
            "ledger.CollectionApplication",
            "ledger.DocumentCounter",
            "ledger.ManualEntry",
            "ledger.Movement",
            "ledger.OpeningBalance",
            "ledger.PaymentOut",
            "ledger.Supplier",
            "ledger.Transfer",
            # Over HTTP in the sweep above, and in tests/test_document_links.py.
            "sharing.DocumentLink",
            # F4: over HTTP in the sweep above, and in tests/test_stock.py.
            "stock.Part",
            "stock.PartUsage",
            "stock.Purchase",
            "stock.PurchaseLine",
            "stock.StockLevel",
            "stock.StockMovement",
            "stock.Store",
            # F7: the log is list-only; both are tested in tests/test_messaging.py.
            "messaging.MessagingSettings",
            "messaging.SmsMessage",
            # F6: over HTTP in the sweep above, and in tests/test_notes.py.
            "notes.Note",
            "notes.NoteEvent",
            # F9: over HTTP in the sweep above, and in tests/test_einvoice.py.
            "einvoice.EInvoice",
            # F10: over HTTP in the sweep above, and in tests/test_checkins.py.
            "checkins.CheckIn",
            # F12: no detail routes; tests/test_assistant.py reads per firm.
            "assistant.AssistantSettings",
            "assistant.AssistantQuestion",
            # F11: over HTTP in the sweep above, and in tests/test_projects.py.
            "projects.Project",
            "projects.ProjectStep",
            "projects.ProjectInstalment",
            "einvoice.EInvoiceSettings",
            # Not routed yet; their tenant boundary is tested in
            # tests/test_checklist_template.py and the endpoints come with it.
            "maintenance.ChecklistPeriod",
            "maintenance.ChecklistTemplate",
            "maintenance.ChecklistTemplateItem",
            "maintenance.MaintenanceVisit",
            "maintenance.MaintenanceVisitItem",
            # Over HTTP in the sweep above, and in tests/test_planned_visits.py.
            "maintenance.PlannedVisit",
            # Over HTTP below (TestRoutesWithoutADetailView) and in depth in
            # tests/test_notifications.py.
            "notifications.Notification",
            "notifications.NotificationPreference",
            # Isolated by customer as well as by firm: tests/test_portal.py.
            "portal.PortalAccount",
            "properties.Building",
            "properties.Complex",
            # Over HTTP in the sweep above; the portal's in tests/test_repair_quotes.py.
            "quotes.RepairQuote",
            # Not routed yet; its tenant boundary is tested in
            # tests/test_customer_reports.py and the endpoints come with it.
            "reports.CustomerReport",
            # Not routed yet; its tenant boundary is tested at the manager in
            # tests/test_company_roles_model.py and the endpoints come with it.
            "users.CompanyRole",
            "users.Invitation",
            "users.User",
            "users.UserCustomer",
        }
        actual = {model._meta.label for model in apps.get_models() if _carries_a_company(model)}
        assert actual == expected, (
            "The set of models that belong to a company has changed. Give the "
            "new one a cross-tenant test — over HTTP if it is routed — before "
            "updating this list."
        )

    def test_the_unscoped_manager_is_the_only_way_across(self):
        # Named to be conspicuous, and it has to stay the only escape hatch:
        # a second unfiltered manager on a company-owned model would be one
        # nobody reviews.
        for model in apps.get_models():
            if not isinstance(model._default_manager, TenantManager):
                continue
            unfiltered = {
                name
                for name, manager in model._meta.managers_map.items()
                if not isinstance(manager, TenantManager)
            }
            assert unfiltered == {"unscoped"}, (
                f"{model._meta.label} has an unfiltered manager other than "
                f"`unscoped`: {sorted(unfiltered - {'unscoped'})}"
            )
