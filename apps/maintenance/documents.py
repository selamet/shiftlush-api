"""The A4 maintenance form of a visit, as a page and as a PDF.

The page is one template (templates/maintenance/visit_form.html) over what the
visit recorded: the answers carry their own copy of the question and its
section, so editing or archiving the firm's template never rewrites a past
form. Every Turkish word is in the template. The header prints the company the
visit belongs to, from the company record.
"""

from __future__ import annotations

import base64
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from django.http import HttpResponse
from django.template.loader import render_to_string

from apps.attachments.models import Attachment, AttachmentCategory, ObjectType
from apps.billing.documents import PdfRenderingUnavailable
from apps.maintenance.models import MaintenanceVisit, SignatureStatus
from core import storage
from core.exceptions import ServiceUnavailable

__all__ = [
    "PdfRenderingUnavailable",
    "build_form_html",
    "fetch_form_images",
    "form_filename",
    "form_pdf_response",
    "render_form_pdf",
]

logger = logging.getLogger(__name__)

ELECTRIC_DRIVES = frozenset({"geared_electric", "gearless_electric"})


@dataclass
class FormSection:
    name: str
    rows: list[Any] = field(default_factory=list)


def _sections(visit: MaintenanceVisit) -> list[FormSection]:
    """The visit's answers grouped by the section each was answered under, in form order."""
    items = sorted(visit.items.all(), key=lambda row: (row.order, str(row.pk)))
    sections: dict[str, FormSection] = {}
    for row in items:
        sections.setdefault(row.section, FormSection(row.section)).rows.append(row)
    return list(sections.values())


def _address(company: Any) -> str:
    parts = [f"{company.street} {company.building_number}".strip(), company.unit_number]
    neighborhood = company.neighborhood
    if neighborhood is not None:
        district = neighborhood.district
        parts += [neighborhood.name, f"{district.name}/{district.province.name}"]
    return ", ".join(part for part in parts if part)


def _signature_ids(visit: MaintenanceVisit) -> dict[str, str]:
    found: dict[str, str] = {}
    for attachment in Attachment.unscoped.filter(
        company_id=visit.company_id,
        object_type=ObjectType.MAINTENANCE_VISIT,
        object_id=visit.pk,
        category__in=[AttachmentCategory.SIGNATURE, AttachmentCategory.TECHNICIAN_SIGNATURE],
        is_deleted=False,
    ).order_by("created_at"):
        found[attachment.category] = str(attachment.pk)
    return found


def build_form_html(
    visit: MaintenanceVisit,
    images: Mapping[str, str] | None = None,
    signatures: Mapping[str, str] | None = None,
) -> str:
    """The form's page. `images` maps an attachment id to a `data:` URI."""
    company = visit.company
    elevator = visit.elevator
    building = elevator.building
    if signatures is None:
        signatures = _signature_ids(visit)
    technician = visit.technician
    context = {
        "visit": visit,
        "company": company,
        "company_address": _address(company),
        "customer_name": building.customer.legal_name,
        "building_name": building.name,
        "lift_name": elevator.name,
        "technician_name": technician.full_name if technician else "",
        "electric": visit.drive_type in ELECTRIC_DRIVES,
        "hydraulic": visit.drive_type == "hydraulic",
        "sections": _sections(visit),
        "signed": visit.signature_status == SignatureStatus.SIGNED,
        "building_signature_id": signatures.get(AttachmentCategory.SIGNATURE, ""),
        "technician_signature_id": signatures.get(AttachmentCategory.TECHNICIAN_SIGNATURE, ""),
        "images": images or {},
    }
    return render_to_string("maintenance/visit_form.html", context)


def fetch_form_images(
    visit: MaintenanceVisit, signatures: Mapping[str, str] | None = None
) -> dict[str, str]:
    """The logo and both signatures as `data:` URIs, by attachment id.

    One that cannot be read is left out and logged: the form then shows the name
    alone and is still made.
    """
    wanted = set((signatures if signatures is not None else _signature_ids(visit)).values())
    if visit.company.logo_id:
        wanted.add(str(visit.company.logo_id))
    images: dict[str, str] = {}
    for attachment in Attachment.unscoped.filter(pk__in=wanted):
        try:
            body, content_type = storage.fetch(attachment.storage_backend, attachment.storage_key)
        except (storage.ObjectNotFound, ClientError, BotoCoreError, OSError):
            logger.warning("form image %s could not be read", attachment.pk, exc_info=True)
            continue
        encoded = base64.b64encode(body).decode("ascii")
        images[str(attachment.pk)] = f"data:{content_type or 'image/png'};base64,{encoded}"
    return images


def render_form_pdf(visit: MaintenanceVisit) -> bytes:
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as exc:  # pragma: no cover - depends on the environment
        raise PdfRenderingUnavailable(
            "WeasyPrint is not available. Install the 'pdf' dependency group and Pango."
        ) from exc
    signatures = _signature_ids(visit)
    html = build_form_html(visit, fetch_form_images(visit, signatures), signatures)
    return bytes(HTML(string=html).write_pdf())


def form_filename(visit: MaintenanceVisit) -> str:
    """ASCII, for a header: the lift's registration number (or the visit's id) and the date."""
    registration = re.sub(r"[^A-Za-z0-9_-]+", "", visit.elevator.registration_number)
    return f"bakim-foyu-{registration or visit.pk}-{visit.visit_date.isoformat()}.pdf"


def form_pdf_response(visit: MaintenanceVisit) -> HttpResponse:
    """The PDF as a response; `503` (via the caller's handler) where WeasyPrint is missing."""
    try:
        pdf = render_form_pdf(visit)
    except PdfRenderingUnavailable as exc:
        raise ServiceUnavailable() from exc
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{form_filename(visit)}"'
    return response
