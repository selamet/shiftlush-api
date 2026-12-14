"""Give a firm its support channel link (F13), or take it away.

    manage.py set_support_channel <company-id> https://chat.whatsapp.com/...
    manage.py set_support_channel <company-id> ""

The firm cannot edit it: it is the channel we run for them.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import URLValidator

from apps.companies.models import Company


class Command(BaseCommand):
    help = "Set or clear a company's support channel link."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("company")
        parser.add_argument("url")

    def handle(self, *args: Any, **options: Any) -> None:
        url = options["url"].strip()
        if url:
            try:
                URLValidator(schemes=["https"])(url)
            except ValidationError as error:
                raise CommandError("Not an https link.") from error
        updated = Company.objects.filter(pk=options["company"]).update(support_channel_url=url)
        if not updated:
            raise CommandError("No such company.")
        self.stdout.write("Cleared." if not url else "Set.")
