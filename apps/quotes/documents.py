"""The quote as a signable A4 page."""

from __future__ import annotations

from django.template.loader import render_to_string

from apps.billing.documents import PdfRenderingUnavailable
from apps.quotes.models import RepairQuote
from core.scheduling import LOCAL_TZ


def build_html(quote: RepairQuote) -> str:
    """The page as HTML: asserted directly in the tests."""
    issued = quote.sent_at or quote.created_at
    return render_to_string(
        "quotes/repair_quote.html",
        {"quote": quote, "company": quote.company, "issued_on": issued.astimezone(LOCAL_TZ).date()},
    )


def render_pdf(quote: RepairQuote) -> bytes:
    try:
        from weasyprint import HTML
    except (ImportError, OSError) as exc:  # pragma: no cover - depends on the environment
        raise PdfRenderingUnavailable(
            "WeasyPrint is not available. Install the 'pdf' dependency group and Pango."
        ) from exc
    return bytes(HTML(string=build_html(quote)).write_pdf())
