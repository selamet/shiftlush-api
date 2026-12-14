"""F9: the e-invoice settings, sending a draft, and following what was sent."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.einvoice import services
from apps.einvoice.api.v1.serializers import (
    EInvoiceCancelSerializer,
    EInvoiceSendSerializer,
    EInvoiceSerializer,
    EInvoiceSettingsSerializer,
    EInvoiceSettingsWriteSerializer,
    PortalEInvoiceSerializer,
)
from apps.einvoice.models import EInvoice, EInvoiceStatus
from apps.portal.viewsets import PortalViewSet
from core.idempotency import ReplayProtectedCreate
from core.permission_catalogue import DELETE
from core.permissions import RolePermission
from core.requests import authenticated_company_id, authenticated_user

IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="A send retried with the same key is not sent twice.",
)


def _pdf(einvoice: EInvoice) -> HttpResponse:
    response = HttpResponse(services.pdf(einvoice), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{einvoice.number}.pdf"'
    return response


class EInvoiceSettingsView(APIView):
    resource = "invoice"
    permission_classes = [RolePermission]

    @extend_schema(responses={200: EInvoiceSettingsSerializer})
    def get(self, request: Request) -> Response:
        account = services.settings_for(authenticated_company_id(request))
        return Response(EInvoiceSettingsSerializer(account).data)

    @extend_schema(
        request=EInvoiceSettingsWriteSerializer, responses={200: EInvoiceSettingsSerializer}
    )
    def patch(self, request: Request) -> Response:
        form = EInvoiceSettingsWriteSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        with transaction.atomic():
            account = services.settings_for(authenticated_company_id(request))
            for name, value in form.validated_data.items():
                if name == "password" and not value:
                    continue  # blank keeps the stored password
                setattr(account, name, value.strip())
            account.updated_by = authenticated_user(request)
            account.save()
        return Response(EInvoiceSettingsSerializer(account).data)


class EInvoiceViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet[EInvoice],
):
    """Invoices sent as e-Fatura or e-Arsiv, newest first."""

    resource = "invoice"
    resource_by_action = {"cancel": ("invoice", DELETE)}
    permission_classes = [RolePermission]
    serializer_class = EInvoiceSerializer
    idempotency_key_required = True
    filterset_fields = ["status", "kind", "draft"]

    def get_queryset(self) -> QuerySet[EInvoice]:
        return EInvoice.objects.filter(is_deleted=False).select_related("draft__customer")

    @extend_schema(
        request=EInvoiceSendSerializer,
        responses={201: EInvoiceSerializer},
        parameters=[IDEMPOTENCY_KEY],
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Send a draft through the integrator; it is issued with the number given."""
        form = EInvoiceSendSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        sent = services.send(form.validated_data["draft"], by=authenticated_user(request))
        return Response(
            EInvoiceSerializer(self.get_queryset().get(pk=sent.pk)).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=None, responses={200: EInvoiceSerializer})
    @action(detail=True, methods=["post"])
    def refresh(self, request: Request, pk: str | None = None) -> Response:
        """Ask the integrator for the latest status."""
        einvoice = services.refresh(self.get_object())
        return Response(EInvoiceSerializer(self.get_queryset().get(pk=einvoice.pk)).data)

    @extend_schema(request=EInvoiceCancelSerializer, responses={200: EInvoiceSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        """Cancel an e-Arsiv within the window, and the invoice with it."""
        form = EInvoiceCancelSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        einvoice = services.cancel(
            self.get_object(), reason=form.validated_data["reason"], by=authenticated_user(request)
        )
        return Response(EInvoiceSerializer(self.get_queryset().get(pk=einvoice.pk)).data)

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path="pdf", pagination_class=None)
    def pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        return _pdf(self.get_object())


class PortalEInvoiceViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, PortalViewSet[EInvoice]
):
    """The customer's own e-invoices, newest first; cancelled ones are not shown."""

    queryset = EInvoice.objects.none()
    serializer_class = PortalEInvoiceSerializer
    customer_path = "draft__customer_id"
    ordering = ["-sent_at", "id"]

    def get_base_queryset(self) -> QuerySet[EInvoice]:
        return EInvoice.objects.filter(
            is_deleted=False, status__in=[EInvoiceStatus.SENT, EInvoiceStatus.ACCEPTED]
        ).select_related("draft")

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path="pdf", pagination_class=None)
    def pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        return _pdf(self.get_object())
