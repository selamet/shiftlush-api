"""F12: ask the assistant, and the firm's switch for it."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.assistant import services
from apps.assistant.api.v1.serializers import (
    AnswerSerializer,
    AskSerializer,
    AssistantSettingsSerializer,
)
from core.permissions import RolePermission
from core.requests import authenticated_company_id, authenticated_user


class AskView(APIView):
    """Answer a question about the firm's records. Read-only; cites its sources."""

    resource = "assistant"
    permission_classes = [RolePermission]

    @extend_schema(request=AskSerializer, responses={200: AnswerSerializer})
    def post(self, request: Request) -> Response:
        form = AskSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        user = authenticated_user(request)
        asked = services.ask(
            user=user,
            question=form.validated_data["question"],
            history=form.validated_data["history"],
        )
        remaining = max(
            services.monthly_limit() - services.used_this_month(authenticated_company_id(request)),
            0,
        )
        return Response(AnswerSerializer(asked, context={"remaining": remaining}).data)


class AssistantSettingsView(APIView):
    """Whether the firm uses the assistant, and how much of the month's limit is used."""

    resource = "assistant_settings"
    permission_classes = [RolePermission]

    @extend_schema(responses={200: AssistantSettingsSerializer})
    def get(self, request: Request) -> Response:
        row = services.settings_for(authenticated_company_id(request))
        return Response(AssistantSettingsSerializer(row).data)

    @extend_schema(
        request=AssistantSettingsSerializer, responses={200: AssistantSettingsSerializer}
    )
    def patch(self, request: Request) -> Response:
        row = services.settings_for(authenticated_company_id(request))
        form = AssistantSettingsSerializer(row, data=request.data, partial=True)
        form.is_valid(raise_exception=True)
        form.save(updated_by=authenticated_user(request))
        return Response(AssistantSettingsSerializer(row).data)
