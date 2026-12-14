"""The firm's maintenance form, as the phone and the web fill it in."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.elevators.models import DriveType, Elevator
from apps.maintenance import template_services
from apps.maintenance.models import ChecklistPeriod, ChecklistTemplateItem
from apps.maintenance.templates import live_periods, seed_default_template, suggest_period
from core.permissions import DELETE, RolePermission
from core.requests import authenticated_company_id
from core.scheduling import local_today


def _drive_types_field() -> serializers.ListField:
    """F5: typed in the contract as a list of drive types, not as free JSON."""
    return serializers.ListField(
        child=serializers.ChoiceField(choices=DriveType.choices), read_only=True
    )


class TemplateItemSerializer(serializers.ModelSerializer[ChecklistTemplateItem]):
    drive_types = _drive_types_field()

    class Meta:
        model = ChecklistTemplateItem
        fields = ["id", "label", "order", "category", "requires_note", "drive_types"]
        read_only_fields = fields


class TemplatePeriodSerializer(serializers.ModelSerializer[ChecklistPeriod]):
    # Live items, prefetched in form order into `live_items` by the view.
    items = TemplateItemSerializer(many=True, source="live_items", read_only=True)

    class Meta:
        model = ChecklistPeriod
        fields = ["id", "name", "months", "items"]
        read_only_fields = fields


class ChecklistTemplateSerializer(serializers.Serializer[Any]):
    id = serializers.UUIDField()
    name = serializers.CharField()
    loaded_at = serializers.DateTimeField(
        help_text="The server's clock when this was read: the moment the form a visit is "
        "filled from was current."
    )
    periods = TemplatePeriodSerializer(many=True)
    suggested_period = serializers.UUIDField(
        required=False,
        help_text="With ?elevator: the period this lift's next visit most likely is.",
    )
    periodic_history = serializers.BooleanField(
        required=False,
        help_text="With ?elevator: false when the lift has no completed periodic visit, "
        "so the suggestion is only the shortest period.",
    )


class ChecklistTemplateView(APIView):
    """The firm's one maintenance form: live periods, live items, in form order."""

    resource = "checklist_template"
    permission_classes = [RolePermission]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "elevator",
                OpenApiTypes.UUID,
                description="Also suggest the period for this lift's next visit.",
            )
        ],
        responses={200: ChecklistTemplateSerializer},
    )
    def get(self, request: Request) -> Response:
        company_id = authenticated_company_id(request)
        template = seed_default_template(company_id)
        periods = list(
            live_periods(template).prefetch_related(
                Prefetch(
                    "items",
                    queryset=ChecklistTemplateItem.objects.filter(
                        archived_at__isnull=True, is_deleted=False
                    ).order_by("order", "id"),
                    to_attr="live_items",
                )
            )
        )
        payload: dict[str, Any] = {
            "id": template.pk,
            "name": template.name,
            "loaded_at": timezone.now(),
            "periods": periods,
        }
        raw = request.query_params.get("elevator")
        if raw:
            elevator = self._elevator(raw)
            if periods:
                suggested, history = suggest_period(elevator, template, local_today())
                payload["suggested_period"] = suggested.pk
                payload["periodic_history"] = history
        return Response(ChecklistTemplateSerializer(payload).data)

    @staticmethod
    def _elevator(raw: str) -> Elevator:
        try:
            return Elevator.objects.get(pk=UUID(raw))
        except (ValueError, Elevator.DoesNotExist):
            raise Http404 from None


# Editing the form ---------------------------------------------------------------------


class PeriodEditSerializer(serializers.ModelSerializer[ChecklistPeriod]):
    class Meta:
        model = ChecklistPeriod
        fields = ["id", "name", "months", "archived_at"]
        read_only_fields = ["id", "archived_at"]


class PeriodCreateSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=60)
    months = serializers.IntegerField(min_value=1, max_value=60)


class PeriodPatchSerializer(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=60, required=False)
    months = serializers.IntegerField(
        min_value=1,
        max_value=60,
        required=False,
        help_text="Changeable only while no visit has used the period (409 otherwise).",
    )


class ItemEditSerializer(serializers.ModelSerializer[ChecklistTemplateItem]):
    drive_types = _drive_types_field()

    class Meta:
        model = ChecklistTemplateItem
        fields = [
            "id",
            "period",
            "label",
            "order",
            "category",
            "requires_note",
            "drive_types",
            "archived_at",
        ]
        read_only_fields = fields


