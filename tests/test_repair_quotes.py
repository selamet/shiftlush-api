"""Repair quotes: from a nonconformity to approved work and a priced invoice line
(GH-188).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.urls import reverse

from apps.faults.models import Fault, FaultPriority
from apps.inspections.models import Inspection, Label, NonConformity
from apps.portal import services as portal_services
from apps.quotes.documents import build_html
from apps.quotes.models import QuoteStatus, RepairQuote
from core.context import company_context
from core.error_codes import ErrorCode
from core.scheduling import local_today
from tests.test_faults import Shop, api_for
from tests.test_portal import PASSWORD, portal_for

D = Decimal


class Quoting(Shop):
    def __init__(self) -> None:
        super().__init__()
        today = local_today()
        with company_context(self.company.id):
            inspection = Inspection.objects.create(
                company=self.company,
                elevator=self.elevator,
                inspected_on=today - timedelta(days=10),
                label=Label.RED,
                next_inspection_due=today + timedelta(days=355),
                correction_deadline=today + timedelta(days=50),
            )
            self.defect = NonConformity.objects.create(
                company=self.company,
                inspection=inspection,
                description="Kabin kapisi kilidi arizali",
                severity=Label.RED,
            )

    def post(self, path: str, body: dict[str, Any] | None = None, by: Any = None) -> Any:
        return api_for(by or self.ops).post(path, body or {}, format="json")

    def quote(self, **body: Any) -> dict[str, Any]:
        response = self.post(
            reverse("repair-quote-list"),
            {
                "nonconformity": str(self.defect.pk),
                "labour_amount": "1500.00",
                "parts_amount": "2500.50",
                **body,
            },
        )
        assert response.status_code == 201, response.data
        return dict(response.data)

    def act(self, quote_id: Any, verb: str, by: Any = None, **body: Any) -> Any:  # type: ignore[override]
        return self.post(reverse(f"repair-quote-{verb}", args=[quote_id]), body, by=by)


@pytest.fixture
def firm(db: None) -> Quoting:
    return Quoting()


def test_a_quote_from_a_nonconformity_takes_its_lift_and_description(firm: Quoting) -> None:
    quote = firm.quote()

    assert quote["status"] == QuoteStatus.DRAFT
    assert quote["elevator"] == firm.elevator.pk
    assert quote["customer"] == firm.customer.pk
    assert quote["description"] == "Kabin kapisi kilidi arizali"
    assert quote["number"].startswith("T")
    assert (quote["subtotal"], quote["vat_amount"], quote["total"]) == (
        "4000.50",
        "800.10",
        "4800.60",
    )


def test_a_quote_for_a_lift_needs_a_description(firm: Quoting) -> None:
    response = firm.post(reverse("repair-quote-list"), {"elevator": str(firm.elevator.pk)})

    assert response.status_code == 400
    assert "description" in response.data["error"]["details"][0]["field"]


def test_send_then_approve_in_the_office_opens_priced_billable_work(firm: Quoting) -> None:
    quote = firm.quote()
    assert firm.act(quote["id"], "send").status_code == 200

    response = firm.act(quote["id"], "approve", decided_by_name="Site yoneticisi Ayse")

    assert response.status_code == 200, response.data
    assert response.data["status"] == QuoteStatus.APPROVED
    assert response.data["decided_via"] == "office"
    fault = Fault.unscoped.get(pk=response.data["fault"])
    assert (fault.billable, fault.billable_overridden) == (True, True)
    assert (fault.labour_amount, fault.parts_amount) == (D("1500.00"), D("2500.50"))
    # A red defect: the lift may not run until it is fixed.
    assert fault.priority == FaultPriority.HIGH
    assert fault.description.startswith(quote["number"])
    assert NonConformity.unscoped.get(pk=firm.defect.pk).fault_id == fault.pk


def test_a_sent_quote_cannot_be_edited(firm: Quoting) -> None:
    quote = firm.quote()
    firm.act(quote["id"], "send")

    response = api_for(firm.ops).patch(
        reverse("repair-quote-detail", args=[quote["id"]]), {"labour_amount": "1"}, format="json"
    )

    assert response.status_code == 409
    assert response.data["error"]["code"] == ErrorCode.QUOTE_TRANSITION_NOT_ALLOWED.value


def test_an_empty_quote_is_not_sent(firm: Quoting) -> None:
    quote = firm.quote(labour_amount="0", parts_amount="0")

    response = firm.act(quote["id"], "send")

    assert response.status_code == 422
    assert response.data["error"]["code"] == ErrorCode.QUOTE_EMPTY.value


def test_a_draft_cannot_be_approved(firm: Quoting) -> None:
    quote = firm.quote()

    response = firm.act(quote["id"], "approve", decided_by_name="X")

    assert response.status_code == 409


def test_an_expired_quote_cannot_be_approved(firm: Quoting) -> None:
    quote = firm.quote(valid_until=str(local_today() + timedelta(days=5)))
    firm.act(quote["id"], "send")
    RepairQuote.unscoped.filter(pk=quote["id"]).update(
        valid_until=local_today() - timedelta(days=1)
    )

    response = firm.act(quote["id"], "approve", decided_by_name="X")

    assert response.status_code == 422
    assert response.data["error"]["code"] == ErrorCode.QUOTE_EXPIRED.value


def test_reject_and_cancel(firm: Quoting) -> None:
    rejected = firm.quote()
    firm.act(rejected["id"], "send")
    response = firm.act(rejected["id"], "reject", decided_by_name="Ayse", reason="Pahali")
    assert (response.data["status"], response.data["reject_reason"]) == ("rejected", "Pahali")

    cancelled = firm.quote()
    assert firm.act(cancelled["id"], "cancel").data["status"] == QuoteStatus.CANCELLED
    assert firm.act(cancelled["id"], "send").status_code == 409


def test_who_may_do_what(firm: Quoting) -> None:
    quote = firm.quote()

    assert api_for(firm.accountant).get(reverse("repair-quote-list")).status_code == 200
    assert firm.act(quote["id"], "send", by=firm.accountant).status_code == 403
    assert api_for(firm.tech).get(reverse("repair-quote-list")).status_code == 403


def test_the_pdf_page_has_the_terms_and_a_place_to_sign(firm: Quoting) -> None:
    quote = firm.quote()
    with company_context(firm.company.id):
        page = build_html(RepairQuote.objects.get(pk=quote["id"]))

    assert quote["number"] in page
    assert "4.800,60" in page
    assert "Teklifi onaylayan" in page


# --- The portal --------------------------------------------------------------


@pytest.fixture
def account(firm: Quoting) -> Any:
    from apps.customers.models import CustomerContact

    with company_context(firm.company.id):
        contact = CustomerContact.objects.create(
            company=firm.company,
            customer=firm.customer,
            full_name="Ayse Yonetici",
            email="ayse@example.com",
        )
        _, token = portal_services.invite(customer=firm.customer, contact=contact)
    return portal_services.accept(token=token, password=PASSWORD)


def test_the_portal_sees_sent_quotes_only_and_approves_one(firm: Quoting, account: Any) -> None:
    draft = firm.quote()
    sent = firm.quote()
    firm.act(sent["id"], "send")
    client = portal_for(account)

    listed = client.get(reverse("portal-repair-quote-list")).data["results"]
    assert [row["id"] for row in listed] == [sent["id"]]
    assert "notes" not in listed[0]
    assert client.get(reverse("portal-repair-quote-detail", args=[draft["id"]])).status_code == 404

    response = client.post(reverse("portal-repair-quote-approve", args=[sent["id"]]))

    assert response.status_code == 200, response.data
    quote = RepairQuote.unscoped.get(pk=sent["id"])
    assert (quote.status, quote.decided_via, quote.decided_by_name) == (
        QuoteStatus.APPROVED,
        "portal",
        "Ayse Yonetici",
    )
    assert quote.fault_id is not None
    assert Fault.unscoped.get(pk=quote.fault_id).reported_by_id == firm.ops.pk


def test_the_portal_rejects_with_a_reason(firm: Quoting, account: Any) -> None:
    sent = firm.quote()
    firm.act(sent["id"], "send")

    response = portal_for(account).post(
        reverse("portal-repair-quote-reject", args=[sent["id"]]), {"reason": "Butce yok"}
    )

    assert response.status_code == 200
    assert RepairQuote.unscoped.get(pk=sent["id"]).reject_reason == "Butce yok"
