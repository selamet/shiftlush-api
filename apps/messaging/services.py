"""Sending SMS (F7): automatic messages on events, a test, and bulk sends.

A message is written as a `queued` row inside the caller's transaction and
handed to the queue once it commits, so a rolled-back fault never texts
anybody and a slow provider never holds a request.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.messaging.data.templates import DEFAULTS
from apps.messaging.models import MessagingSettings, SmsEvent, SmsMessage, SmsStatus
from apps.messaging.providers import ProviderError, provider_for


def settings_for(company_id: Any) -> MessagingSettings:
    """The firm's settings, made on first ask."""
    found = MessagingSettings.unscoped.filter(company_id=company_id, is_deleted=False).first()
    if found is not None:
        return found
    return MessagingSettings.unscoped.create(company_id=company_id)


def mobile(value: str) -> str | None:
    """`905XXXXXXXXX` for a Turkish mobile number, else None."""
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("90") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    if len(digits) != 10 or not digits.startswith("5"):
        return None
    return f"90{digits}"


class _Keep(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render(template: str, values: dict[str, str]) -> str:
    return template.format_map(_Keep(values)).strip()


def template_for(account: MessagingSettings, event: str) -> str:
    return (account.templates or {}).get(event) or DEFAULTS[event]


def queue(
    *,
    company_id: Any,
    phone: str,
    text: str,
    event: str,
    subject: tuple[str, Any] | None = None,
    by: Any = None,
) -> SmsMessage:
    message = SmsMessage.unscoped.create(
        company_id=company_id,
        phone=phone,
        text=text,
        event=event,
        subject_type=subject[0] if subject else "",
        subject_id=subject[1] if subject else None,
        created_by=by,
        updated_by=by,
    )
    from apps.messaging.tasks import send_sms

    message_id = str(message.pk)
    transaction.on_commit(lambda: send_sms.enqueue(message_id))
    return message


def deliver(message_id: str) -> None:
    """Send one queued message. Run by the worker."""
    message = SmsMessage.unscoped.filter(pk=message_id, status=SmsStatus.QUEUED).first()
    if message is None:
        return
    account = settings_for(message.company_id)
    try:
        ref = provider_for(account).send(account, message.phone, message.text)
    except ProviderError as error:
        SmsMessage.unscoped.filter(pk=message.pk).update(
            status=SmsStatus.FAILED, error=str(error)[:300], updated_at=timezone.now()
        )
        return
    SmsMessage.unscoped.filter(pk=message.pk).update(
        status=SmsStatus.SENT,
        provider_ref=ref[:60],
        sent_at=timezone.now(),
        updated_at=timezone.now(),
    )


def _announce(
    event: str,
    *,
    company_id: Any,
    phones: Iterable[str],
    values: dict[str, str],
    subject: tuple[str, Any],
    by: Any = None,
) -> int:
    account = settings_for(company_id)
    if not account.is_on(event):
        return 0
    already = set(
        SmsMessage.unscoped.filter(
            company_id=company_id, event=event, subject_id=subject[1]
        ).values_list("phone", flat=True)
    )
    text = render(template_for(account, event), values)
    sent = 0
    for phone in dict.fromkeys(filter(None, (mobile(one) for one in phones))):
        if phone in already:
            continue
        queue(company_id=company_id, phone=phone, text=text, event=event, subject=subject, by=by)
        sent += 1
    return sent


def _place(record: Any) -> dict[str, str]:
    elevator = record.elevator
    return {
        "firma": record.company.display_name,
        "bina": elevator.building.name,
        "asansor": elevator.name or elevator.registration_number or "",
    }


def _link(record: Any, by: Any) -> str:
    from apps.sharing.services import public_url, share

    if by is None:
        return ""
    return public_url(share(record, by=by))


def announce_visit_done(visit: Any, *, by: Any) -> int:
    """The visit's form link to the customer's contacts who have a mobile."""
    account = settings_for(visit.company_id)
    if not account.is_on(SmsEvent.VISIT_DONE):
        return 0
    customer = visit.elevator.building.customer
    phones = [
        contact.phone for contact in customer.contacts.filter(is_deleted=False, is_primary=True)
    ]
    phones = phones or [customer.phone]
    values = {
        **_place(visit),
        "tarih": visit.visit_date.strftime("%d.%m.%Y"),
        "link": _link(visit, by),
    }
    return _announce(
        SmsEvent.VISIT_DONE,
        company_id=visit.company_id,
        phones=phones,
        values=values,
        subject=("maintenance_visit", visit.pk),
        by=by,
    )


def announce_fault(fault: Any, event: str, *, by: Any = None) -> int:
    """Received, assigned or resolved, to whoever reported the fault."""
    if not fault.reporter_phone:
        return 0
    account = settings_for(fault.company_id)
    if not account.is_on(event):
        return 0
    technician = fault.technician
    values = {
        **_place(fault),
        "no": fault.reference,
        "teknisyen": technician.full_name if technician is not None else "",
        "link": _link(fault, by) if event == SmsEvent.FAULT_RESOLVED else "",
    }
    return _announce(
        event,
        company_id=fault.company_id,
        phones=[fault.reporter_phone],
        values=values,
        subject=("fault", fault.pk),
        by=by,
    )


@dataclass
class BulkResult:
    queued: int
    no_phone: int
    no_consent: int


def recipients(customers: Iterable[Any], *, commercial: bool) -> tuple[list[str], int, int]:
    """A service message: the primary contact's mobile, else the customer's own.

    A commercial message goes to every contact who gave consent, primary or
    not; a customer's own number carries no recorded consent, so it is never
    used for one.
    """
    phones: dict[str, None] = {}
    no_phone = no_consent = 0
    for customer in customers:
        everyone = [one for one in customer.contacts.all() if not one.is_deleted]
        contacts = [one for one in everyone if one.is_primary]
        if commercial:
            consenting = [one for one in everyone if one.commercial_sms_consent]
            if not consenting:
                no_consent += 1
                continue
            numbers = [mobile(one.phone) for one in consenting]
        else:
            numbers = [mobile(one.phone) for one in contacts] or [mobile(customer.phone)]
        found = [one for one in numbers if one is not None]
        if not found:
            no_phone += 1
            continue
        phones.update(dict.fromkeys(found))
    return list(phones), no_phone, no_consent


def send_bulk(
    *,
    company_id: Any,
    customers: Iterable[Any],
    text: str,
    commercial: bool,
    by: Any,
    dry_run: bool,
) -> BulkResult:
    phones, no_phone, no_consent = recipients(customers, commercial=commercial)
    if commercial:
        # The opt-out line IYS asks of a commercial message, as the firm's
        # provider gave it to them. The view refuses a commercial send without.
        text = f"{text} {settings_for(company_id).opt_out_text}".strip()
    if not dry_run:
        event = SmsEvent.BULK_COMMERCIAL if commercial else SmsEvent.BULK_SERVICE
        for phone in phones:
            queue(company_id=company_id, phone=phone, text=text, event=event, by=by)
    return BulkResult(queued=len(phones), no_phone=no_phone, no_consent=no_consent)
