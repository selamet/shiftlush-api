"""F4: parts, stores, stock movements, purchases, usage on jobs, the report."""

from __future__ import annotations

from typing import Any

import django_filters
from django.db.models import DecimalField, OuterRef, QuerySet, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.stock import services
from apps.stock.api.v1.serializers import (
    AdjustmentSerializer,
    CountSerializer,
    PartSerializer,
    PartUsageCreateSerializer,
    PartUsageSerializer,
    PurchaseCreateSerializer,
    PurchaseSerializer,
    ReportSerializer,
    StockLevelSerializer,
    StockMovementSerializer,
    StoreSerializer,
    TransferSerializer,
    VanCreateSerializer,
)
from apps.stock.models import (
    Part,
    PartUsage,
    Purchase,
    StockLevel,
    StockMovement,
    Store,
)
from core.idempotency import ReplayProtectedCreate, replay_protected
from core.permissions import RolePermission, ScopedQueryset
from core.requests import authenticated_company_id, authenticated_user

IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="The same key with the same body answers what the first request did.",
)


def _on_hand() -> Any:
    levels = (
        StockLevel.objects.filter(part=OuterRef("pk"), store__is_deleted=False)
        .values("part")
        .annotate(total=Sum("quantity"))
        .values("total")
    )
    return Coalesce(
        Subquery(levels, output_field=DecimalField(max_digits=12, decimal_places=2)),
        Value(0, output_field=DecimalField(max_digits=12, decimal_places=2)),
    )


class PartFilter(django_filters.FilterSet):
    q = django_filters.CharFilter(method="search")
    is_active = django_filters.BooleanFilter()

    class Meta:
        model = Part
        fields = ["is_active"]

    def search(self, queryset: QuerySet[Part], name: str, value: str) -> QuerySet[Part]:
        from django.db.models import Q

        return queryset.filter(Q(code__icontains=value) | Q(name__icontains=value))


class PartViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet[Part],
):
    """The part catalogue. A part is never deleted: it is made inactive."""

    resource = "stock"
    permission_classes = [RolePermission]
    serializer_class = PartSerializer
    filterset_class = PartFilter
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self) -> QuerySet[Part]:
        return Part.objects.filter(is_deleted=False).annotate(on_hand=_on_hand())

    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        # Declared here so ReplayProtectedCreate wraps it.
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer: Any) -> None:
        user = authenticated_user(self.request)
        serializer.save(
            company_id=authenticated_company_id(self.request), created_by=user, updated_by=user
        )

    def perform_update(self, serializer: Any) -> None:
        serializer.save(updated_by=authenticated_user(self.request))


class StoreViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    ReplayProtectedCreate,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet[Store],
):
    """The main store, made when first listed, and one van per technician."""

    resource = "stock"
    permission_classes = [RolePermission]
    serializer_class = StoreSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self) -> QuerySet[Store]:
        return Store.objects.filter(is_deleted=False).select_related("technician")

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        services.main_store(authenticated_company_id(request), by=authenticated_user(request))
        return super().list(request, *args, **kwargs)

    @extend_schema(request=VanCreateSerializer, responses={201: StoreSerializer})
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        form = VanCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        store = services.open_van(
            technician=form.validated_data["technician"],
            name=form.validated_data["name"],
            by=authenticated_user(request),
        )
        return Response(StoreSerializer(store).data, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer: Any) -> None:
        serializer.save(updated_by=authenticated_user(self.request))


class LevelFilter(django_filters.FilterSet):
    part = django_filters.UUIDFilter()
    store = django_filters.UUIDFilter()

    class Meta:
        model = StockLevel
        fields = ["part", "store"]


class StockLevelViewSet(mixins.ListModelMixin, viewsets.GenericViewSet[StockLevel]):
    """What each store holds; rows at zero are left out."""

    resource = "stock"
    permission_classes = [RolePermission]
    serializer_class = StockLevelSerializer
    filterset_class = LevelFilter

    def get_queryset(self) -> QuerySet[StockLevel]:
        return (
            StockLevel.objects.filter(store__is_deleted=False, part__is_deleted=False)
            .exclude(quantity=0)
            .select_related("part", "store")
        )


class MovementFilter(django_filters.FilterSet):
    part = django_filters.UUIDFilter()
    store = django_filters.UUIDFilter()
    kind = django_filters.CharFilter()

    class Meta:
        model = StockMovement
        fields = ["part", "store", "kind"]


class StockMovementViewSet(mixins.ListModelMixin, viewsets.GenericViewSet[StockMovement]):
    resource = "stock"
    permission_classes = [RolePermission]
    serializer_class = StockMovementSerializer
    filterset_class = MovementFilter

    def get_queryset(self) -> QuerySet[StockMovement]:
        return StockMovement.objects.filter(is_deleted=False).select_related("part", "store")


class _StockWrite(APIView):
    resource = "stock"
    permission_classes = [RolePermission]
    idempotency_key_required = True


class TransferView(_StockWrite):
    """Parts from one store to another: loading a van, or taking parts back."""

    @extend_schema(
        request=TransferSerializer,
        responses={201: StockMovementSerializer(many=True)},
        parameters=[IDEMPOTENCY_KEY],
    )
    @replay_protected
    def post(self, request: Request) -> Response:
        form = TransferSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        ref = services.transfer(
            part=data["part"],
            source=data["store"],
            target=data["target"],
            quantity=data["quantity"],
            note=data["note"],
            by=authenticated_user(request),
        )
        moved = StockMovement.objects.filter(transfer_ref=ref).select_related("part", "store")
        return Response(
            StockMovementSerializer(moved, many=True).data, status=status.HTTP_201_CREATED
        )


