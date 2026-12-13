"""Repair quotes for the office (`/repair-quotes/`) and for the customer
(`/portal/repair-quotes/`)."""

from __future__ import annotations

from typing import Any

import django_filters
from django.db.models import QuerySet
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.billing.documents import PdfRenderingUnavailable
from apps.portal.viewsets import PortalViewSet, portal_account
from apps.quotes import documents, services
from apps.quotes.api.v1.serializers import (
    DecisionSerializer,
    PortalDecisionSerializer,
    PortalRepairQuoteSerializer,
    RepairQuoteReadSerializer,
    RepairQuoteWriteSerializer,
)
from apps.quotes.models import QuoteDecisionChannel, QuoteStatus, RepairQuote
from core.exceptions import ServiceUnavailable
from core.filters import TenantFilterSet
from core.idempotency import ReplayProtectedCreate
from core.permissions import DELETE, RolePermission
from core.requests import authenticated_user


def _base() -> QuerySet[RepairQuote]:
    return RepairQuote.objects.select_related(
        "customer", "elevator__building", "fault", "nonconformity__inspection", "company"
    )


def _pdf_response(quote: RepairQuote) -> HttpResponse:
    try:
        pdf = documents.render_pdf(quote)
    except PdfRenderingUnavailable as exc:
        raise ServiceUnavailable() from exc
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="teklif-{quote.number}.pdf"'
    return response


class RepairQuoteFilter(TenantFilterSet):
    status = django_filters.MultipleChoiceFilter(choices=QuoteStatus.choices)

    class Meta:
        model = RepairQuote
        fields = ["status", "customer", "elevator", "nonconformity"]


class RepairQuoteViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    GenericViewSet[RepairQuote],
):
    """The office's quotes: prepare, send, record the answer, cancel."""

    resource = "repair_quote"
    resource_by_action = {"cancel": ("repair_quote", DELETE)}
    permission_classes = [RolePermission]
    http_method_names = ["get", "post", "patch", "head", "options"]
    queryset = RepairQuote.objects.none()
    serializer_class = RepairQuoteReadSerializer
    filterset_class = RepairQuoteFilter
    ordering = ["-created_at", "-id"]
    ordering_fields = ["created_at", "number", "valid_until"]

    def get_queryset(self) -> QuerySet[RepairQuote]:
        return _base()

    def _read(self, quote: RepairQuote, code: int = status.HTTP_200_OK) -> Response:
        return Response(RepairQuoteReadSerializer(_base().get(pk=quote.pk)).data, status=code)

    @extend_schema(request=RepairQuoteWriteSerializer, responses={201: RepairQuoteReadSerializer})
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """A draft for one lift: from `nonconformity` (the lift it was found on,
        its description by default) or for `elevator` with a `description`."""
        form = RepairQuoteWriteSerializer(data=request.data, context={"request": request})
        form.is_valid(raise_exception=True)
        quote = services.create(by=authenticated_user(request), **form.validated_data)
        return self._read(quote, status.HTTP_201_CREATED)

    @extend_schema(request=RepairQuoteWriteSerializer, responses={200: RepairQuoteReadSerializer})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """A draft's terms. Refused (409) once sent."""
        quote = self.get_object()
        form = RepairQuoteWriteSerializer(
            quote, data=request.data, partial=True, context={"request": request}
        )
        form.is_valid(raise_exception=True)
        quote = services.edit(
            quote, changes=dict(form.validated_data), by=authenticated_user(request)
        )
        return self._read(quote)

    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self.partial_update(request, *args, **kwargs)

    @extend_schema(request=None, responses={200: RepairQuoteReadSerializer})
    @action(detail=True, methods=["post"])
    def send(self, request: Request, pk: str | None = None) -> Response:
        """Mark it sent to the customer; its terms are fixed from here."""
        return self._read(services.send(self.get_object(), by=authenticated_user(request)))

    @extend_schema(request=DecisionSerializer, responses={200: RepairQuoteReadSerializer})
    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        """Record the customer's signed approval: a billable fault is opened,
        priced at the quote's amounts."""
        quote = self.get_object()
        form = DecisionSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        quote = services.approve(
            quote,
            via=QuoteDecisionChannel.OFFICE,
            decided_by_name=form.validated_data["decided_by_name"],
            by=authenticated_user(request),
        )
        return self._read(quote)

    @extend_schema(request=DecisionSerializer, responses={200: RepairQuoteReadSerializer})
    @action(detail=True, methods=["post"])
    def reject(self, request: Request, pk: str | None = None) -> Response:
        """Record that the customer declined."""
        quote = self.get_object()
        form = DecisionSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        quote = services.reject(
            quote,
            via=QuoteDecisionChannel.OFFICE,
            decided_by_name=form.validated_data["decided_by_name"],
            reason=form.validated_data["reason"],
            by=authenticated_user(request),
        )
        return self._read(quote)

    @extend_schema(request=None, responses={200: RepairQuoteReadSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        """Withdraw a draft or a sent quote."""
        return self._read(services.cancel(self.get_object(), by=authenticated_user(request)))

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"])
    def pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        """The quote on one A4 page, with a place for the customer's signature."""
        return _pdf_response(self.get_object())


class PortalRepairQuoteViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    PortalViewSet[RepairQuote],
):
    """The customer's quotes, once sent, and their answer to them."""

    queryset = RepairQuote.objects.none()
    serializer_class = PortalRepairQuoteSerializer
    customer_path = "customer_id"
    ordering = ["-created_at", "-id"]

    def get_base_queryset(self) -> QuerySet[RepairQuote]:
        # A draft is the firm's work in progress, and a cancelled quote was
        # never the customer's to answer.
        return _base().filter(
            status__in=[QuoteStatus.SENT, QuoteStatus.APPROVED, QuoteStatus.REJECTED]
        )

    def _decided_by(self, request: Request) -> str:
        account = portal_account(request)
        return account.contact.full_name.strip() or account.email

    @extend_schema(request=None, responses={200: PortalRepairQuoteSerializer})
    @action(detail=True, methods=["post"])
    def approve(self, request: Request, pk: str | None = None) -> Response:
        """Approve the quote: the firm schedules the work."""
        quote = services.approve(
            self.get_object(),
            via=QuoteDecisionChannel.PORTAL,
            decided_by_name=self._decided_by(request),
        )
        return Response(PortalRepairQuoteSerializer(_base().get(pk=quote.pk)).data)

    @extend_schema(request=PortalDecisionSerializer, responses={200: PortalRepairQuoteSerializer})
    @action(detail=True, methods=["post"])
    def reject(self, request: Request, pk: str | None = None) -> Response:
        """Decline the quote, optionally saying why."""
        form = PortalDecisionSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        quote = services.reject(
            self.get_object(),
            via=QuoteDecisionChannel.PORTAL,
            decided_by_name=self._decided_by(request),
            reason=form.validated_data["reason"],
        )
        return Response(PortalRepairQuoteSerializer(_base().get(pk=quote.pk)).data)

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"])
    def pdf(self, request: Request, pk: str | None = None) -> HttpResponse:
        return _pdf_response(self.get_object())