class _ItemRules(serializers.Serializer[Any]):
    """F5: the item's area, whether a fault on it needs a note, and its drive types."""

    category = serializers.CharField(max_length=60, required=False, allow_blank=True)
    requires_note = serializers.BooleanField(required=False)
    drive_types = serializers.ListField(
        child=serializers.ChoiceField(choices=DriveType.choices),
        required=False,
        help_text="The drive types the item applies to; empty for every lift.",
    )

    def validate_drive_types(self, value: list[str]) -> list[str]:
        return sorted(set(value))


class ItemCreateSerializer(_ItemRules):
    period = serializers.UUIDField()
    label = serializers.CharField(max_length=200)  # type: ignore[assignment]


class ItemPatchSerializer(_ItemRules):
    label = serializers.CharField(max_length=200, required=False)  # type: ignore[assignment]


class ReorderSerializer(serializers.Serializer[Any]):
    item_ids = serializers.ListField(child=serializers.UUIDField())


class _EditView(APIView):
    resource = "checklist_template"
    permission_classes = [RolePermission]


def _period(pk: UUID, *, live: bool = False) -> ChecklistPeriod:
    queryset = ChecklistPeriod.objects.select_related("template")
    if live:
        queryset = queryset.filter(archived_at__isnull=True)
    return get_object_or_404(queryset, pk=pk)


def _item(pk: UUID) -> ChecklistTemplateItem:
    return get_object_or_404(ChecklistTemplateItem.objects.all(), pk=pk)


class PeriodCollectionView(_EditView):
    @extend_schema(
        request=PeriodCreateSerializer,
        responses={201: PeriodEditSerializer},
        operation_id="maintenance_checklist_template_periods_create",
    )
    def post(self, request: Request) -> Response:
        payload = PeriodCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        template = seed_default_template(authenticated_company_id(request))
        period = template_services.add_period(template=template, **payload.validated_data)
        return Response(PeriodEditSerializer(period).data, status=status.HTTP_201_CREATED)


class PeriodDetailView(_EditView):
    @extend_schema(
        request=PeriodPatchSerializer,
        responses={200: PeriodEditSerializer},
        operation_id="maintenance_checklist_template_periods_partial_update",
    )
    def patch(self, request: Request, pk: UUID) -> Response:
        payload = PeriodPatchSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        period = template_services.edit_period(_period(pk), **payload.validated_data)
        return Response(PeriodEditSerializer(period).data)


class PeriodArchiveView(_EditView):
    # Archiving takes the row off the form: DELETE, though it is a POST.
    resource_by_action = {"post": ("checklist_template", DELETE)}

    @extend_schema(
        request=None,
        responses={200: PeriodEditSerializer},
        operation_id="maintenance_checklist_template_periods_archive",
    )
    def post(self, request: Request, pk: UUID) -> Response:
        period = template_services.archive_period(_period(pk))
        return Response(PeriodEditSerializer(period).data)


class PeriodReorderView(_EditView):
    @extend_schema(
        request=ReorderSerializer,
        responses={200: ItemEditSerializer(many=True)},
        operation_id="maintenance_checklist_template_periods_reorder",
    )
    def post(self, request: Request, pk: UUID) -> Response:
        payload = ReorderSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        items = template_services.reorder_items(_period(pk), payload.validated_data["item_ids"])
        return Response(ItemEditSerializer(items, many=True).data)


class ItemCollectionView(_EditView):
    @extend_schema(
        request=ItemCreateSerializer,
        responses={201: ItemEditSerializer},
        operation_id="maintenance_checklist_template_items_create",
    )
    def post(self, request: Request) -> Response:
        payload = ItemCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = dict(payload.validated_data)
        period = _period(data.pop("period"), live=True)
        item = template_services.add_item(period=period, **data)
        return Response(ItemEditSerializer(item).data, status=status.HTTP_201_CREATED)


class ItemDetailView(_EditView):
    @extend_schema(
        request=ItemPatchSerializer,
        responses={200: ItemEditSerializer},
        operation_id="maintenance_checklist_template_items_partial_update",
    )
    def patch(self, request: Request, pk: UUID) -> Response:
        payload = ItemPatchSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        item = template_services.edit_item(_item(pk), **payload.validated_data)
        return Response(ItemEditSerializer(item).data)


class ItemArchiveView(_EditView):
    # Archiving takes the row off the form: DELETE, though it is a POST.
    resource_by_action = {"post": ("checklist_template", DELETE)}

    @extend_schema(
        request=None,
        responses={200: ItemEditSerializer},
        operation_id="maintenance_checklist_template_items_archive",
    )
    def post(self, request: Request, pk: UUID) -> Response:
        return Response(ItemEditSerializer(template_services.archive_item(_item(pk))).data)
