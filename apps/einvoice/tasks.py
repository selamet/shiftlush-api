"""F9: follow every e-invoice GIB has not answered yet, daily (core/scheduling.py)."""

from __future__ import annotations

import logging

from django.tasks import task

from apps.einvoice import services
from apps.einvoice.models import EInvoice, EInvoiceStatus
from core.context import company_context, system_context

logger = logging.getLogger(__name__)


@task
def refresh_e_invoices() -> int:
    with system_context():
        pending = list(
            EInvoice.objects.filter(is_deleted=False, status=EInvoiceStatus.SENT).values_list(
                "pk", "company_id"
            )
        )
    changed = 0
    for pk, company_id in pending:
        with company_context(company_id):
            einvoice = EInvoice.objects.get(pk=pk)
            try:
                if services.refresh(einvoice).status != EInvoiceStatus.SENT:
                    changed += 1
            except Exception:
                logger.exception("e-invoice %s could not be refreshed", einvoice.number)
    return changed
