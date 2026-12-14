"""F10: recording a check-in and judging it against the building."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.checkins.models import CheckIn, CheckInVerdict
from apps.elevators.models import Elevator
from apps.faults.models import Fault
from apps.maintenance.models import MaintenanceVisit
from apps.users.models import User
from core.error_codes import ErrorCode
from core.exceptions import Conflict

#: How far from the building still counts as there. A large estate's gate can
#: be 200 m from a block, and a phone indoors is often 50 m off.
RADIUS_M = 300
#: The most of the phone's own accuracy that is forgiven: a 2 km estimate
#: proves nothing either way.
ACCURACY_ALLOWANCE_M = 200
#: The raw position is kept this long.
RETENTION_DAYS = 90
EARTH_RADIUS_M = 6_371_000


def distance_m(lat1: Decimal, lon1: Decimal, lat2: Decimal, lon2: Decimal) -> int:
    """Great-circle distance (haversine), rounded to the metre."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2) - math.radians(lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * EARTH_RADIUS_M * math.asin(math.sqrt(a)))


def building_position(elevator: Elevator) -> tuple[Decimal, Decimal] | None:
    """The building's position, else its estate's."""
    building = elevator.building
    if building.latitude is not None and building.longitude is not None:
        return building.latitude, building.longitude
    estate = building.complex
    if estate is not None and estate.latitude is not None and estate.longitude is not None:
        return estate.latitude, estate.longitude
    return None


def judge(
    elevator: Elevator, latitude: Decimal, longitude: Decimal, accuracy_m: int
) -> tuple[int | None, str]:
    position = building_position(elevator)
    if position is None:
        return None, CheckInVerdict.UNKNOWN
    distance = distance_m(latitude, longitude, *position)
    allowed = RADIUS_M + min(accuracy_m, ACCURACY_ALLOWANCE_M)
    return distance, CheckInVerdict.ON_SITE if distance <= allowed else CheckInVerdict.AWAY


@transaction.atomic
def record(
    *,
    by: User,
    visit: MaintenanceVisit | None = None,
    fault: Fault | None = None,
    latitude: Decimal,
    longitude: Decimal,
    accuracy_m: int,
) -> CheckIn:
    subject = visit or fault
    assert subject is not None
    if CheckIn.objects.filter(visit=visit, fault=fault).exists():
        raise Conflict(ErrorCode.CHECK_IN_EXISTS)
    distance, verdict = judge(subject.elevator, latitude, longitude, accuracy_m)
    return CheckIn.objects.create(
        company_id=subject.company_id,
        user=by,
        elevator=subject.elevator,
        visit=visit,
        fault=fault,
        latitude=latitude,
        longitude=longitude,
        accuracy_m=accuracy_m,
        distance_m=distance,
        verdict=verdict,
        recorded_at=timezone.now(),
        created_by=by,
        updated_by=by,
    )


def forget_positions(now: datetime | None = None) -> int:
    """Wipe the raw positions older than RETENTION_DAYS. Every firm."""
    cutoff = (now or timezone.now()) - timedelta(days=RETENTION_DAYS)
    return CheckIn.objects.filter(recorded_at__lt=cutoff, latitude__isnull=False).update(
        latitude=None, longitude=None
    )
