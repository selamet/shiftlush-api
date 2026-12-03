from __future__ import annotations

from django.conf import settings
from django.db.models import Q, QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from apps.attachments.api.v1.permissions import AttachmentPermission
from apps.attachments.api.v1.serializers import (
    AttachmentConfirmSerializer,
    AttachmentSerializer,
    DownloadUrlSerializer,
    UploadUrlRequestSerializer,
    UploadUrlResponseSerializer,
)
from apps.attachments.models import Attachment, AttachmentCategory, ObjectType
from apps.attachments.services import confirm_upload, download_url, prepare_upload
from apps.users.models import Role
from core.error_codes import ErrorCode
from core.exceptions import Conflict
from core.filters import TenantFilterSet
from core.idempotency import ReplayProtectedCreate, replay_exempt
from core.requests import authenticated_company_id, authenticated_user


class AttachmentFilter(TenantFilterSet):
    class Meta:
        model = Attachment
        # The question this endpoint is nearly always asked: what is attached to
        # this record.
        fields = ["object_type", "object_id", "category"]


class AttachmentViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    GenericViewSet[Attachment],
):
    """Files, without the bytes.

    There is no update: a file is not edited, it is replaced. Correcting one
    means uploading the new version and deleting the old, which leaves both in
    the audit trail — where a silent overwrite would leave neither.
    """

    resource = "attachment"
    serializer_class = AttachmentSerializer
    permission_classes = [AttachmentPermission]
    filterset_class = AttachmentFilter
    ordering = ["-created_at", "-id"]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def perform_destroy(self, instance: Attachment) -> None:
        # A visit's signature is what the building agreed to; it is kept for
        # good, by every role (visit signature spec). Everything else deletes
        # as before.
        if instance.category in (
            AttachmentCategory.SIGNATURE,
            AttachmentCategory.TECHNICIAN_SIGNATURE,
        ):
            raise Conflict(ErrorCode.SIGNATURE_CANNOT_BE_DELETED)
        # A monthly report's PDF is the report: without it the report can be
        # neither sent nor read. It is replaced only by rendering it again.
        if instance.category == AttachmentCategory.MONTHLY_REPORT:
            raise Conflict(ErrorCode.REPORT_FILE_CANNOT_BE_DELETED)
        super().perform_destroy(instance)

    def get_queryset(self) -> QuerySet[Attachment]:
        queryset = Attachment.objects.select_related("uploaded_by")
        user = self.request.user
        if getattr(user, "role", None) == Role.TECHNICIAN:
            queryset = queryset.filter(self._visible_to_technician(user))
        return queryset

    @staticmethod
    def _visible_to_technician(user: object) -> Q:
        """A technician sees the files of the customers they are assigned to.

        The polymorphic pair cannot be joined, so each type is narrowed by its
        own subquery. Without this the tenant filter alone would show a
        technician every document in the firm, including contracts for customers
        they have never visited — the company boundary holds, the assignment
        boundary does not.
        """
        from apps.contracts.models import Contract
        from apps.elevators.models import Elevator
        from apps.faults.models import Fault
        from apps.inspections.models import Inspection
        from apps.properties.models import Building

        assigned = user.customer_assignments.values_list("customer_id", flat=True)  # type: ignore[attr-defined]
        # The monthly report is the office's account to the customer, not a
        # field document: it stays out of a technician's reach entirely.
        return ~Q(category=AttachmentCategory.MONTHLY_REPORT) & (
            Q(object_type=ObjectType.CUSTOMER, object_id__in=assigned)
            | Q(
                object_type=ObjectType.BUILDING,
                object_id__in=Building.objects.filter(customer_id__in=assigned).values("id"),
            )
            | Q(
                object_type=ObjectType.ELEVATOR,
                object_id__in=Elevator.objects.filter(building__customer_id__in=assigned).values(
                    "id"
                ),
            )
            | Q(
                object_type=ObjectType.CONTRACT,
                object_id__in=Contract.objects.filter(customer_id__in=assigned).values("id"),
            )
            # The same faults the fault list shows them: those of their customers.
            | Q(
                object_type=ObjectType.FAULT,
                object_id__in=Fault.objects.filter(
                    elevator__building__customer_id__in=assigned
                ).values("id"),
            )
            # And the inspection reports of their customers' lifts (M5).
            | Q(
                object_type=ObjectType.INSPECTION,
                object_id__in=Inspection.objects.filter(
                    elevator__building__customer_id__in=assigned
                ).values("id"),
            )
        )

    @extend_schema(
        request=UploadUrlRequestSerializer,
        responses={200: UploadUrlResponseSerializer},
    )
    @action(detail=False, methods=["post"], url_path="upload-url")
    def upload_url(self, request: Request) -> Response:
        """Ask for permission to upload, then upload straight to storage.

        No record is created here. A row for a file that was never uploaded is
        worse than no row: it appears in lists, it cannot be downloaded, and
        nothing ever cleans it up.
        """
        form = UploadUrlRequestSerializer(data=request.data)
        form.is_valid(raise_exception=True)

        ticket = prepare_upload(company_id=authenticated_company_id(request), **form.validated_data)
        return Response(UploadUrlResponseSerializer(ticket).data)

    @extend_schema(request=AttachmentConfirmSerializer, responses={201: AttachmentSerializer})
    # Exempt from replay protection, and marked as such rather than merely left
    # undecorated: this call is idempotent by nature. A storage key identifies
    # exactly one object, so confirm_upload returns the existing record instead
    # of making a second one, with or without the header.
    @replay_exempt
    def create(self, request: Request) -> Response:
        """Confirm an upload that has already landed.

        Retrying is safe: a storage key names one object, so a second
        confirmation returns the record the first one made.
        """
        form = AttachmentConfirmSerializer(data=request.data)
        form.is_valid(raise_exception=True)

        attachment = confirm_upload(
            company_id=authenticated_company_id(request),
            uploaded_by=authenticated_user(request),
            **form.validated_data,
        )
        return Response(AttachmentSerializer(attachment).data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={200: DownloadUrlSerializer})
    @action(detail=True, methods=["get"], url_path="download-url")
    def download_url(self, request: Request, pk: str | None = None) -> Response:
        """A URL that works for a few minutes and only for this file.

        The bucket is never public. Every read is a fresh signature, which is
        also why these URLs are not worth caching or embedding anywhere.
        """
        return download_url_response(self.get_object())


def download_url_response(attachment: Attachment) -> Response:
    """The answer of every endpoint that hands out one file's download URL."""
    return Response(
        DownloadUrlSerializer(
            {
                "download_url": download_url(attachment),
                "expires_in": settings.DOWNLOAD_URL_TTL_SECONDS,
            }
        ).data
    )
