from __future__ import annotations

from typing import Any, cast

from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail

from apps.faults.models import Fault
from apps.maintenance.models import MaintenanceVisit
from apps.sharing import services
from apps.sharing.models import DocumentKind, DocumentLink


class DocumentLinkReadSerializer(serializers.ModelSerializer[DocumentLink]):
    url = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    is_live = serializers.SerializerMethodField()

    class Meta:
        model = DocumentLink
        fields = [
            "id",
            "kind",
            "visit",
            "fault",
            "url",
            "expires_at",
            "revoked_at",
            "is_live",
            "created_at",
            "created_by_name",
        ]

    def get_url(self, link: DocumentLink) -> str:
        return services.public_url(link)

    def get_created_by_name(self, link: DocumentLink) -> str:
        user = link.created_by
        return (user.full_name or user.email) if user is not None else ""

    def get_is_live(self, link: DocumentLink) -> bool:
        return services.is_live(link)


class DocumentLinkCreateSerializer(serializers.Serializer[Any]):
    """Exactly one of `visit` and `fault`. Both are resolved within what the
    caller may see: a scoped technician's customers only."""

    visit = serializers.PrimaryKeyRelatedField(
        queryset=MaintenanceVisit.objects.none(), required=False
    )
    fault = serializers.PrimaryKeyRelatedField(queryset=Fault.objects.none(), required=False)

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        customers = self.context.get("customers")
        visits = MaintenanceVisit.objects.filter(is_deleted=False)
        faults = Fault.objects.filter(is_deleted=False)
        if customers is not None:
            visits = visits.filter(elevator__building__customer_id__in=customers)
            faults = faults.filter(elevator__building__customer_id__in=customers)
        visit = cast(serializers.PrimaryKeyRelatedField[MaintenanceVisit], fields["visit"])
        visit.queryset = visits.select_related("elevator__building")
        fault = cast(serializers.PrimaryKeyRelatedField[Fault], fields["fault"])
        fault.queryset = faults.select_related("elevator__building")
        return fields

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if bool(attrs.get("visit")) == bool(attrs.get("fault")):
            raise serializers.ValidationError(
                {"visit": ErrorDetail("Name exactly one of visit and fault.", code="invalid")}
            )
        return attrs


class PublicDocumentSerializer(serializers.Serializer[Any]):
    """What the public page shows: the document's summary and its PDF."""

    kind = serializers.ChoiceField(choices=DocumentKind.choices)
    company_name = serializers.CharField()
    company_phone = serializers.CharField()
    customer_name = serializers.CharField()
    building_name = serializers.CharField()
    elevator_name = serializers.CharField()
    date = serializers.DateField()
    reference = serializers.CharField(help_text="The fault's reference; blank for a visit.")
    technician_name = serializers.CharField()
    status = serializers.CharField()
    summary = serializers.CharField(help_text="The visit's notes or the fault's resolution.")
    rating = serializers.IntegerField(allow_null=True)
    expires_at = serializers.DateTimeField()
    pdf_path = serializers.CharField(help_text="The PDF's path under the API root.")
