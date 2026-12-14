"""F8: the finance reports' query and response shapes."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.ledger.reports import BUCKETS

EXPORT = serializers.ChoiceField(
    choices=["json", "csv"], default="json", required=False, help_text="`csv` for the export."
)


class DayEndQuerySerializer(serializers.Serializer[Any]):
    date = serializers.DateField(required=False, help_text="Today when omitted.")
    export = EXPORT


class FlowLineSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField(allow_null=True)
    name = serializers.CharField()
    money_in = serializers.DecimalField(max_digits=16, decimal_places=2)
    money_out = serializers.DecimalField(max_digits=16, decimal_places=2)
    net = serializers.DecimalField(max_digits=16, decimal_places=2)


class DayEndSerializer(serializers.Serializer[Any]):
    date = serializers.DateField()
    currency = serializers.CharField()
    cash_accounts = FlowLineSerializer(many=True)
    users = FlowLineSerializer(many=True)
    money_in = serializers.DecimalField(max_digits=16, decimal_places=2)
    money_out = serializers.DecimalField(max_digits=16, decimal_places=2)
    net = serializers.DecimalField(max_digits=16, decimal_places=2)


class AgingQuerySerializer(serializers.Serializer[Any]):
    as_of = serializers.DateField(required=False, help_text="Today when omitted.")
    export = EXPORT


class AgingBucketsSerializer(serializers.Serializer[Any]):
    days_0_30 = serializers.DecimalField(max_digits=16, decimal_places=2)
    days_31_60 = serializers.DecimalField(max_digits=16, decimal_places=2)
    days_61_90 = serializers.DecimalField(max_digits=16, decimal_places=2)
    days_90_plus = serializers.DecimalField(max_digits=16, decimal_places=2)


assert [key for key, _, _ in BUCKETS] == list(AgingBucketsSerializer().fields)


class AgingRowSerializer(serializers.Serializer[Any]):
    account = serializers.UUIDField()
    name = serializers.CharField()
    currency = serializers.CharField()
    balance = serializers.DecimalField(max_digits=16, decimal_places=2)
    buckets = AgingBucketsSerializer()


class PeriodQuerySerializer(serializers.Serializer[Any]):
    start = serializers.DateField(required=False, help_text="The first of this month when omitted.")
    end = serializers.DateField(required=False, help_text="Today when omitted.")
    export = EXPORT

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs.get("start") and attrs.get("end") and attrs["start"] > attrs["end"]:
            raise serializers.ValidationError({"end": "Before the start."})
        return attrs


class StaffRowSerializer(serializers.Serializer[Any]):
    user = serializers.UUIDField(allow_null=True)
    name = serializers.CharField()
    currency = serializers.CharField()
    collected = serializers.DecimalField(max_digits=16, decimal_places=2)
    handed_over = serializers.DecimalField(max_digits=16, decimal_places=2)
    in_pocket = serializers.DecimalField(max_digits=16, decimal_places=2)


class MatrixQuerySerializer(serializers.Serializer[Any]):
    year = serializers.IntegerField(
        min_value=2000, max_value=2100, required=False, help_text="This year when omitted."
    )
    export = EXPORT


class MatrixRowSerializer(serializers.Serializer[Any]):
    elevator = serializers.UUIDField()
    elevator_name = serializers.CharField()
    building_name = serializers.CharField()
    customer_name = serializers.CharField()
    months = serializers.DictField(
        child=serializers.ChoiceField(choices=["done", "missed", "planned", "cancelled"]),
        help_text='By "YYYY-MM"; a month with no plan is absent.',
    )
