"""F6: cheques and promissory notes."""

from __future__ import annotations

from typing import Any

import django_filters
from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from apps.notes import services
from apps.notes.api.v1.serializers import NoteCreateSerializer, NoteMoveSerializer, NoteSerializer
from apps.notes.models import OPEN_STATUSES, Note, NoteKind, NoteSide, NoteStatus
from core.idempotency import ReplayProtectedCreate, replay_protected
from core.permissions import RolePermission
from core.requests import authenticated_user

IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="The same key with the same body answers what the first request did.",
)


class NoteFilter(django_filters.FilterSet):
    side = django_filters.ChoiceFilter(choices=NoteSide.choices)
    kind = django_filters.ChoiceFilter(choices=NoteKind.choices)
    status = django_filters.MultipleChoiceFilter(choices=NoteStatus.choices)
    open = django_filters.BooleanFilter(method="only_open", label="Still waiting on its due date")
    due_from = django_filters.DateFilter(field_name="due_date", lookup_expr="gte")
    due_to = django_filters.DateFilter(field_name="due_date", lookup_expr="lte")
    account = django_filters.UUIDFilter(field_name="account_id")
    q = django_filters.CharFilter(method="search")

    class Meta:
        model = Note
        fields = ["side", "kind", "status", "account"]

    def only_open(self, queryset: QuerySet[Note], name: str, value: bool) -> QuerySet[Note]:
        if value is None:
            return queryset
        if value:
            return queryset.filter(status__in=OPEN_STATUSES)
        return queryset.exclude(status__in=OPEN_STATUSES)

    def search(self, queryset: QuerySet[Note], name: str, value: str) -> QuerySet[Note]:
        from django.db.models import Q

        return queryset.filter(
            Q(number__icontains=value)
            | Q(drawer__icontains=value)
            | Q(bank__icontains=value)
            | Q(account__name__icontains=value)
        )


class NoteViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet[Note],
):
    """Cheques and promissory notes received from customers or given to suppliers."""

    resource = "notes"
    resource_by_action = {"move": "notes"}
    permission_classes = [RolePermission]
    serializer_class = NoteSerializer
    filterset_class = NoteFilter
    ordering = ["due_date", "id"]
    idempotency_key_required = True

    def get_queryset(self) -> QuerySet[Note]:
        return (
            Note.objects.filter(is_deleted=False)
            .select_related("account", "endorsed_to", "settled_through")
            .prefetch_related("events__created_by")
            .order_by("due_date", "id")
        )

    def _read(self, note: Note, code: int = status.HTTP_200_OK) -> Response:
        return Response(NoteSerializer(self.get_queryset().get(pk=note.pk)).data, status=code)

    @extend_schema(
        request=NoteCreateSerializer,
        responses={201: NoteSerializer},
        parameters=[IDEMPOTENCY_KEY],
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Record a note received or given; it posts to the ledger at once."""
        form = NoteCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        note = services.record(by=authenticated_user(request), **form.validated_data)
        return self._read(note, status.HTTP_201_CREATED)

    @extend_schema(
        request=NoteMoveSerializer,
        responses={200: NoteSerializer},
        parameters=[IDEMPOTENCY_KEY],
    )
    @action(detail=True, methods=["post"])
    @replay_protected
    def move(self, request: Request, pk: str | None = None) -> Response:
        """Move a note on: to the bank, endorsed, collected, paid, bounced or returned."""
        form = NoteMoveSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        note = services.move(
            self.get_object(),
            to=data["to"],
            date=data["date"],
            cash_account=data.get("cash_account"),
            endorsed_to=data.get("endorsed_to"),
            comment=data["comment"],
            by=authenticated_user(request),
        )
        return self._read(note)
