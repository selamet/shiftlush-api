"""Document links (F3): the office's list, share and revoke, and the public read.

The public side answers 404 for a token that never was, was revoked, or has
expired, all alike: a stranger learns nothing from the difference.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

import django_filters
import qrcode
from django.db.models import QuerySet
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from qrcode.constants import ERROR_CORRECT_M
from qrcode.image.svg import SvgPathImage
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from apps.faults.documents import report_pdf_response
from apps.maintenance.documents import form_pdf_response
from apps.sharing import services
from apps.sharing.api.v1.serializers import (
    DocumentLinkCreateSerializer,
    DocumentLinkReadSerializer,
    PublicDocumentSerializer,
)
from apps.sharing.models import DocumentKind, DocumentLink
from core.idempotency import ReplayProtectedCreate, replay_exempt
from core.permissions import RolePermission
from core.requests import authenticated_user
from core.throttling import ReportsQuota


class DocumentLinkFilter(django_filters.FilterSet):
    visit = django_filters.UUIDFilter()
    fault = django_filters.UUIDFilter()

    class Meta:
        model = DocumentLink
        fields = ["visit", "fault", "kind"]


class DocumentLinkViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet[DocumentLink],
):
    resource = "document_link"
    resource_by_action = {"revoke": "document_link"}
    permission_classes = [RolePermission]
    serializer_class = DocumentLinkReadSerializer
    filterset_class = DocumentLinkFilter

    def get_queryset(self) -> QuerySet[DocumentLink]:
        queryset = DocumentLink.objects.filter(is_deleted=False).select_related("created_by")
        customers = self._customers()
        if customers is not None:
            queryset = queryset.filter(customer_id__in=customers)
        return queryset

    def _customers(self) -> list[Any] | None:
        if getattr(self, "swagger_fake_view", False):
            return None
        user = authenticated_user(self.request)
        if not user.is_scoped:
            return None
        return list(user.customer_assignments.values_list("customer_id", flat=True))

    @extend_schema(
        request=DocumentLinkCreateSerializer, responses={201: DocumentLinkReadSerializer}
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """The record's live link; a new one only when it has none. Answers 201 either way."""
        form = DocumentLinkCreateSerializer(
            data=request.data, context={"request": request, "customers": self._customers()}
        )
        form.is_valid(raise_exception=True)
        record = form.validated_data.get("visit") or form.validated_data["fault"]
        link = services.share(record, by=authenticated_user(request))
        return Response(DocumentLinkReadSerializer(link).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: DocumentLinkReadSerializer})
    @action(detail=True, methods=["post"])
    def revoke(self, request: Request, pk: str | None = None) -> Response:
        """Stops the link opening, at once. `409 LINK_ALREADY_REVOKED` the second time."""
        link = services.revoke(self.get_object(), by=authenticated_user(request))
        return Response(DocumentLinkReadSerializer(link).data)


class PublicDocumentThrottle(ReportsQuota, SimpleRateThrottle):
    scope = "public_document"

    def get_cache_key(self, request: Request, view: APIView) -> str | None:
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class _PublicDocumentBase(APIView):
    permission_classes = [AllowAny]
    # No authentication at all: a stale token in the browser must not turn the
    # building manager's link into a 401.
    authentication_classes: list[Any] = []
    throttle_classes = [PublicDocumentThrottle]

    def _link(self, token: str) -> DocumentLink:
        link = services.open_link(token)
        if link is None:
            raise NotFound()
        return link


class PublicDocumentView(_PublicDocumentBase):
    @extend_schema(
        responses={
            200: PublicDocumentSerializer,
            404: OpenApiResponse(description="No such link."),
        },
        auth=[],
        summary="Open a shared document, without an account",
    )
    def get(self, request: Request, token: str) -> Response:
        link = self._link(token)
        return Response(PublicDocumentSerializer(_public(link, token)).data)


class PublicDocumentPdfView(_PublicDocumentBase):
    @extend_schema(
        responses={(200, "application/pdf"): OpenApiTypes.BINARY, 404: OpenApiResponse()},
        auth=[],
        summary="The shared document's PDF, without an account",
    )
    def get(self, request: Request, token: str) -> HttpResponse:
        link = self._link(token)
        if link.kind == DocumentKind.VISIT:
            assert link.visit is not None
            return form_pdf_response(link.visit)
        assert link.fault is not None
        return report_pdf_response(link.fault)


def _public(link: DocumentLink, token: str) -> dict[str, Any]:
    company = link.company
    record: Any = link.visit if link.kind == DocumentKind.VISIT else link.fault
    elevator = record.elevator
    building = elevator.building
    technician = record.technician
    common = {
        "kind": link.kind,
        "company_name": company.display_name or company.legal_name,
        "company_phone": company.phone,
        "customer_name": building.customer.legal_name,
        "building_name": building.name,
        "elevator_name": elevator.name,
        "technician_name": technician.full_name if technician else "",
        "status": record.status,
        "expires_at": link.expires_at,
        "pdf_path": f"/api/v1/public/documents/{token}/document.pdf",
    }
    if link.kind == DocumentKind.VISIT:
        return {
            **common,
            "date": record.visit_date,
            "reference": "",
            "summary": record.work_notes,
            "rating": record.rating,
        }
    return {
        **common,
        "date": timezone.localdate(record.resolved_at or record.reported_at),
        "reference": record.reference,
        "summary": record.resolution_notes,
        "rating": None,
    }


class QrSvgRequestSerializer(serializers.Serializer[Any]):
    text = serializers.CharField(max_length=512)


class QrSvgSerializer(serializers.Serializer[Any]):
    svg = serializers.CharField()


class QrSvgView(APIView):
    """F2: a QR code as SVG markup, for the slip a phone without Bluetooth prints.

    The web has no QR encoder of its own; the API already has one. Signed-in
    staff only, and it reads nothing: it draws what it is given.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=QrSvgRequestSerializer,
        responses={200: QrSvgSerializer},
        summary="Draw a QR code as SVG (printing fallback)",
    )
    @replay_exempt
    def post(self, request: Request) -> Response:
        form = QrSvgRequestSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        code = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=1)
        code.add_data(form.validated_data["text"])
        code.make(fit=True)
        buffer = BytesIO()
        code.make_image(image_factory=SvgPathImage).save(buffer)
        svg = buffer.getvalue().decode("utf-8")
        # The XML declaration is noise inside an HTML page.
        svg = svg[svg.index("<svg") :]
        return Response({"svg": svg})
