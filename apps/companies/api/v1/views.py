"""The company endpoint.

A singleton: there is no `/companies/{id}`, because the only company a request
can address is its own and the id is already in the token. Exposing a collection
would invite a client to try another id, and the only correct answer to that is
404 — so the route that would produce it does not exist.
"""

from __future__ import annotations

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.companies import attention
from apps.companies.models import Company
from core.context import require_current_company_id
from core.permissions import RolePermission
from core.requests import authenticated_user
from core.scheduling import local_today
from core.validators import validate_tax_number


class CompanySerializer(serializers.ModelSerializer[Company]):
    logo_url = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = [
            "id",
            "legal_name",
            "display_name",
            "tax_office",
            "tax_number",
            "mersis_number",
            "trade_registry_number",
            "neighborhood",
            "street",
            "building_number",
            "unit_number",
            "phone",
            "email",
            "website",
            "latitude",
            "longitude",
            "logo",
            "logo_url",
            "monthly_reports_enabled",
            "support_channel_url",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["id", "logo_url", "support_channel_url", "is_active", "created_at"]

    def validate_tax_number(self, value: str) -> str:
        return validate_tax_number(value) if value else value

    def get_logo_url(self, company: Company) -> str:
        # A signed URL rather than a stored one: the bucket is private, and a
        # URL with an expiry cannot be pasted into a public page by accident.
        logo = company.logo
        if logo is None or not logo.storage_key:
            return ""
        from apps.attachments.services import download_url

        return download_url(logo)

    def validate_logo(self, value: Any) -> Any:
        if value is None:
            return value
        # The foreign key is a convenience on top of the polymorphic relation
        # and has to agree with it, or a company could display another
        # company's file.
        if value.company_id != require_current_company_id():
            raise serializers.ValidationError("Unknown attachment.")
        return value


class CompanyView(APIView):
    resource = "company"
    permission_classes = [IsAuthenticated, RolePermission]

    def _company(self) -> Company:
        # Not `get_object_or_404`: outside a company context this must fail
        # rather than pick one, and require_current_company_id enforces that.
        return Company.objects.get(pk=require_current_company_id())

    @extend_schema(responses={200: CompanySerializer})
    def get(self, request: Request) -> Response:
        return Response(CompanySerializer(self._company()).data)

    @extend_schema(request=CompanySerializer, responses={200: CompanySerializer})
    def patch(self, request: Request) -> Response:
        serializer = CompanySerializer(self._company(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)


# The office's home -------------------------------------------------------------


class AttentionPlanSerializer(serializers.Serializer[Any]):
    period = serializers.CharField(help_text='This month, "YYYY-MM".')
    overdue = serializers.IntegerField(help_text="Planned this month, due before today.")
    unassigned = serializers.IntegerField(help_text="Planned this month, with nobody named.")


class AttentionFaultsSerializer(serializers.Serializer[Any]):
    active = serializers.IntegerField(help_text="Open, assigned or on site.")
    emergency = serializers.IntegerField(help_text="Active, with priority emergency.")
    unassigned = serializers.IntegerField(help_text="Open: nobody sent yet.")


class AttentionVisitsSerializer(serializers.Serializer[Any]):
    attention_without_fault = serializers.IntegerField(
        help_text="Visits since `since` with an attention answer and no fault opened from them."
    )
    since = serializers.DateField()


class AttentionContractsSerializer(serializers.Serializer[Any]):
    ending = serializers.IntegerField(help_text="Active, ending within 30 days.")
    drafts = serializers.IntegerField(help_text="Drafts, renewals among them.")


class AttentionInspectionsSerializer(serializers.Serializer[Any]):
    due = serializers.IntegerField(help_text="GET /inspections/due/?days=30, counted.")
    overdue = serializers.IntegerField(help_text="Of those, already past their date.")


class AttentionBillingSerializer(serializers.Serializer[Any]):
    drafts = serializers.IntegerField()
    needs_price = serializers.IntegerField(
        help_text="Drafts with a line still waiting for a price."
    )


class AttentionSerializer(serializers.Serializer[Any]):
    today = serializers.DateField()
    plan = AttentionPlanSerializer(allow_null=True)
    faults = AttentionFaultsSerializer(allow_null=True)
    visits = AttentionVisitsSerializer(allow_null=True)
    contracts = AttentionContractsSerializer(allow_null=True)
    inspections = AttentionInspectionsSerializer(allow_null=True)
    billing = AttentionBillingSerializer(allow_null=True)


class AttentionView(APIView):
    """What needs the office today, as counts, for the office's home screen.

    Each count is what the matching list returns for the filters its card links
    with. A section the role may not read is null. The office's alone: a
    technician's day is `/today`, and their reads are narrowed to their
    customers, which these firm-wide counts are not.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: AttentionSerializer})
    def get(self, request: Request) -> Response:
        user = authenticated_user(request)
        if user.is_scoped:
            raise PermissionDenied()
        return Response(AttentionSerializer(attention.summary(user, local_today())).data)
