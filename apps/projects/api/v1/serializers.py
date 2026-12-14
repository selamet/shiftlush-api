from __future__ import annotations

from decimal import Decimal
from typing import Any, cast

from rest_framework import serializers

from apps.customers.models import Customer
from apps.elevators.models import Elevator
from apps.projects.models import Project, ProjectInstalment, ProjectStage, ProjectStep
from apps.properties.models import Building
from apps.users.models import User


def _firm_users(serializer: serializers.Serializer[Any]) -> Any:
    """User's manager is not tenant-scoped: only the signed-in user's firm."""
    user = getattr(serializer.context.get("request"), "user", None)
    company_id = getattr(user, "company_id", None)
    if company_id is None:
        return User.objects.none()
    return User.objects.filter(company_id=company_id, is_active=True)


class ProjectStepSerializer(serializers.ModelSerializer[ProjectStep]):
    responsible_name = serializers.CharField(
        source="responsible.full_name", read_only=True, default=None
    )

    class Meta:
        model = ProjectStep
        fields = ["stage", "planned_on", "done_on", "responsible", "responsible_name", "note"]
        read_only_fields = fields


class ProjectInstalmentSerializer(serializers.ModelSerializer[ProjectInstalment]):
    class Meta:
        model = ProjectInstalment
        fields = ["id", "label", "due_date", "amount", "posted_on"]
        read_only_fields = fields


class ProjectSerializer(serializers.ModelSerializer[Project]):
    customer_name = serializers.CharField(source="customer.legal_name", read_only=True)
    building_name = serializers.CharField(source="building.name", read_only=True)
    manager_name = serializers.CharField(source="manager.full_name", read_only=True, default=None)
    elevator_name = serializers.CharField(source="elevator.name", read_only=True, default=None)
    steps = ProjectStepSerializer(many=True, read_only=True)
    instalments = ProjectInstalmentSerializer(many=True, read_only=True)

    class Meta:
        model = Project
        fields = [
            "id",
            "customer",
            "customer_name",
            "building",
            "building_name",
            "kind",
            "title",
            "stage",
            "status",
            "manager",
            "manager_name",
            "currency",
            "amount",
            "planned_handover",
            "handed_over_on",
            "elevator",
            "elevator_name",
            "notes",
            "cancel_reason",
            "steps",
            "instalments",
            "created_at",
        ]
        read_only_fields = fields


class InstalmentWriteSerializer(serializers.Serializer[Any]):
    label = serializers.CharField(max_length=100)  # type: ignore[assignment]
    due_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01"))


class ProjectWriteSerializer(serializers.ModelSerializer[Project]):
    instalments = InstalmentWriteSerializer(many=True, required=False)

    class Meta:
        model = Project
        fields = [
            "customer",
            "building",
            "kind",
            "title",
            "manager",
            "currency",
            "amount",
            "planned_handover",
            "elevator",
            "notes",
            "instalments",
        ]

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        # Resolved per request: the tenant manager reads the company in context.
        cast(Any, fields["customer"]).queryset = Customer.objects.filter(is_deleted=False)
        cast(Any, fields["building"]).queryset = Building.objects.filter(is_deleted=False)
        cast(Any, fields["manager"]).queryset = _firm_users(self)
        cast(Any, fields["elevator"]).queryset = Elevator.objects.filter(is_deleted=False)
        return fields


class ProjectUpdateSerializer(serializers.ModelSerializer[Project]):
    class Meta:
        model = Project
        fields = ["title", "manager", "planned_handover", "notes"]

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        cast(Any, fields["manager"]).queryset = _firm_users(self)
        return fields


class StepWriteSerializer(serializers.Serializer[Any]):
    stage = serializers.ChoiceField(choices=ProjectStage.choices)
    planned_on = serializers.DateField(required=False, allow_null=True)
    responsible = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.none(), required=False, allow_null=True
    )
    note = serializers.CharField(required=False, allow_blank=True)

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        cast(Any, fields["responsible"]).queryset = _firm_users(self)
        return fields


class HandoverSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    registration_number = serializers.CharField(max_length=30, required=False, allow_blank=True)
    brand = serializers.CharField(max_length=100, required=False, allow_blank=True)
    serial_number = serializers.CharField(max_length=100, required=False, allow_blank=True)
    ce_certificate_number = serializers.CharField(max_length=60, required=False, allow_blank=True)
    installation_date = serializers.DateField(required=False, allow_null=True)
    commissioning_date = serializers.DateField(required=False, allow_null=True)
    warranty_end_date = serializers.DateField(required=False, allow_null=True)
    next_inspection_date = serializers.DateField(required=False, allow_null=True)


class ProjectCancelSerializer(serializers.Serializer[Any]):
    reason = serializers.CharField(max_length=500)
