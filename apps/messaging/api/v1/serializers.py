from __future__ import annotations

from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.messaging.data.templates import DEFAULTS, PLACEHOLDERS
from apps.messaging.models import (
    AUTOMATIC_EVENTS,
    MessagingSettings,
    Provider,
    SmsMessage,
)

AUTOMATIC = [str(event) for event in AUTOMATIC_EVENTS]
_EVENTS = AUTOMATIC


class EventTemplateSerializer(serializers.Serializer[Any]):
    event = serializers.ChoiceField(choices=_EVENTS)
    enabled = serializers.BooleanField()
    template = serializers.CharField(help_text="The firm's wording, or the default.")
    default = serializers.CharField()
    placeholders = serializers.ListField(child=serializers.CharField())


class MessagingSettingsSerializer(serializers.ModelSerializer[MessagingSettings]):
    has_password = serializers.SerializerMethodField()
    events = serializers.SerializerMethodField()

    class Meta:
        model = MessagingSettings
        fields = ["provider", "username", "sender", "opt_out_text", "has_password", "events"]

    def get_has_password(self, account: MessagingSettings) -> bool:
        return bool(account.password)

    @extend_schema_field(EventTemplateSerializer(many=True))
    def get_events(self, account: MessagingSettings) -> list[dict[str, Any]]:
        return [
            {
                "event": event,
                "enabled": bool((account.enabled or {}).get(event)),
                "template": (account.templates or {}).get(event) or DEFAULTS[event],
                "default": DEFAULTS[event],
                "placeholders": PLACEHOLDERS[event],
            }
            for event in _EVENTS
        ]


class EventChangeSerializer(serializers.Serializer[Any]):
    event = serializers.ChoiceField(choices=_EVENTS)
    enabled = serializers.BooleanField(required=False)
    template = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=300,
        help_text="Blank goes back to the default.",
    )


class MessagingSettingsWriteSerializer(serializers.Serializer[Any]):
    provider = serializers.ChoiceField(choices=Provider.choices, required=False)
    username = serializers.CharField(required=False, allow_blank=True, max_length=60)
    password = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=120,
        write_only=True,
        help_text="Write-only. Omit to keep the stored one.",
    )
    sender = serializers.CharField(required=False, allow_blank=True, max_length=11)
    opt_out_text = serializers.CharField(required=False, allow_blank=True, max_length=80)
    events = EventChangeSerializer(many=True, required=False)


class BalanceSerializer(serializers.Serializer[Any]):
    balance = serializers.CharField(allow_null=True)
    error = serializers.CharField(allow_blank=True)


class TestSmsSerializer(serializers.Serializer[Any]):
    phone = serializers.CharField(max_length=30)


class BulkSmsSerializer(serializers.Serializer[Any]):
    customers = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        max_length=5000,
        help_text="Leave out with `all_active` to text every active customer.",
    )
    all_active = serializers.BooleanField(default=False)
    text = serializers.CharField(max_length=600)
    commercial = serializers.BooleanField(
        default=False,
        help_text="Marketing: only to contacts with consent, with the opt-out line added.",
    )
    dry_run = serializers.BooleanField(default=False, help_text="Count only; send nothing.")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs.get("all_active") and not attrs.get("customers"):
            raise serializers.ValidationError({"customers": "Pick customers, or all of them."})
        return attrs


class BulkResultSerializer(serializers.Serializer[Any]):
    queued = serializers.IntegerField(help_text="Numbers that get (or would get) the message.")
    no_phone = serializers.IntegerField(help_text="Customers with no mobile number.")
    no_consent = serializers.IntegerField(help_text="Customers left out of a commercial send.")


class SmsMessageSerializer(serializers.ModelSerializer[SmsMessage]):
    class Meta:
        model = SmsMessage
        fields = [
            "id",
            "phone",
            "text",
            "event",
            "status",
            "error",
            "subject_type",
            "subject_id",
            "created_at",
            "sent_at",
        ]
        read_only_fields = fields
