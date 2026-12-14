"""F7: SMS settings, automatic messages, bulk sends and the log.

docs/superpowers/specs/2026-12-14-f7-messaging-design.md.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.urls import reverse

from apps.customers.models import CustomerContact
from apps.faults import services as faults
from apps.messaging import providers, services
from apps.messaging.models import SmsMessage, SmsStatus
from core.context import company_context
from tests.test_document_links import make_fault, make_visit
from tests.test_faults import Shop, api_for


@pytest.fixture
def shop(db) -> Shop:
    providers.outbox.clear()
    return Shop("M")


def turn_on(shop: Shop, *events: str, **extra: Any) -> None:
    body = {
        "provider": "netgsm",
        "username": "8501234567",
        "password": "secret",
        "sender": "SHOPM",
        "events": [{"event": event, "enabled": True} for event in events],
        **extra,
    }
    response = api_for(shop.owner).patch(reverse("messaging-settings"), body, format="json")
    assert response.status_code == 200, response.data


def contact(shop: Shop, phone: str, *, consent: bool = False, primary: bool = True) -> None:
    with company_context(shop.company.id):
        CustomerContact.objects.create(
            company=shop.company,
            customer=shop.customer,
            full_name="Yonetici",
            phone=phone,
            is_primary=primary,
            commercial_sms_consent=consent,
        )


def messages(shop: Shop) -> list[SmsMessage]:
    with company_context(shop.company.id):
        return list(SmsMessage.objects.order_by("created_at"))


def test_every_event_is_off_until_the_firm_turns_it_on(shop):
    data = api_for(shop.owner).get(reverse("messaging-settings")).data
    assert data["provider"] == "none" and data["has_password"] is False
    assert {row["event"] for row in data["events"]} == {
        "visit_done",
        "fault_received",
        "fault_assigned",
        "fault_resolved",
    }
    assert not any(row["enabled"] for row in data["events"])
    contact(shop, "0555 111 22 33")
    with company_context(shop.company.id):
        assert services.announce_visit_done(make_visit(shop), by=shop.owner) == 0


def test_the_password_is_kept_and_never_shown(shop):
    turn_on(shop)
    client = api_for(shop.owner)
    data = client.get(reverse("messaging-settings")).data
    assert data["has_password"] is True and "password" not in data
    client.patch(reverse("messaging-settings"), {"sender": "NEW"}, format="json")
    with company_context(shop.company.id):
        assert services.settings_for(shop.company.id).password == "secret"


def test_a_done_visit_texts_the_primary_contact_with_the_form_link(
    shop, django_capture_on_commit_callbacks
):
    turn_on(shop, "visit_done")
    contact(shop, "0555 111 22 33")
    contact(shop, "0212 000 00 00", primary=False)  # not the primary contact
    with django_capture_on_commit_callbacks(execute=True), company_context(shop.company.id):
        assert services.announce_visit_done(make_visit(shop), by=shop.owner) == 1
    (sent,) = providers.outbox
    assert sent.phone == "905551112233" and sent.sender == "SHOPM"
    assert "/d/" in sent.text and shop.building.name in sent.text
    (row,) = messages(shop)
    assert row.status == SmsStatus.SENT and row.provider_ref


def test_the_fault_reporter_hears_assignment_once(shop, django_capture_on_commit_callbacks):
    turn_on(shop, "fault_assigned")
    with company_context(shop.company.id):
        fault = make_fault(shop)
        fault.reporter_phone = "+905559998877"
        fault.save()
        with django_capture_on_commit_callbacks(execute=True):
            faults.assign(fault, technician=shop.tech, by=shop.owner)
        assert services.announce_fault(fault, "fault_assigned", by=shop.owner) == 0
    (sent,) = providers.outbox
    assert sent.phone == "905559998877" and fault.reference in sent.text
    assert "Ali" in sent.text


def test_the_firm_wording_replaces_the_default(shop, django_capture_on_commit_callbacks):
    turn_on(shop, "fault_assigned")
    api_for(shop.owner).patch(
        reverse("messaging-settings"),
        {
            "events": [
                {"event": "fault_assigned", "template": "Yola cikti: {teknisyen} {bilinmeyen}"}
            ]
        },
        format="json",
    )
    with company_context(shop.company.id):
        fault = make_fault(shop)
        fault.reporter_phone = "05559998877"
        fault.save()
        with django_capture_on_commit_callbacks(execute=True):
            faults.assign(fault, technician=shop.tech, by=shop.owner)
    assert providers.outbox[0].text.startswith("Yola cikti: Ali")
    assert "{bilinmeyen}" in providers.outbox[0].text


def test_a_provider_refusal_is_logged_as_failed(shop, settings, monkeypatch):
    turn_on(shop)

    def refuse(self, account, phone, text):
        raise providers.ProviderError("Wrong username or password, or API access is off.")

    monkeypatch.setattr(providers.FakeProvider, "send", refuse)
    with company_context(shop.company.id):
        message = services.queue(
            company_id=shop.company.id, phone="905551112233", text="x", event="test"
        )
    services.deliver(str(message.pk))
    (row,) = messages(shop)
    assert row.status == SmsStatus.FAILED and "password" in row.error


def test_bulk_service_and_commercial_follow_consent(shop):
    turn_on(shop)
    contact(shop, "05551112233", consent=False)
    client = api_for(shop.owner)
    url = reverse("messaging-bulk")
    service = client.post(
        url, {"all_active": True, "text": "Su kesintisi", "dry_run": True}, format="json"
    )
    assert service.status_code == 200, service.data
    assert service.data["queued"] == 1

    refused = client.post(
        url, {"all_active": True, "text": "Kampanya", "commercial": True}, format="json"
    )
    assert refused.status_code == 400
    assert refused.data["error"]["code"] == "SMS_OPT_OUT_MISSING"

    client.patch(reverse("messaging-settings"), {"opt_out_text": "RET yaz 3757"}, format="json")
    none = client.post(
        url, {"all_active": True, "text": "Kampanya", "commercial": True}, format="json"
    )
    assert none.data["queued"] == 0 and none.data["no_consent"] >= 1

    contact(shop, "05554443322", consent=True, primary=False)
    some = client.post(
        url,
        {"customers": [str(shop.customer.id)], "text": "Kampanya", "commercial": True},
        format="json",
    )
    assert some.data["queued"] == 1
    (row,) = [one for one in messages(shop) if one.event == "bulk_commercial"]
    assert row.phone == "905554443322" and row.text.endswith("RET yaz 3757")


def test_only_the_owner_and_admin_change_and_send(shop):
    assert api_for(shop.ops).get(reverse("messaging-settings")).status_code == 200
    assert (
        api_for(shop.ops)
        .patch(reverse("messaging-settings"), {"sender": "X"}, format="json")
        .status_code
        == 403
    )
    assert api_for(shop.tech).get(reverse("sms-message-list")).status_code == 403
    assert (
        api_for(shop.accountant)
        .post(reverse("messaging-bulk"), {"all_active": True, "text": "x"}, format="json")
        .status_code
        == 403
    )


def test_a_test_message_needs_a_provider_and_a_mobile(shop):
    client = api_for(shop.owner)
    url = reverse("messaging-test")
    assert (
        client.post(url, {"phone": "05551112233"}, format="json").data["error"]["code"]
        == "SMS_NOT_SET_UP"
    )
    turn_on(shop)
    assert client.post(url, {"phone": "02120000000"}, format="json").status_code == 400
    assert client.post(url, {"phone": "05551112233"}, format="json").status_code == 201
    assert api_for(shop.owner).get(reverse("messaging-balance")).data == {
        "balance": "1000",
        "error": "",
    }


def test_the_log_is_the_firms_own(shop):
    other = Shop("N")
    with company_context(other.company.id):
        services.queue(
            company_id=other.company.id, phone="905551112233", text="theirs", event="test"
        )
    with company_context(shop.company.id):
        services.queue(company_id=shop.company.id, phone="905551112233", text="ours", event="test")
    rows = api_for(shop.owner).get(reverse("sms-message-list")).data["results"]
    assert [row["text"] for row in rows] == ["ours"]
