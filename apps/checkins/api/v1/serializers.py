from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from apps.checkins.models import CheckIn
from apps.faults.models import Fault
from apps.maintenance.models import MaintenanceVisit


class CheckInSerializer(serializers.ModelSerializer[CheckIn]):
    user_name = serializers.CharField(source="user.full_name", read_only=True)
    elevator_name = serializers.CharField(source="elevator.name", read_only=True)
    building_name = serializers.CharField(source="elevator.building.name", read_only=True)

    class Meta:
        model = CheckIn
        fields = [
            "id",
            "user",
            "user_name",
            "elevator",
            "elevator_name",
            "building_name",
            "visit",
            "fault",
            "latitude",
            "longitude",
            "accuracy_m",
            "distance_m",
            "verdict",
            "recorded_at",
        ]
        read_only_fields = fields


class CheckInCreateSerializer(serializers.Serializer[Any]):
    visit = serializers.PrimaryKeyRelatedField(
        queryset=MaintenanceVisit.objects.none(), required=False, allow_null=True
    )
    fault = serializers.PrimaryKeyRelatedField(
        queryset=Fault.objects.none(), required=False, allow_null=True
    )
    latitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, min_value=Decimal("-90"), max_value=Decimal("90")
    )
    longitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, min_value=Decimal("-180"), max_value=Decimal("180")
    )
    accuracy_m = serializers.IntegerField(min_value=0, max_value=100_000)

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        # Resolved per request: the tenant manager reads the company in context.
        fields["visit"].queryset = MaintenanceVisit.objects.filter(is_deleted=False)  # type: ignore[attr-defined]
        fields["fault"].queryset = Fault.objects.filter(is_deleted=False)  # type: ignore[attr-defined]
        return fields

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if bool(attrs.get("visit")) == bool(attrs.get("fault")):
            raise serializers.ValidationError(
                {"visit": "Give either a visit or a fault, not both."}
            )
        return attrs

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Six decimals is about 10 cm; a phone sends more than it knows.
        if "data" in kwargs and isinstance(kwargs["data"], dict):
            data = dict(kwargs["data"])
            for key in ("latitude", "longitude"):
                if isinstance(data.get(key), float | int | str):
                    data[key] = str(round(Decimal(str(data[key])), 6))
            if isinstance(data.get("accuracy_m"), float):
                data["accuracy_m"] = round(data["accuracy_m"])
            kwargs["data"] = data
        super().__init__(*args, **kwargs)
