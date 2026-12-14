"""F3: the fault's service report, public document links, and the visit rating.

docs/superpowers/specs/2026-12-14-f3-documents-and-links-design.md.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.faults.documents import build_report_html
from apps.faults.models import Fault, FaultChannel
from apps.maintenance.documents import build_form_html
from apps.maintenance.models import MaintenanceVisit, VisitStatus
from apps.sharing.models import DocumentLink
from core.context import company_context, system_context
from core.scheduling import local_today
from tests.test_faults import Shop, api_for


@pytest.fixture
def shop(db: None) -> Shop:
    return Shop("D")


def make_visit(shop: Shop, **extra: Any) -> MaintenanceVisit:
    with company_context(shop.company.id):
        return MaintenanceVisit.objects.create(
            company=shop.company,
            elevator=shop.elevator,
            contract=shop.contract,
            technician=shop.tech,
            visit_date=local_today(),
            status=VisitStatus.COMPLETED,
            work_notes="All good",
            **extra,
        )


def make_fault(shop: Shop) -> Fault:
    with company_context(shop.company.id):
        return Fault.objects.create(
            company=shop.company,
            elevator=shop.elevator,
            technician=shop.tech,
            reference="R2D2X1",
            channel=FaultChannel.STAFF,
            description="Door <stuck>",
            resolution_notes="Roller replaced",
            reported_at=timezone.now(),
        )


def share(user: Any, **body: Any) -> Any:
    return api_for(user).post(
        reverse("document-link-list"), body, format="json", HTTP_IDEMPOTENCY_KEY=uuid4().hex
    )


def public(token: str) -> Any:
    from rest_framework.test import APIClient

    return APIClient().get(reverse("public-document", args=[token]))


class TestSharing:
    def test_a_link_opens_the_visit_without_an_account(self, shop):
        visit = make_visit(shop, rating=5)
        response = share(shop.tech, visit=str(visit.pk))
        assert response.status_code == 201, response.data
        url = response.data["url"]
        token = url.rsplit("/", 1)[-1]
        assert url.endswith(f"/d/{token}") and len(token) >= 32
        assert response.data["is_live"] is True

        opened = public(token)
        assert opened.status_code == 200
        assert opened.data["kind"] == "visit"
        assert opened.data["company_name"] == shop.company.display_name
        assert opened.data["rating"] == 5
        assert opened.data["summary"] == "All good"
        assert opened.data["pdf_path"].endswith(f"/public/documents/{token}/document.pdf")

    def test_sharing_again_returns_the_live_link(self, shop):
        fault = make_fault(shop)
        first = share(shop.ops, fault=str(fault.pk)).data
        again = share(shop.owner, fault=str(fault.pk)).data
        assert first["id"] == again["id"]
        assert public(first["url"].rsplit("/", 1)[-1]).data["reference"] == "R2D2X1"

    def test_a_revoked_link_stops_opening_and_a_new_one_is_made(self, shop):
        visit = make_visit(shop)
        link = share(shop.ops, visit=str(visit.pk)).data
        token = link["url"].rsplit("/", 1)[-1]
        client = api_for(shop.ops)
        revoked = client.post(reverse("document-link-revoke", args=[link["id"]]))
        assert revoked.status_code == 200
        assert revoked.data["is_live"] is False
        assert public(token).status_code == 404
        again = client.post(reverse("document-link-revoke", args=[link["id"]]))
        assert again.status_code == 409
        fresh = share(shop.ops, visit=str(visit.pk)).data
        assert fresh["id"] != link["id"]

    def test_an_expired_or_unknown_token_is_not_found(self, shop):
        visit = make_visit(shop)
        link = share(shop.ops, visit=str(visit.pk)).data
        with system_context():
            DocumentLink.unscoped.filter(pk=link["id"]).update(
                expires_at=timezone.now() - timedelta(minutes=1)
            )
        assert public(link["url"].rsplit("/", 1)[-1]).status_code == 404
        assert public("nope").status_code == 404

    def test_a_deleted_record_closes_its_link(self, shop):
        visit = make_visit(shop)
        token = share(shop.ops, visit=str(visit.pk)).data["url"].rsplit("/", 1)[-1]
        with system_context():
            MaintenanceVisit.unscoped.filter(pk=visit.pk).update(is_deleted=True)
        assert public(token).status_code == 404

    def test_exactly_one_record(self, shop):
        visit = make_visit(shop)
        fault = make_fault(shop)
        assert share(shop.ops).status_code == 400
        assert share(shop.ops, visit=str(visit.pk), fault=str(fault.pk)).status_code == 400

    def test_a_technician_shares_only_their_customers_records(self, shop):
        visit = make_visit(shop)
        response = share(shop.outsider, visit=str(visit.pk))
        assert response.status_code == 400
        link = share(shop.tech, visit=str(visit.pk)).data
        listed = api_for(shop.outsider).get(reverse("document-link-list")).data["results"]
        assert listed == []
        mine = api_for(shop.tech).get(reverse("document-link-list"), {"visit": str(visit.pk)})
        assert [row["id"] for row in mine.data["results"]] == [link["id"]]

    def test_the_accountant_reads_but_does_not_share(self, shop):
        visit = make_visit(shop)
        assert share(shop.accountant, visit=str(visit.pk)).status_code == 403
        assert api_for(shop.accountant).get(reverse("document-link-list")).status_code == 200

    def test_another_firms_record_cannot_be_shared(self, shop):
        other = Shop("E")
        visit = make_visit(other)
        assert share(shop.owner, visit=str(visit.pk)).status_code == 400

    def test_the_public_pdf_needs_a_live_link(self, shop):
        from rest_framework.test import APIClient

        assert APIClient().get(reverse("public-document-pdf", args=["nope"])).status_code == 404


class TestServiceReport:
    def test_the_report_shows_the_fault_escaped(self, shop):
        html = build_report_html(make_fault(shop))
        assert "R2D2X1" in html
        assert "Door &lt;stuck&gt;" in html
        assert "Roller replaced" in html
        assert shop.tech.full_name in html

    def test_the_report_route_is_scoped(self, shop):
        fault = make_fault(shop)
        url = reverse("fault-report-pdf", args=[fault.pk])
        # 200 with WeasyPrint, 503 without; never another firm's.
        assert api_for(shop.ops).get(url).status_code in (200, 503)
        assert api_for(Shop("G").owner).get(url).status_code == 404


class TestRating:
    def test_the_visit_carries_its_rating(self, shop):
        visit = make_visit(shop)
        url = reverse("maintenance-visit-detail", args=[visit.pk])
        client = api_for(shop.owner)
        response = client.patch(url, {"rating": 4, "rating_comment": "Quick"}, format="json")
        assert response.status_code == 200, response.data
        assert response.data["rating"] == 4
        assert client.patch(url, {"rating": 6}, format="json").status_code == 400
        with company_context(shop.company.id):
            visit.refresh_from_db()
            assert "4 / 5" in build_form_html(visit, {}, {})

    def test_the_database_refuses_a_rating_out_of_range(self, shop):
        visit = make_visit(shop)
        with system_context(), pytest.raises(IntegrityError), transaction.atomic():
            MaintenanceVisit.unscoped.filter(pk=visit.pk).update(rating=0)


class TestQrSvg:
    def test_staff_get_a_qr_as_svg(self, shop):
        response = api_for(shop.tech).post(
            reverse("print-qr"), {"text": "https://app.example/d/abc"}, format="json"
        )
        assert response.status_code == 200
        assert response.data["svg"].startswith("<svg")

    def test_nobody_else_does(self, shop):
        from rest_framework.test import APIClient

        response = APIClient().post(reverse("print-qr"), {"text": "x"}, format="json")
        assert response.status_code == 401
        too_long = api_for(shop.tech).post(reverse("print-qr"), {"text": "x" * 513}, format="json")
        assert too_long.status_code == 400
