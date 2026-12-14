"""F4: stock serializers."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from rest_framework import serializers

from apps.faults.models import Fault
from apps.ledger.models import Account, AccountKind
from apps.maintenance.models import MaintenanceVisit
from apps.stock.models import (
    Part,
    PartUsage,
    Purchase,
    PurchaseLine,
    StockLevel,
    StockMovement,
    Store,
    StoreKind,
)
from apps.users.models import User


class StrictMixin:
    """Rejects a field the client sent that this serializer does not declare.

    Copied rather than imported, as in every other app.
    """

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        unknown = set(getattr(self, "initial_data", {})) - set(self.fields)  # type: ignore[attr-defined]
        if unknown:
            raise serializers.ValidationError(dict.fromkeys(sorted(unknown), "unexpected field"))
        validated: dict[str, Any] = super().validate(attrs)  # type: ignore[misc]
        return validated


def _scope(fields: dict[str, Any], name: str, queryset: Any) -> None:
    cast(serializers.PrimaryKeyRelatedField[Any], fields[name]).queryset = queryset


def _related(model: type[Any], help_text: str, **kwargs: Any) -> Any:
    return serializers.PrimaryKeyRelatedField(
        queryset=model.objects.none(), help_text=help_text, **kwargs
    )


class PartSerializer(StrictMixin, serializers.ModelSerializer[Part]):
    on_hand = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        read_only=True,
        help_text="Across every store.",
        required=False,
    )

    class Meta:
        model = Part
        fields = [
            "id",
            "code",
            "name",
            "unit",
            "sale_price",
            "cost_price",
            "vat_rate",
            "critical_level",
            "is_active",
            "notes",
            "on_hand",
            "created_at",
        ]
        read_only_fields = ["id", "on_hand", "created_at"]

    def validate_code(self, value: str) -> str:
        code = value.strip()
        taken = Part.objects.filter(code__iexact=code, is_deleted=False)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError("A part already has this code.", code="unique")
        return code

    def validate_vat_rate(self, value: Decimal) -> Decimal:
        if not Decimal("0") <= value <= Decimal("100"):
            raise serializers.ValidationError("Between 0 and 100.")
        return value


class StoreSerializer(serializers.ModelSerializer[Store]):
    technician_name = serializers.SerializerMethodField()

    class Meta:
        model = Store
        fields = ["id", "kind", "name", "technician", "technician_name", "is_active"]
        read_only_fields = ["id", "kind", "technician", "technician_name"]

    def get_technician_name(self, store: Store) -> str | None:
        if store.technician is None:
            return None
        return store.technician.full_name or store.technician.email


class VanCreateSerializer(StrictMixin, serializers.Serializer[Any]):
    technician = _related(User, "Whose van.")
    name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        _scope(fields, "technician", User.objects.filter(is_active=True))
        return fields


class StockLevelSerializer(serializers.ModelSerializer[StockLevel]):
    part_code = serializers.CharField(source="part.code", read_only=True)
    part_name = serializers.CharField(source="part.name", read_only=True)
    unit = serializers.CharField(source="part.unit", read_only=True)
    store_name = serializers.CharField(source="store.name", read_only=True)

    class Meta:
        model = StockLevel
        fields = ["id", "part", "part_code", "part_name", "unit", "store", "store_name", "quantity"]
        read_only_fields = fields


class StockMovementSerializer(serializers.ModelSerializer[StockMovement]):
    part_name = serializers.CharField(source="part.name", read_only=True)
    store_name = serializers.CharField(source="store.name", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "part",
            "part_name",
            "store",
            "store_name",
            "kind",
            "quantity",
            "unit_cost",
            "date",
            "purchase",
            "usage",
            "transfer_ref",
            "note",
            "created_at",
        ]
        read_only_fields = fields


class _OnePart(StrictMixin, serializers.Serializer[Any]):
    part = _related(Part, "The part.")
    store = _related(Store, "The store.")
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        _scope(fields, "part", Part.objects.filter(is_deleted=False))
        if "store" in fields:
            _scope(fields, "store", Store.objects.filter(is_deleted=False, is_active=True))
        if "target" in fields:
            _scope(fields, "target", Store.objects.filter(is_deleted=False, is_active=True))
        return fields


class TransferSerializer(_OnePart):
    target = _related(Store, "Where the parts go.")
    quantity = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))


class AdjustmentSerializer(_OnePart):
    quantity = serializers.DecimalField(
        max_digits=12, decimal_places=2, help_text="Signed: positive adds, negative removes."
    )
    note = serializers.CharField(max_length=300, help_text="Why: broken, lost, found.")


class CountSerializer(_OnePart):
    counted = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0"))


class PurchaseLineSerializer(serializers.ModelSerializer[PurchaseLine]):
    part_code = serializers.CharField(source="part.code", read_only=True)
    part_name = serializers.CharField(source="part.name", read_only=True)

    class Meta:
        model = PurchaseLine
        fields = ["id", "part", "part_code", "part_name", "quantity", "unit_cost", "vat_rate"]
        read_only_fields = fields


class PurchaseSerializer(serializers.ModelSerializer[Purchase]):
    lines = PurchaseLineSerializer(many=True, read_only=True)
    supplier_name = serializers.CharField(source="account.name", read_only=True)
    store_name = serializers.CharField(source="store.name", read_only=True)
    total = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = Purchase
        fields = [
            "id",
            "account",
            "supplier_name",
            "store",
            "store_name",
            "date",
            "document_no",
            "note",
            "net_total",
            "vat_total",
            "total",
            "cancelled_at",
            "lines",
            "created_at",
        ]
        read_only_fields = fields


class PurchaseLineInputSerializer(serializers.Serializer[Any]):
    part = _related(Part, "The part.")
    quantity = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    unit_cost = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0"), help_text="Net of VAT."
    )
    vat_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        required=False,
        help_text="The part's own rate when omitted.",
    )

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        _scope(fields, "part", Part.objects.filter(is_deleted=False))
        return fields


class PurchaseCreateSerializer(StrictMixin, serializers.Serializer[Any]):
    account = _related(Account, "The supplier's account the purchase is owed on.")
    store = _related(Store, "Where the parts go. The main store when omitted.", required=False)
    date = serializers.DateField()
    document_no = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")
    lines = PurchaseLineInputSerializer(many=True, allow_empty=False)

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        _scope(
            fields,
            "account",
            Account.objects.filter(kind=AccountKind.SUPPLIER, is_deleted=False, is_active=True),
        )
        _scope(fields, "store", Store.objects.filter(is_deleted=False, is_active=True))
        return fields


class PartUsageSerializer(serializers.ModelSerializer[PartUsage]):
    part_code = serializers.CharField(source="part.code", read_only=True)
    part_name = serializers.CharField(source="part.name", read_only=True)
    unit = serializers.CharField(source="part.unit", read_only=True)
    store_name = serializers.CharField(source="store.name", read_only=True)
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = PartUsage
        fields = [
            "id",
            "part",
            "part_code",
            "part_name",
            "unit",
            "store",
            "store_name",
            "quantity",
            "unit_price",
            "fault",
            "visit",
            "note",
            "created_by_name",
            "created_at",
        ]
        read_only_fields = fields

    def get_created_by_name(self, usage: PartUsage) -> str | None:
        user = usage.created_by
        return (user.full_name or user.email) if user else None


class PartUsageCreateSerializer(StrictMixin, serializers.Serializer[Any]):
    part = _related(Part, "The part used.")
    quantity = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    fault = _related(Fault, "The fault it was used on; or give `visit`.", required=False)
    visit = _related(MaintenanceVisit, "The visit it was used on; or give `fault`.", required=False)
    store = _related(Store, "Out of which store. Your van, else the main store.", required=False)
    note = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        _scope(fields, "part", Part.objects.filter(is_deleted=False, is_active=True))
        _scope(fields, "fault", Fault.objects.filter(is_deleted=False))
        _scope(fields, "visit", MaintenanceVisit.objects.filter(is_deleted=False))
        _scope(fields, "store", Store.objects.filter(is_deleted=False, is_active=True))
        return fields

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = super().validate(attrs)
        if bool(attrs.get("fault")) == bool(attrs.get("visit")):
            raise serializers.ValidationError({"fault": "Give a fault or a visit, one of them."})
        return attrs


class ReportStoreSerializer(serializers.Serializer[Any]):
    store = serializers.UUIDField()
    store_name = serializers.CharField()
    quantity = serializers.DecimalField(max_digits=12, decimal_places=2)


class ReportRowSerializer(serializers.Serializer[Any]):
    part = serializers.UUIDField(source="part.pk")
    code = serializers.CharField(source="part.code")
    name = serializers.CharField(source="part.name")
    unit = serializers.CharField(source="part.unit")
    cost_price = serializers.DecimalField(
        max_digits=12, decimal_places=2, source="part.cost_price", allow_null=True
    )
    critical_level = serializers.DecimalField(
        max_digits=12, decimal_places=2, source="part.critical_level", allow_null=True
    )
    quantity = serializers.DecimalField(max_digits=12, decimal_places=2)
    value = serializers.DecimalField(max_digits=16, decimal_places=2, allow_null=True)
    critical = serializers.BooleanField()
    stores = ReportStoreSerializer(many=True)


class ReportSerializer(serializers.Serializer[Any]):
    total_value = serializers.DecimalField(max_digits=16, decimal_places=2)
    critical_count = serializers.IntegerField()
    rows = ReportRowSerializer(many=True)


__all__ = ["StoreKind"]
