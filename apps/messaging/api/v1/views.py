"""SMS settings, balance, a test message, bulk sends and the log (F7)."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.companies.models import Company
from apps.customers.models import Customer
from apps.messaging import services
from apps.messaging.api.v1.serializers import (
    BalanceSerializer,
    BulkResultSerializer,
    BulkSmsSerializer,
    MessagingSettingsSerializer,
    MessagingSettingsWriteSerializer,
    SmsMessageSerializer,
    TestSmsSerializer,
)
from apps.messaging.models import SmsEvent, SmsMessage
from apps.messaging.providers import ProviderError, provider_for
from core.error_codes import ErrorCode
from core.exceptions import BadRequest
from core.idempotency import replay_protected
from core.permissions import RolePermission
from core.requests import authenticated_company_id, authenticated_user

IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=False,
    description="A send retried with the same key is not sent twice.",
)


class MessagingSettingsView(APIView):
    resource = "messaging"
    permission_classes = [RolePermission]

    @extend_schema(responses={200: MessagingSettingsSerializer})
    def get(self, request: Request) -> Response:
        account = services.settings_for(authenticated_company_id(request))
        return Response(MessagingSettingsSerializer(account).data)

    @extend_schema(
        request=MessagingSettingsWriteSerializer, responses={200: MessagingSettingsSerializer}
    )
    def patch(self, request: Request) -> Response:
        form = MessagingSettingsWriteSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        values = dict(form.validated_data)
        with transaction.atomic():
            account = services.settings_for(authenticated_company_id(request))
            for name in ("provider", "username", "password", "sender", "opt_out_text"):
                if name in values:
                    setattr(account, name, values[name].strip())
            enabled = dict(account.enabled or {})
            templates = dict(account.templates or {})
            for change in values.get("events", []):
                event = change["event"]
                if "enabled" in change:
                    enabled[event] = change["enabled"]
                if "template" in change:
                    if change["template"].strip():
                        templates[event] = change["template"].strip()
                    else:
                        templates.pop(event, None)
            account.enabled, account.templates = enabled, templates
            account.updated_by = authenticated_user(request)
            account.save()
        return Response(MessagingSettingsSerializer(account).data)


class BalanceView(APIView):
    resource = "messaging"
    permission_classes = [RolePermission]

    @extend_schema(responses={200: BalanceSerializer})
    def get(self, request: Request) -> Response:
        account = services.settings_for(authenticated_company_id(request))
        try:
            balance: str | None = provider_for(account).balance(account)
            error = ""
        except ProviderError as problem:
            balance, error = None, str(problem)
        return Response({"balance": balance, "error": error})


class TestSmsView(APIView):
    resource = "messaging"
    permission_classes = [RolePermission]

    @extend_schema(
        request=TestSmsSerializer,
        responses={201: SmsMessageSerializer},
        parameters=[IDEMPOTENCY_KEY],
        description="Sends one message to the given number, whatever the switches say.",
    )
    @replay_protected
    def post(self, request: Request) -> Response:
        form = TestSmsSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        phone = services.mobile(form.validated_data["phone"])
        if phone is None:
            raise BadRequest(ErrorCode.INVALID_PHONE)
        company_id = authenticated_company_id(request)
        account = services.settings_for(company_id)
        if account.provider == "none":
            raise BadRequest(ErrorCode.SMS_NOT_SET_UP)
        user = authenticated_user(request)
        message = services.queue(
            company_id=company_id,
            phone=phone,
            text=f"{Company.objects.get(pk=company_id).display_name}: SMS ayarlariniz calisiyor.",
            event=SmsEvent.TEST,
            by=user,
        )
        return Response(SmsMessageSerializer(message).data, status=status.HTTP_201_CREATED)


class BulkSmsView(APIView):
    resource = "messaging"
    permission_classes = [RolePermission]

    @extend_schema(
        request=BulkSmsSerializer,
        responses={200: BulkResultSerializer},
        parameters=[IDEMPOTENCY_KEY],
        description=(
            "Texts the picked customers' primary contacts. A service message "
            "needs no consent; a commercial one goes only to contacts who gave "
            "it, with the firm's opt-out line."
        ),
    )
    @replay_protected
    def post(self, request: Request) -> Response:
        form = BulkSmsSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        values = form.validated_data
        company_id = authenticated_company_id(request)
        account = services.settings_for(company_id)
        if account.provider == "none" and not values["dry_run"]:
            raise BadRequest(ErrorCode.SMS_NOT_SET_UP)
        if values["commercial"] and not account.opt_out_text:
            raise BadRequest(ErrorCode.SMS_OPT_OUT_MISSING)
        customers: Any = Customer.objects.prefetch_related("contacts")
        if values["all_active"]:
            customers = customers.filter(is_active=True)
        else:
            customers = customers.filter(pk__in=values["customers"])
        result = services.send_bulk(
            company_id=company_id,
            customers=customers,
            text=values["text"],
            commercial=values["commercial"],
            by=authenticated_user(request),
            dry_run=values["dry_run"],
        )
        return Response(BulkResultSerializer(result).data)


class SmsMessageViewSet(mixins.ListModelMixin, viewsets.GenericViewSet[SmsMessage]):
    """Every message the firm sent or tried to, newest first."""

    resource = "messaging"
    permission_classes = [RolePermission]
    serializer_class = SmsMessageSerializer
    filterset_fields = ["event", "status"]

    def get_queryset(self) -> QuerySet[SmsMessage]:
        return SmsMessage.objects.filter(is_deleted=False)
