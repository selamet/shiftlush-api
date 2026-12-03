"""The firm's maintenance form, as the phone and the web fill it in."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.http import Http404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.elevators.models import Elevator
from apps.maintenance.models import ChecklistPeriod, ChecklistTemplateItem
from apps.maintenance.templates import live_periods, seed_default_template, suggest_period
from core.permissions import RolePermission
from core.requests import authenticated_company_id
from core.scheduling import local_today


class TemplateItemSerializer(serializers.ModelSerializer[ChecklistTemplateItem]):
    class Meta:
        model = ChecklistTemplateItem
        fields = ["id", "label", "order"]
        read_only_fields = fields


class TemplatePeriodSerializer(serializers.ModelSerializer[ChecklistPeriod]):
    items = serializers.SerializerMethodField()

    class Meta:
        model = ChecklistPeriod
        fields = ["id", "name", "months", "items"]
        read_only_fields = fields

    def get_items(self, period: ChecklistPeriod) -> list[dict[str, Any]]:
        # Live items only; the period's items were prefetched in that order.
        return list(TemplateItemSerializer(period.live_items, many=True).data)  # type: ignore[attr-defined]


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
        periods = list(live_periods(template))
        for period in periods:
            period.live_items = list(  # type: ignore[attr-defined]
                period.items.filter(archived_at__isnull=True, is_deleted=False).order_by(
                    "order", "id"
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
