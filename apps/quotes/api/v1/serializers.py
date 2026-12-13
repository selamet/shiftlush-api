from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from apps.elevators.models import Elevator
from apps.inspections.models import NonConformity
from apps.quotes.models import RepairQuote


class StrictMixin:
    """Rejects a field the client sent that this serializer does not declare.

    Copied rather than imported, as in every other app (see
    apps/maintenance/api/v1/serializers.py).
    """

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        unknown = set(getattr(self, "initial_data", {})) - set(self.fields)  # type: ignore[attr-defined]
        if unknown:
            raise serializers.ValidationError(dict.fromkeys(sorted(unknown), "unexpected field"))
        validated: dict[str, Any] = super().validate(attrs)  # type: ignore[misc]
        return validated


MONEY: dict[str, Any] = {"max_digits": 14, "decimal_places": 2, "read_only": True}


class RepairQuoteReadSerializer(serializers.ModelSerializer[RepairQuote]):
    customer_name = serializers.CharField(source="customer.legal_name", read_only=True)
    elevator_name = serializers.SerializerMethodField()
    building_name = serializers.CharField(source="elevator.building.name", read_only=True)
    subtotal = serializers.DecimalField(**MONEY)
    vat_amount = serializers.DecimalField(**MONEY)
    total = serializers.DecimalField(**MONEY)
    fault_reference = serializers.CharField(
        source="fault.reference", read_only=True, allow_null=True, default=None
    )

    class Meta:
        model = RepairQuote
        fields = [
            "id",
            "number",
            "status",
            "customer",
            "customer_name",
            "elevator",
            "elevator_name",
            "building_name",
            "nonconformity",
            "description",
            "labour_amount",
            "parts_amount",
            "vat_rate",
            "currency",
            "subtotal",
            "vat_amount",
            "total",
            "valid_until",
            "sent_at",
            "decided_at",
            "decided_via",
            "decided_by_name",
            "reject_reason",
            "fault",
            "fault_reference",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_elevator_name(self, quote: RepairQuote) -> str:
        return quote.elevator.name or quote.elevator.registration_number


class RepairQuoteWriteSerializer(StrictMixin, serializers.ModelSerializer[RepairQuote]):
    """A draft's terms. One of `elevator` or `nonconformity` on create."""

    elevator = serializers.PrimaryKeyRelatedField(
        queryset=Elevator.objects.none(), required=False, allow_null=True
    )
    nonconformity = serializers.PrimaryKeyRelatedField(
        queryset=NonConformity.objects.none(), required=False, allow_null=True
    )
    description = serializers.CharField(required=False, allow_blank=True, max_length=4000)
    labour_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0"), required=False
    )
    parts_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0"), required=False
    )

    class Meta:
        model = RepairQuote
        fields = [
            "elevator",
            "nonconformity",
            "description",
            "labour_amount",
            "parts_amount",
            "vat_rate",
            "valid_until",
            "notes",
        ]

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        # Scoped when the request runs, not at import: the firm's own rows.
        fields["elevator"].queryset = Elevator.objects.all()  # type: ignore[attr-defined]
        fields["nonconformity"].queryset = NonConformity.objects.select_related(  # type: ignore[attr-defined]
            "inspection__elevator__building"
        )
        if self.instance is not None:
            # Which lift a quote is for is settled when it is created.
            fields.pop("elevator")
            fields.pop("nonconformity")
        return fields

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = super().validate(attrs)
        if self.instance is None:
            if attrs.get("elevator") is None and attrs.get("nonconformity") is None:
                raise serializers.ValidationError(
                    {"elevator": serializers.ErrorDetail("Required.", code="required")}
                )
            if attrs.get("nonconformity") is None and not attrs.get("description", "").strip():
                raise serializers.ValidationError(
                    {"description": serializers.ErrorDetail("Required.", code="required")}
                )
        return attrs


class DecisionSerializer(serializers.Serializer[Any]):
    """The office recording the customer's answer, from a signed PDF."""

    decided_by_name = serializers.CharField(max_length=200)
    reason = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class PortalDecisionSerializer(serializers.Serializer[Any]):
    reason = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)


class PortalRepairQuoteSerializer(serializers.ModelSerializer[RepairQuote]):
    """What the customer reads: the offer and its state, none of the firm's
    notes or the work it opened."""

    elevator_name = serializers.SerializerMethodField()
    building_name = serializers.CharField(source="elevator.building.name", read_only=True)
    subtotal = serializers.DecimalField(**MONEY)
    vat_amount = serializers.DecimalField(**MONEY)
    total = serializers.DecimalField(**MONEY)

    class Meta:
        model = RepairQuote
        fields = [
            "id",
            "number",
            "status",
            "elevator",
            "elevator_name",
            "building_name",
            "description",
            "labour_amount",
            "parts_amount",
            "vat_rate",
            "currency",
            "subtotal",
            "vat_amount",
            "total",
            "valid_until",
            "sent_at",
            "decided_at",
            "decided_via",
        ]
        read_only_fields = fields

    def get_elevator_name(self, quote: RepairQuote) -> str:
        return quote.elevator.name or quote.elevator.registration_number
