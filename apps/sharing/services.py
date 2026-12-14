"""Making, revoking and opening document links (F3)."""

from __future__ import annotations

import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.faults.models import Fault
from apps.maintenance.models import MaintenanceVisit
from apps.sharing.models import DocumentKind, DocumentLink
from apps.users.models import User
from core.error_codes import ErrorCode
from core.exceptions import Conflict

#: How long a link opens. Long enough for a building manager to file it,
#: short enough that a forwarded link does not live forever.
LINK_LIFETIME = timedelta(days=90)


def public_url(link: DocumentLink) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/d/{link.token}"


def share(record: MaintenanceVisit | Fault, *, by: User) -> DocumentLink:
    """The record's live link, or a new one. One live link per record."""
    now = timezone.now()
    if isinstance(record, MaintenanceVisit):
        kind, field = DocumentKind.VISIT, "visit"
    else:
        kind, field = DocumentKind.FAULT, "fault"
    with transaction.atomic():
        live = (
            DocumentLink.objects.select_for_update()
            .filter(**{field: record}, revoked_at__isnull=True, expires_at__gt=now)
            .first()
        )
        if live is not None:
            return live
        return DocumentLink.objects.create(
            company_id=record.company_id,
            kind=kind,
            customer_id=record.elevator.building.customer_id,
            token=secrets.token_urlsafe(24),
            expires_at=now + LINK_LIFETIME,
            created_by=by,
            updated_by=by,
            **{field: record},
        )


def revoke(link: DocumentLink, *, by: User) -> DocumentLink:
    if link.revoked_at is not None:
        raise Conflict(ErrorCode.LINK_ALREADY_REVOKED)
    link.revoked_at = timezone.now()
    link.updated_by = by
    link.save(update_fields=["revoked_at", "updated_by", "updated_at"])
    return link


def is_live(link: DocumentLink) -> bool:
    return link.revoked_at is None and link.expires_at > timezone.now()


def open_link(token: str) -> DocumentLink | None:
    """The link behind `token` if it still opens: not revoked, not expired, and
    its record still there. Read across firms: the token is the only key."""
    link = (
        DocumentLink.unscoped.select_related(
            "company",
            "visit__elevator__building__customer",
            "fault__elevator__building__customer",
        )
        .filter(
            token=token, revoked_at__isnull=True, expires_at__gt=timezone.now(), is_deleted=False
        )
        .first()
    )
    if link is None:
        return None
    record = link.visit if link.kind == DocumentKind.VISIT else link.fault
    if record is None or record.is_deleted:
        return None
    return link
