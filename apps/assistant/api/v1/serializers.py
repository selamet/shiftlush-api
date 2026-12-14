from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.assistant.models import AssistantQuestion, AssistantSettings


class TurnSerializer(serializers.Serializer[Any]):
    role = serializers.ChoiceField(choices=["user", "assistant"])
    content = serializers.CharField(max_length=4000, trim_whitespace=True)


class AskSerializer(serializers.Serializer[Any]):
    question = serializers.CharField(max_length=1000)
    #: The conversation so far, oldest first; only the last few turns are used.
    history = TurnSerializer(many=True, required=False, default=list)


class SourceSerializer(serializers.Serializer[Any]):
    key = serializers.CharField(help_text='The key cited in the answer, e.g. "S1".')
    type = serializers.ChoiceField(choices=["fault", "customer", "planned_visit"])
    id = serializers.UUIDField()
    label = serializers.CharField()  # type: ignore[assignment]


class AnswerSerializer(serializers.ModelSerializer[AssistantQuestion]):
    sources = SourceSerializer(many=True, read_only=True)
    remaining = serializers.SerializerMethodField()

    class Meta:
        model = AssistantQuestion
        fields = ["id", "question", "answer", "sources", "remaining", "created_at"]
        read_only_fields = fields

    def get_remaining(self, obj: AssistantQuestion) -> int:
        return int(self.context.get("remaining", 0))


class AssistantSettingsSerializer(serializers.ModelSerializer[AssistantSettings]):
    configured = serializers.SerializerMethodField(
        help_text="Whether the server has a model provider key at all."
    )
    monthly_limit = serializers.SerializerMethodField()
    used_this_month = serializers.SerializerMethodField()

    class Meta:
        model = AssistantSettings
        fields = ["enabled", "configured", "monthly_limit", "used_this_month"]
        read_only_fields = ["configured", "monthly_limit", "used_this_month"]

    def get_configured(self, obj: AssistantSettings) -> bool:
        from apps.assistant.services import is_configured

        return is_configured()

    def get_monthly_limit(self, obj: AssistantSettings) -> int:
        from apps.assistant.services import monthly_limit

        return monthly_limit()

    def get_used_this_month(self, obj: AssistantSettings) -> int:
        from apps.assistant.services import used_this_month

        return used_this_month(obj.company_id)
