"""F10: location check-in for visits and fault arrivals.

docs/superpowers/specs/2026-12-14-f10-location-check-in-design.md.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.checkins import services
from apps.checkins.models import CheckIn
from apps.checkins.tasks import forget_check_in_positions
from apps.maintenance.models import MaintenanceVisit, VisitStatus
from core.context import company_context
from tests.test_faults import TODAY, Shop, api_for

#: The building, in Kadikoy.
HOME = (Decimal("40.990000"), Decimal("29.030000"))


@pytest.fixture
def shop(db) -> Shop:
    shop = Shop("K")
    with company_context(shop.company.id):
        shop.building.latitude, shop.building.longitude = HOME
        shop.building.save()
    return shop


def check_in(shop: Shop, user, *, lat, lon, accuracy=20, **subject):
    return api_for(user).post(
        reverse("check-in-list"),
        {"latitude": lat, "longitude": lon, "accuracy_m": accuracy, **subject},
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )


def assigned(shop: Shop) -> str:
    fault_id = shop.report()["id"]
    shop.act(fault_id, "assign", technician=str(shop.tech.id))
    shop.act(fault_id, "arrive", by=shop.tech)
    return str(fault_id)


def visit(shop: Shop) -> MaintenanceVisit:
    with company_context(shop.company.id):
        return MaintenanceVisit.objects.create(
            company=shop.company,
            elevator=shop.elevator,
            contract=shop.contract,
            technician=shop.tech,
            visit_date=TODAY,
            status=VisitStatus.COMPLETED,
        )


def test_the_distance_is_measured_on_the_globe():
    # One thousandth of a degree of latitude is about 111 metres.
    assert services.distance_m(*HOME, HOME[0] + Decimal("0.001"), HOME[1]) == 111


def test_arriving_at_the_building_is_on_site(shop):
    response = check_in(shop, shop.tech, lat="40.990900", lon="29.030000", fault=assigned(shop))
    assert response.status_code == 201, response.data
    assert response.data["verdict"] == "on_site" and response.data["distance_m"] == 100


def test_two_kilometres_off_is_away(shop):
    response = check_in(shop, shop.tech, lat="41.008000", lon="29.030000", fault=assigned(shop))
    assert response.data["verdict"] == "away" and response.data["distance_m"] > 1900


def test_a_poor_fix_is_forgiven_only_so_far(shop):
    # 450 m off: away with a sharp fix, on site with a 200 m one.
    lat = str(HOME[0] + Decimal("0.004050"))
    sharp = services.judge(shop.elevator, Decimal(lat), HOME[1], 10)
    loose = services.judge(shop.elevator, Decimal(lat), HOME[1], 5000)
    assert sharp[1] == "away" and loose[1] == "on_site"


def test_a_building_without_a_position_is_unknown(shop):
    with company_context(shop.company.id):
        shop.building.latitude = shop.building.longitude = None
        shop.building.save()
    response = check_in(shop, shop.tech, lat="41.0", lon="29.0", fault=assigned(shop))
    assert response.data["verdict"] == "unknown" and response.data["distance_m"] is None


def test_a_visit_checks_in_too_and_only_once(shop):
    record = visit(shop)
    first = check_in(shop, shop.tech, lat="40.99", lon="29.03", visit=str(record.pk))
    assert first.status_code == 201
    again = check_in(shop, shop.tech, lat="40.99", lon="29.03", visit=str(record.pk))
    assert again.status_code == 409
    assert again.data["error"]["code"] == "CHECK_IN_EXISTS"


def test_only_the_technician_of_the_work_checks_in(shop):
    fault = assigned(shop)
    assert check_in(shop, shop.tech2, lat="40.99", lon="29.03", fault=fault).status_code == 403
    assert check_in(shop, shop.owner, lat="40.99", lon="29.03", fault=fault).status_code == 403


def test_a_visit_or_a_fault_not_both(shop):
    response = check_in(
        shop, shop.tech, lat="40.99", lon="29.03", fault=assigned(shop), visit=str(visit(shop).pk)
    )
    assert response.status_code == 400


def test_the_office_sees_everyone_and_a_technician_their_own(shop):
    check_in(shop, shop.tech, lat="41.1", lon="29.03", fault=assigned(shop))
    office = api_for(shop.ops).get(reverse("check-in-list"), {"verdict": "away"}).data
    assert office["pagination"]["total"] == 1
    assert office["results"][0]["user_name"]
    assert api_for(shop.tech2).get(reverse("check-in-list")).data["pagination"]["total"] == 0
    assert api_for(shop.accountant).get(reverse("check-in-list")).status_code == 403


def test_raw_positions_are_forgotten_after_the_window(shop):
    check_in(shop, shop.tech, lat="40.99", lon="29.03", fault=assigned(shop))
    with company_context(shop.company.id):
        CheckIn.objects.update(
            recorded_at=timezone.now() - timedelta(days=services.RETENTION_DAYS + 1)
        )
    assert forget_check_in_positions.call() == 1
    with company_context(shop.company.id):
        row = CheckIn.objects.get()
        assert row.latitude is None and row.longitude is None
        assert row.verdict == "on_site" and row.distance_m is not None
