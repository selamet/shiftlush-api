"""F9: sending invoice drafts as e-Fatura or e-Arsiv, and following them.

docs/superpowers/specs/2026-12-14-f9-e-invoice-design.md. The integrator is the
in-memory fake (EINVOICE_PROVIDER_OVERRIDE = "fake").
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.billing.models import InvoiceDraft, InvoiceLine, InvoiceLineKind, InvoiceStatus
from apps.einvoice import services
from apps.einvoice.models import EInvoice, EInvoiceStatus
from apps.einvoice.providers import FakeIntegrator
from apps.einvoice.tasks import refresh_e_invoices
from apps.ledger.balances import account_balance
from apps.ledger.models import Account
from core.context import company_context
from core.scheduling import local_today
from tests.test_faults import Shop, api_for
from tests.test_portal import portal_for, world  # noqa: F401 - the fixture

TODAY = local_today()


def make_draft(shop: Shop, customer=None, *, priced: bool = True, back: int = 30) -> InvoiceDraft:
    with company_context(shop.company.id):
        draft = InvoiceDraft.objects.create(
            company=shop.company,
            contract=shop.contract,
            customer=customer or shop.customer,
            period_start=TODAY - timedelta(days=back),
            period_end=TODAY - timedelta(days=1),
            currency="TRY",
            vat_rate="20.00",
            subtotal="1000.00",
            vat_amount="200.00",
            total="1200.00",
        )
        InvoiceLine.objects.create(
            company=shop.company,
            draft=draft,
            kind=InvoiceLineKind.MANUAL,
            description="Bakim ucreti",
            quantity="1.0000",
            unit_price="1000.00" if priced else None,
            amount="1000.00" if priced else "0",
            needs_price=not priced,
        )
    return draft


def send(shop: Shop, draft: InvoiceDraft, user=None):
    return api_for(user or shop.owner).post(
        reverse("e-invoice-list"),
        {"draft": str(draft.pk)},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )


@pytest.fixture
def shop(db) -> Shop:
    FakeIntegrator.sent.clear()
    FakeIntegrator.statuses.clear()
    return Shop("E")


def test_sending_issues_the_draft_with_the_integrators_number(shop):
    draft = make_draft(shop)
    response = send(shop, draft)
    assert response.status_code == 201, response.data
    assert response.data["kind"] == "e_arsiv" and response.data["status"] == "sent"
    number = response.data["number"]
    with company_context(shop.company.id):
        draft.refresh_from_db()
        assert draft.status == InvoiceStatus.ISSUED
        assert draft.invoice_number == number and draft.invoice_date == TODAY
        assert account_balance(Account.objects.get(customer=shop.customer)) == Decimal("1200.00")


def test_a_registered_taxpayer_gets_an_e_fatura(shop):
    with company_context(shop.company.id):
        shop.customer.tax_number = "1234567890"
        shop.customer.save()
    response = send(shop, make_draft(shop))
    assert response.data["kind"] == "e_fatura"
    sent = next(iter(FakeIntegrator.sent.values()))
    assert sent.recipient_tax_number == "1234567890" and sent.total == Decimal("1200.00")


def test_a_customer_without_a_number_is_the_unknown_individual(shop):
    send(shop, make_draft(shop))
    sent = next(iter(FakeIntegrator.sent.values()))
    assert sent.recipient_tax_number == services.UNKNOWN_INDIVIDUAL


def test_an_unpriced_line_is_never_sent(shop):
    response = send(shop, make_draft(shop, priced=False))
    assert response.status_code == 422 or response.status_code == 400
    assert FakeIntegrator.sent == {}


def test_a_draft_is_sent_once(shop):
    draft = make_draft(shop)
    send(shop, draft)
    again = send(shop, draft)
    assert again.status_code == 409
    assert len(FakeIntegrator.sent) == 1


def test_no_integrator_no_sending(shop, settings):
    settings.EINVOICE_PROVIDER_OVERRIDE = ""
    response = send(shop, make_draft(shop))
    assert response.status_code == 409
    assert response.data["error"]["code"] == "EINVOICE_NOT_SET_UP"
    data = api_for(shop.owner).get(reverse("e-invoice-settings")).data
    assert data["connected"] is False and data["integrator"] == "none"


def test_a_rejection_cancels_the_invoice(shop):
    with company_context(shop.company.id):
        shop.customer.tax_number = "1234567890"
        shop.customer.save()
    created = send(shop, make_draft(shop)).data
    with company_context(shop.company.id):
        einvoice = EInvoice.objects.get(pk=created["id"])
    FakeIntegrator.statuses[einvoice.provider_ref] = (EInvoiceStatus.REJECTED, "Tutar hatali")
    response = api_for(shop.owner).post(reverse("e-invoice-refresh", args=[created["id"]]))
    assert response.data["status"] == "rejected" and response.data["message"] == "Tutar hatali"
    with company_context(shop.company.id):
        assert InvoiceDraft.objects.get(pk=created["draft"]).status == InvoiceStatus.CANCELLED


def test_the_daily_job_follows_what_is_pending(shop):
    send(shop, make_draft(shop))
    assert refresh_e_invoices.call() == 1
    with company_context(shop.company.id):
        assert EInvoice.objects.get().status == EInvoiceStatus.ACCEPTED


def test_an_e_arsiv_cancels_within_the_window_only(shop, monkeypatch):
    created = send(shop, make_draft(shop)).data
    url = reverse("e-invoice-cancel", args=[created["id"]])
    later = TODAY + timedelta(days=services.CANCEL_DAYS + 1)
    monkeypatch.setattr(services, "local_today", lambda: later)
    refused = api_for(shop.owner).post(url, {"reason": "Yanlis"}, format="json")
    assert refused.status_code == 409
    assert refused.data["error"]["code"] == "EINVOICE_NOT_CANCELLABLE"
    monkeypatch.setattr(services, "local_today", lambda: TODAY)
    done = api_for(shop.owner).post(url, {"reason": "Yanlis"}, format="json")
    assert done.status_code == 200, done.data
    assert done.data["status"] == "cancelled"
    with company_context(shop.company.id):
        assert account_balance(Account.objects.get(customer=shop.customer)) == 0


def test_an_e_fatura_is_not_cancelled_by_the_sender(shop):
    with company_context(shop.company.id):
        shop.customer.tax_number = "1234567890"
        shop.customer.save()
    created = send(shop, make_draft(shop)).data
    response = api_for(shop.owner).post(
        reverse("e-invoice-cancel", args=[created["id"]]), {"reason": "x"}, format="json"
    )
    assert response.status_code == 409


def test_the_pdf_comes_from_the_integrator(shop):
    created = send(shop, make_draft(shop)).data
    response = api_for(shop.owner).get(reverse("e-invoice-pdf", args=[created["id"]]))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")


def test_the_password_is_kept_and_never_shown(shop):
    client = api_for(shop.owner)
    client.patch(
        reverse("e-invoice-settings"), {"username": "firma", "password": "s3cret"}, format="json"
    )
    data = client.patch(reverse("e-invoice-settings"), {"password": ""}, format="json").data
    assert data["has_password"] is True and "password" not in data
    with company_context(shop.company.id):
        assert services.settings_for(shop.company.id).password == "s3cret"


def test_operations_and_technicians_stay_out(shop):
    assert api_for(shop.ops).get(reverse("e-invoice-list")).status_code == 403
    assert api_for(shop.tech).get(reverse("e-invoice-settings")).status_code == 403
    assert send(shop, make_draft(shop), user=shop.tech).status_code == 403


def test_the_customer_sees_its_own_e_invoices_in_the_portal(world):  # noqa: F811
    FakeIntegrator.sent.clear()
    shop = world["shop"]
    ours, theirs = world["ours"], world["neighbour"]
    mine = send(shop, make_draft(shop, ours.customer)).data
    send(shop, make_draft(shop, theirs.customer, back=60))
    client = portal_for(ours.account)
    rows = client.get(reverse("portal-e-invoice-list")).data["results"]
    assert [row["number"] for row in rows] == [mine["number"]]
    assert client.get(reverse("portal-e-invoice-pdf", args=[mine["id"]])).status_code == 200


def test_the_list_filters_by_draft(shop):
    first, second = make_draft(shop), make_draft(shop, back=60)
    send(shop, first)
    sent = send(shop, second).data
    rows = api_for(shop.owner).get(reverse("e-invoice-list"), {"draft": str(second.pk)}).data
    assert [row["id"] for row in rows["results"]] == [sent["id"]]
