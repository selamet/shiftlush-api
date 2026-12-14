"""F10: location check-ins, and the office's list of them."""

from __future__ import annotations

from typing import Any

import django_filters
from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.response import Response

from apps.checkins import services
from apps.checkins.api.v1.serializers import CheckInCreateSerializer, CheckInSerializer
from apps.checkins.models import CheckIn, CheckInVerdict
from core.idempotency import ReplayProtectedCreate
from core.permissions import RolePermission
from core.requests import authenticated_user

IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="The same key with the same body answers what the first request did.",
)


class CheckInFilter(django_filters.FilterSet):
    verdict = django_filters.MultipleChoiceFilter(choices=CheckInVerdict.choices)
    user = django_filters.UUIDFilter(field_name="user_id")
    elevator = django_filters.UUIDFilter(field_name="elevator_id")
    date_from = django_filters.DateFilter(field_name="recorded_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="recorded_at", lookup_expr="date__lte")

    class Meta:
        model = CheckIn
        fields = ["verdict", "user", "elevator"]


class CheckInViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet[CheckIn],
):
    """Where the phone was when a visit was recorded or a technician arrived at a fault."""

    resource = "checkins"
    permission_classes = [RolePermission]
    serializer_class = CheckInSerializer
    filterset_class = CheckInFilter
    ordering = ["-recorded_at", "id"]
    idempotency_key_required = True

    def get_queryset(self) -> QuerySet[CheckIn]:
        rows = CheckIn.objects.filter(is_deleted=False).select_related("user", "elevator__building")
        if getattr(self, "swagger_fake_view", False):
            return rows.none()
        user = authenticated_user(self.request)
        # A technician sees their own; the office sees everyone's.
        return rows.filter(user=user) if user.is_scoped else rows

    @extend_schema(
        request=CheckInCreateSerializer,
        responses={201: CheckInSerializer},
        parameters=[IDEMPOTENCY_KEY],
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Record the phone's position for a visit or a fault arrival.

        Only the technician of that visit or fault checks in: it is where their
        phone was that counts.
        """
        form = CheckInCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        user = authenticated_user(request)
        subject = data.get("visit") or data.get("fault")
        if subject.technician_id != user.pk:
            raise PermissionDenied
        check_in = services.record(
            by=user,
            visit=data.get("visit"),
            fault=data.get("fault"),
            latitude=data["latitude"],
            longitude=data["longitude"],
            accuracy_m=data["accuracy_m"],
        )
        return Response(CheckInSerializer(check_in).data, status=status.HTTP_201_CREATED)
