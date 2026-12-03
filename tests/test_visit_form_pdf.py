"""The A4 form of a visit (GH-169): its page, its PDF and who may fetch it."""

from __future__ import annotations

import io
from datetime import time
from html import escape
from typing import Any

import pytest
from django.urls import reverse

from apps.elevators.models import Elevator
from apps.maintenance.documents import build_form_html, form_filename, render_form_pdf
from apps.maintenance.models import (
    ChecklistPeriod,
    ChecklistResult,
    ChecklistTemplateItem,
    MaintenanceVisit,
    MaintenanceVisitItem,
    SignatureStatus,
)
from apps.maintenance.templates import cumulative_items
from apps.reports.documents import PdfRenderingUnavailable
from core.context import company_context
from tests import test_portal
from tests.test_faults import api_for
from tests.test_portal import portal_for

world = test_portal.world


def answered(site: Any) -> MaintenanceVisit:
    """The site's visit, on the firm's form: two sections, three answers, both signers."""
    visit = site.visit
    company = site.shop.company
    with company_context(company.id):
        MaintenanceVisitItem.objects.filter(visit=visit).delete()
        rows = [
            ("Kabin ici fan", "Aylik bakim", 1, ChecklistResult.OK, ""),
            (
                "Kabin ici stop butonu",
                "Aylik bakim",
                2,
                ChecklistResult.ATTENTION_NEEDED,
                "Takildi",
            ),
            ("Tasiyici halatlar", "6 aylik bakim", 3, ChecklistResult.NOT_APPLICABLE, ""),
        ]
        keys = ("brake_system", "hoisting_ropes", "landing_doors")
        for key, (label, section, order, result, note) in zip(keys, rows, strict=True):
            MaintenanceVisitItem.objects.create(
                company=company,
                visit=visit,
                item=key,
                label=label,
                section=section,
                order=order,
                result=result,
                note=note,
            )
        visit.period_name = "6 Aylik"
        visit.started_at = time(9, 5)
        visit.finished_at = time(10, 40)
        visit.risk_notes = "Kuyu dibi islak"
        visit.drive_type = "hydraulic"
        visit.serial_number = "SN-42"
        visit.signature_status = SignatureStatus.SIGNED
        visit.signer_name = "Ayse Yilmaz"
        visit.signer_role = "manager"
        visit.technician_signature_status = "signed"
        visit.save()
        return MaintenanceVisit.objects.get(pk=visit.pk)


def page(visit: MaintenanceVisit) -> str:
    with company_context(visit.company_id):
        return build_form_html(MaintenanceVisit.objects.get(pk=visit.pk))


class TestThePage:
    def test_form_html_lists_every_answer_with_its_mark(self, world):
        html = page(answered(world["ours"]))
        for text in ("Kabin ici fan", "Kabin ici stop butonu", "Tasiyici halatlar", "Takildi"):
            assert text in html
        assert 'data-mark="ok"' in html
        assert 'data-mark="attention_needed"' in html
        assert 'data-mark="not_applicable"' in html
        assert html.count('<tr class="row') == 3
        assert "Aylik bakim" in html
        assert "6 aylik bakim" in html

    def test_form_html_prints_the_company_and_the_visit_header(self, world):
        html = page(answered(world["ours"]))
        assert "Shop " in html  # the company's display name
        assert "SN-42" in html
        assert "09:05" in html
        assert "10:40" in html
        assert "Kuyu dibi islak" in html
        assert "Kapi kilidi" in html

    def test_form_html_prints_both_signers(self, world):
        html = page(answered(world["ours"]))
        assert "Bakım yapan yetkili" in html
        assert "Tesis sahibi/yetkili" in html
        assert "Ali" in html  # the technician
        assert "Ayse Yilmaz" in html
        assert "Yönetici" in html

    def test_a_reason_is_printed_where_nobody_signed(self, world):
        visit = answered(world["ours"])
        MaintenanceVisit.unscoped.filter(pk=visit.pk).update(
            signature_status=SignatureStatus.DECLINED, signer_name="", signer_role=""
        )
        html = page(visit)
        assert "İmzalamayı reddetti" in html

    def test_legacy_visit_renders_under_one_section(self, world):
        site = world["ours"]  # one legacy row, the legacy section, no period
        html = page(site.visit)
        assert "Fren sistemi" in html
        assert html.count('class="section"') == 1
        assert html.index("Bakım</h3>") < html.index("Fren sistemi")

    def test_record_text_is_escaped(self, world):
        visit = answered(world["ours"])
        MaintenanceVisit.unscoped.filter(pk=visit.pk).update(risk_notes="<script>x</script>")
        html = page(visit)
        assert "<script>x" not in html
        assert "&lt;script&gt;" in html

    def test_pdf_unchanged_after_template_edit(self, world):
        visit = answered(world["ours"])
        company = visit.company
        with company_context(company.id):
            template_item = ChecklistTemplateItem.objects.first()
            assert template_item is not None
            MaintenanceVisitItem.objects.filter(visit=visit, order=1).update(
                item="", template_item=template_item, label="Kabin ici fan"
            )
        before = page(visit)
        with company_context(company.id):
            ChecklistTemplateItem.objects.filter(pk=template_item.pk).update(label="Renamed")
        assert page(visit) == before
        assert "Renamed" not in before


