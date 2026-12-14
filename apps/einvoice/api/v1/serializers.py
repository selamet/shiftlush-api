from __future__ import annotations

from typing import Any, cast

from rest_framework import serializers

from apps.billing.models import InvoiceDraft
from apps.einvoice.models import EInvoice, EInvoiceSettings, Integrator


class EInvoiceSettingsSerializer(serializers.ModelSerializer[EInvoiceSettings]):
    has_password = serializers.SerializerMethodField()
    connected = serializers.SerializerMethodField()

    class Meta:
        model = EInvoiceSettings
        fields = ["integrator", "username", "sender_alias", "has_password", "connected"]
        read_only_fields = fields

    def get_has_password(self, account: EInvoiceSettings) -> bool:
        return bool(account.password)

    def get_connected(self, account: EInvoiceSettings) -> bool:
        from apps.einvoice.providers import integrator_for

        return integrator_for(account) is not None


class EInvoiceSettingsWriteSerializer(serializers.Serializer[Any]):
    integrator = serializers.ChoiceField(choices=Integrator.choices, required=False)
    username = serializers.CharField(max_length=100, required=False, allow_blank=True)
    password = serializers.CharField(
        max_length=255, required=False, allow_blank=True, write_only=True
    )
    sender_alias = serializers.CharField(max_length=120, required=False, allow_blank=True)


class EInvoiceSerializer(serializers.ModelSerializer[EInvoice]):
    customer_name = serializers.CharField(source="draft.customer.legal_name", read_only=True)
    total = serializers.DecimalField(
        source="draft.total", max_digits=14, decimal_places=2, read_only=True
    )
    currency = serializers.CharField(source="draft.currency", read_only=True)
    invoice_date = serializers.DateField(source="draft.invoice_date", read_only=True)

    class Meta:
        model = EInvoice
        fields = [
            "id",
            "draft",
            "kind",
            "status",
            "number",
            "ettn",
            "customer_name",
            "total",
            "currency",
            "invoice_date",
            "sent_at",
            "message",
        ]
        read_only_fields = fields


class EInvoiceSendSerializer(serializers.Serializer[Any]):
    draft = serializers.PrimaryKeyRelatedField(
        queryset=InvoiceDraft.objects.none(), help_text="The draft to send and issue."
    )

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        cast(Any, fields["draft"]).queryset = InvoiceDraft.objects.all()
        return fields


class EInvoiceCancelSerializer(serializers.Serializer[Any]):
    reason = serializers.CharField(max_length=500)


class PortalEInvoiceSerializer(serializers.ModelSerializer[EInvoice]):
    total = serializers.DecimalField(
        source="draft.total", max_digits=14, decimal_places=2, read_only=True
    )
    currency = serializers.CharField(source="draft.currency", read_only=True)
    invoice_date = serializers.DateField(source="draft.invoice_date", read_only=True)
    period_start = serializers.DateField(source="draft.period_start", read_only=True)
    period_end = serializers.DateField(source="draft.period_end", read_only=True)

    class Meta:
        model = EInvoice
        fields = [
            "id",
            "kind",
            "status",
            "number",
            "total",
            "currency",
            "invoice_date",
            "period_start",
            "period_end",
        ]
        read_only_fields = fields
