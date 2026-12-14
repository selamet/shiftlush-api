"""A fault's A4 service report (F3), as a page and as a PDF.

Every Turkish word is in templates/faults/service_report.html. No prices: the
labour and parts amounts are the invoice's to show.
"""

from __future__ import annotations

from django.http import HttpResponse
from django.template.loader import render_to_string

from apps.billing.documents import PdfRenderingUnavailable
from apps.faults.models import Fault
from core.exceptions import ServiceUnavailable


def build_report_html(fault: Fault) -> str:
    elevator = fault.elevator
    building = elevator.building
    technician = fault.technician
    return render_to_string(
        "faults/service_report.html",
        {
            "fault": fault,
            "company": fault.company,
            "customer_name": building.customer.legal_name,
            "building_name": building.name,
            "lift_name": elevator.name,
            "technician_name": technician.full_name if technician else "",
        },
    )


def render_report_pdf(fault: Fault) -> bytes:
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as exc:  # pragma: no cover - depends on the environment
        raise PdfRenderingUnavailable(
            "WeasyPrint is not available. Install the 'pdf' dependency group and Pango."
        ) from exc
    return bytes(HTML(string=build_report_html(fault)).write_pdf())


def report_filename(fault: Fault) -> str:
    return f"ariza-servis-formu-{fault.reference}.pdf"


def report_pdf_response(fault: Fault) -> HttpResponse:
    """The PDF as a response; `503` where WeasyPrint is missing."""
    try:
        pdf = render_report_pdf(fault)
    except PdfRenderingUnavailable as exc:
        raise ServiceUnavailable() from exc
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{report_filename(fault)}"'
    return response