def twelve_monthly(site: Any) -> tuple[MaintenanceVisit, list[str]]:
    """The site's visit on the firm's seeded form: every item of the 12 month period, answered."""
    visit = answered(site)
    company = site.shop.company
    with company_context(company.id):
        MaintenanceVisitItem.objects.filter(visit=visit).delete()
        period = ChecklistPeriod.objects.order_by("-months").first()
        assert period is not None
        items = list(cumulative_items(period))
        labels = []
        for number, item in enumerate(items):
            attention = number % 17 == 0
            MaintenanceVisitItem.objects.create(
                company=company,
                visit=visit,
                template_item=item,
                label=item.label,
                section=item.period.name,
                order=number,
                result=(
                    ChecklistResult.ATTENTION_NEEDED
                    if attention
                    else ChecklistResult.NOT_APPLICABLE
                    if number % 11 == 0
                    else ChecklistResult.OK
                ),
                note="uzun not " * 30 if attention else "",
            )
            labels.append(item.label)
        MaintenanceVisit.objects.filter(pk=visit.pk).update(
            period_name=period.name,
            risk_notes="risk " * 200,
            parts_replaced="parca " * 120,
            work_notes="not " * 300,
        )
        return MaintenanceVisit.objects.get(pk=visit.pk), labels


class TestTheFullForm:
    def test_twelve_monthly_html_lists_all_66_answers(self, world):
        visit, labels = twelve_monthly(world["ours"])
        assert len(labels) == 66
        html = page(visit)
        for label in labels:
            assert escape(label) in html
        assert html.count('<tr class="row') == 66
        assert "Bakım türü" in html

    def test_the_period_is_its_own_header_field(self, world):
        visit, _ = twelve_monthly(world["ours"])
        html = page(visit)
        assert '<td class="accent">Bakım türü</td><td class="line">12' in html
        legacy = page(world["neighbour"].visit)
        assert "Bakım türü" not in legacy

    def test_twelve_monthly_visit_with_long_notes_renders_pdf(self, world):
        pytest.importorskip("weasyprint")
        visit, _ = twelve_monthly(world["ours"])
        with company_context(visit.company_id):
            try:
                pdf = render_form_pdf(visit)
            except PdfRenderingUnavailable:
                pytest.skip("WeasyPrint cannot load its system libraries here")
        assert pdf.startswith(b"%PDF")
        pypdf = pytest.importorskip("pypdf")
        assert len(pypdf.PdfReader(io.BytesIO(pdf)).pages) <= 3

    def test_the_filename_is_ascii_for_a_turkish_registration_number(self, world):
        visit = world["ours"].visit
        Elevator.unscoped.filter(pk=visit.elevator_id).update(registration_number="İST-Ş 12")
        fresh = MaintenanceVisit.unscoped.select_related("elevator").get(pk=visit.pk)
        name = form_filename(fresh)
        assert name.isascii()
        assert name.startswith("bakim-foyu-ST-12-")


def form_url(visit: MaintenanceVisit) -> str:
    return reverse("maintenance-visit-form-pdf", args=[visit.pk])


@pytest.fixture
def fake_pdf(monkeypatch):
    monkeypatch.setattr("apps.maintenance.documents.render_form_pdf", lambda visit: b"%PDF-fake")


class TestWhoReadsIt:
    def test_the_office_reads_the_pdf(self, world, fake_pdf):
        site = world["ours"]
        response = api_for(site.shop.owner).get(form_url(site.visit))
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        disposition = response["Content-Disposition"]
        assert disposition.startswith('inline; filename="bakim-foyu-')
        assert disposition.endswith(f'-{site.visit.visit_date.isoformat()}.pdf"')
        assert disposition.isascii()

    def test_another_firms_visit_pdf_is_404(self, world, fake_pdf):
        response = api_for(world["stranger"].shop.owner).get(form_url(world["ours"].visit))
        assert response.status_code == 404

    def test_technician_reads_own_visit_pdf(self, world, fake_pdf):
        site = world["ours"]
        response = api_for(site.shop.tech).get(form_url(site.visit))
        assert response.status_code == 200

    def test_a_technician_not_assigned_to_the_customer_gets_404(self, world, fake_pdf):
        site = world["ours"]
        response = api_for(site.shop.outsider).get(form_url(site.visit))
        assert response.status_code == 404

    def test_portal_user_reads_only_own_customers_pdf(self, world, fake_pdf):
        ours, neighbour = world["ours"], world["neighbour"]
        client = portal_for(ours.account)
        url = reverse("portal-visit-form-pdf", args=[ours.visit.pk])
        assert client.get(url).status_code == 200
        other = reverse("portal-visit-form-pdf", args=[neighbour.visit.pk])
        assert client.get(other).status_code == 404
        stranger = reverse("portal-visit-form-pdf", args=[world["stranger"].visit.pk])
        assert client.get(stranger).status_code == 404

    def test_a_missing_renderer_is_503(self, world, monkeypatch):
        def unavailable(visit: Any) -> bytes:
            raise PdfRenderingUnavailable("no weasyprint")

        monkeypatch.setattr("apps.maintenance.documents.render_form_pdf", unavailable)
        site = world["ours"]
        response = api_for(site.shop.owner).get(form_url(site.visit))
        assert response.status_code == 503