class AdjustmentView(_StockWrite):
    """A correction with a reason: broken, lost, found."""

    @extend_schema(
        request=AdjustmentSerializer,
        responses={201: StockMovementSerializer},
        parameters=[IDEMPOTENCY_KEY],
    )
    @replay_protected
    def post(self, request: Request) -> Response:
        form = AdjustmentSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        movement = services.adjust(
            part=data["part"],
            store=data["store"],
            quantity=data["quantity"],
            note=data["note"],
            by=authenticated_user(request),
        )
        return Response(StockMovementSerializer(movement).data, status=status.HTTP_201_CREATED)


class CountView(_StockWrite):
    """A count: the store now holds what was counted. 204 when it already did."""

    @extend_schema(
        request=CountSerializer,
        responses={201: StockMovementSerializer, 204: None},
        parameters=[IDEMPOTENCY_KEY],
    )
    @replay_protected
    def post(self, request: Request) -> Response:
        form = CountSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        movement = services.count(
            part=data["part"],
            store=data["store"],
            counted=data["counted"],
            note=data["note"],
            by=authenticated_user(request),
        )
        if movement is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(StockMovementSerializer(movement).data, status=status.HTTP_201_CREATED)


class PurchaseViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet[Purchase],
):
    """Parts bought from a supplier, owed on the supplier's account (F0)."""

    resource = "stock"
    resource_by_action = {"cancel": "stock"}
    permission_classes = [RolePermission]
    serializer_class = PurchaseSerializer
    idempotency_key_required = True

    def get_queryset(self) -> QuerySet[Purchase]:
        return (
            Purchase.objects.filter(is_deleted=False)
            .select_related("account", "store")
            .prefetch_related("lines__part")
        )

    @extend_schema(
        request=PurchaseCreateSerializer,
        responses={201: PurchaseSerializer},
        parameters=[IDEMPOTENCY_KEY],
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        form = PurchaseCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        user = authenticated_user(request)
        purchase = services.record_purchase(
            account=data["account"],
            store=data.get("store")
            or services.main_store(authenticated_company_id(request), by=user),
            date=data["date"],
            document_no=data["document_no"],
            note=data["note"],
            lines=[
                services.LineInput(
                    part=line["part"],
                    quantity=line["quantity"],
                    unit_cost=line["unit_cost"],
                    vat_rate=line.get("vat_rate"),
                )
                for line in data["lines"]
            ],
            by=user,
        )
        return Response(
            PurchaseSerializer(self.get_queryset().get(pk=purchase.pk)).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=None, responses={200: PurchaseSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        purchase = services.cancel_purchase(self.get_object(), by=authenticated_user(request))
        return Response(PurchaseSerializer(self.get_queryset().get(pk=purchase.pk)).data)


class UsageFilter(django_filters.FilterSet):
    fault = django_filters.UUIDFilter()
    visit = django_filters.UUIDFilter()
    part = django_filters.UUIDFilter()

    class Meta:
        model = PartUsage
        fields = ["fault", "visit", "part"]


class PartUsageViewSet(
    ScopedQueryset,
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet[PartUsage],
):
    """Parts used on a fault or a visit. Delete takes one back into its store."""

    resource = "part_usage"
    permission_classes = [RolePermission]
    serializer_class = PartUsageSerializer
    filterset_class = UsageFilter
    customer_path = "customer"

    def get_queryset(self) -> QuerySet[PartUsage]:
        queryset = PartUsage.objects.filter(is_deleted=False).select_related(
            "part", "store", "created_by"
        )
        if getattr(self, "swagger_fake_view", False):
            return queryset
        return self.scope_to_assignments(queryset, authenticated_user(self.request))

    @extend_schema(request=PartUsageCreateSerializer, responses={201: PartUsageSerializer})
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        form = PartUsageCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        user = authenticated_user(request)
        fault, visit = data.get("fault"), data.get("visit")
        if user.is_scoped:
            customer = fault.elevator.building.customer_id if fault else visit.contract.customer_id
            if not user.customer_assignments.filter(
                customer_id=customer, is_deleted=False
            ).exists():
                raise NotFound()
        usage = services.use_part(
            part=data["part"],
            quantity=data["quantity"],
            fault=fault,
            visit=visit,
            store=data.get("store"),
            note=data["note"],
            by=user,
        )
        return Response(
            PartUsageSerializer(self.get_queryset().get(pk=usage.pk)).data,
            status=status.HTTP_201_CREATED,
        )

    def perform_destroy(self, instance: PartUsage) -> None:
        services.take_back(instance, by=authenticated_user(self.request))


class StockReportView(APIView):
    """Every active part: on hand per store and in all, value at cost, and
    whether it is at or below its critical level."""

    resource = "stock"
    permission_classes = [RolePermission]

    @extend_schema(responses={200: ReportSerializer})
    def get(self, request: Request) -> Response:
        rows = services.report_rows(authenticated_company_id(request))
        body = {
            "total_value": services.total_value(rows),
            "critical_count": sum(1 for row in rows if row["critical"]),
            "rows": rows,
        }
        return Response(ReportSerializer(body).data)
