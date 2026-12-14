"""Talking to an SMS provider (F7).

`SMS_PROVIDER_OVERRIDE = "fake"` (tests, development) swaps every firm's
provider for an in-memory outbox, the way Django's locmem mail backend does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings

from apps.messaging.models import MessagingSettings, Provider


class ProviderError(Exception):
    """The provider refused or could not be reached. The message says which."""


@dataclass
class Sent:
    phone: str
    text: str
    sender: str


class SmsProvider(Protocol):
    def send(self, account: MessagingSettings, phone: str, text: str) -> str: ...

    def balance(self, account: MessagingSettings) -> str: ...


outbox: list[Sent] = []


class FakeProvider:
    def send(self, account: MessagingSettings, phone: str, text: str) -> str:
        outbox.append(Sent(phone=phone, text=text, sender=account.sender))
        return f"fake-{len(outbox)}"

    def balance(self, account: MessagingSettings) -> str:
        return "1000"


_NETGSM_ERRORS = {
    "20": "Message text or length rejected.",
    "30": "Wrong username or password, or API access is off.",
    "40": "The sender name is not approved.",
    "50": "The account cannot send to this number.",
    "51": "No IYS consent for a commercial message.",
    "70": "Missing or wrong parameters.",
    "80": "Sending limit exceeded.",
    "85": "Duplicate message limit exceeded.",
}


class NetgsmProvider:
    """Netgsm's HTTP API. Credentials go in the POST body, never the URL."""

    BASE = "https://api.netgsm.com.tr"

    def _post(self, path: str, fields: dict[str, str]) -> str:
        request = Request(  # noqa: S310 - a fixed https host
            f"{self.BASE}{path}",
            data=urlencode(fields).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=15) as response:  # noqa: S310 - fixed https host
                body: bytes = response.read()
                return body.decode("utf-8", errors="replace").strip()
        except (URLError, TimeoutError) as error:
            raise ProviderError("The provider could not be reached.") from error

    def send(self, account: MessagingSettings, phone: str, text: str) -> str:
        answer = self._post(
            "/sms/send/get",
            {
                "usercode": account.username,
                "password": account.password or "",
                "gsmno": phone,
                "message": text,
                "msgheader": account.sender,
                "dil": "TR",
            },
        )
        code, _, ref = answer.partition(" ")
        if code in ("00", "01", "02") and ref:
            return ref
        raise ProviderError(_NETGSM_ERRORS.get(code, f"Provider answered {answer[:40]!r}."))

    def balance(self, account: MessagingSettings) -> str:
        answer = self._post(
            "/balance/list/get",
            {"usercode": account.username, "password": account.password or "", "tip": "1"},
        )
        if re.fullmatch(r"\d+([.,]\d+)?", answer):
            return answer.replace(",", ".")
        code = answer.split(" ", 1)[0]
        raise ProviderError(_NETGSM_ERRORS.get(code, f"Provider answered {answer[:40]!r}."))


def provider_for(account: MessagingSettings) -> SmsProvider:
    if getattr(settings, "SMS_PROVIDER_OVERRIDE", "") == "fake":
        return FakeProvider()
    if account.provider == Provider.NETGSM:
        return NetgsmProvider()
    raise ProviderError("No SMS provider is set up.")
