"""F11: installation and modernisation projects."""

from __future__ import annotations

from typing import Any

import django_filters
from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from apps.projects import services
from apps.projects.api.v1.serializers import (
    HandoverSerializer,
    ProjectCancelSerializer,
    ProjectSerializer,
    ProjectUpdateSerializer,
    ProjectWriteSerializer,
    StepWriteSerializer,
)
from apps.projects.models import Project, ProjectKind, ProjectStage, ProjectStatus
from core.error_codes import ErrorCode
from core.exceptions import Conflict
from core.idempotency import ReplayProtectedCreate
from core.permissions import RolePermission
from core.requests import authenticated_user

IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    str,
    OpenApiParameter.HEADER,
    required=True,
    description="The same key with the same body answers what the first request did.",
)


class ProjectFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=ProjectStatus.choices)
    stage = django_filters.MultipleChoiceFilter(choices=ProjectStage.choices)
    kind = django_filters.ChoiceFilter(choices=ProjectKind.choices)
    customer = django_filters.UUIDFilter(field_name="customer_id")

    class Meta:
        model = Project
        fields = ["status", "stage", "kind", "customer"]


class ProjectViewSet(
    ReplayProtectedCreate,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet[Project],
):
    """New lifts and modernisations, from the quote to the handover."""

    resource = "projects"
    permission_classes = [RolePermission]
    serializer_class = ProjectSerializer
    filterset_class = ProjectFilter
    ordering = ["-created_at", "id"]
    idempotency_key_required = True
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self) -> QuerySet[Project]:
        return (
            Project.objects.filter(is_deleted=False)
            .select_related("customer", "building", "manager", "elevator")
            .prefetch_related("steps__responsible", "instalments")
        )

    def _read(self, project: Project, code: int = status.HTTP_200_OK) -> Response:
        return Response(ProjectSerializer(self.get_queryset().get(pk=project.pk)).data, status=code)

    @extend_schema(
        request=ProjectWriteSerializer,
        responses={201: ProjectSerializer},
        parameters=[IDEMPOTENCY_KEY],
    )
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """A project with its stages and, optionally, its payment schedule."""
        form = ProjectWriteSerializer(data=request.data, context={"request": request})
        form.is_valid(raise_exception=True)
        data = dict(form.validated_data)
        instalments = data.pop("instalments", [])
        project = services.create(
            data=data, instalments=instalments, by=authenticated_user(request)
        )
        return self._read(project, status.HTTP_201_CREATED)

    @extend_schema(request=ProjectUpdateSerializer, responses={200: ProjectSerializer})
    def partial_update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        project = self.get_object()
        if project.status != ProjectStatus.ACTIVE:
            raise Conflict(ErrorCode.PROJECT_CLOSED)
        form = ProjectUpdateSerializer(
            project, data=request.data, partial=True, context={"request": request}
        )
        form.is_valid(raise_exception=True)
        form.save(updated_by=authenticated_user(request))
        return self._read(project)

    @extend_schema(exclude=True)
    def update(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return self.partial_update(request, *args, **kwargs)

    @extend_schema(request=None, responses={200: ProjectSerializer})
    @action(detail=True, methods=["post"])
    def advance(self, request: Request, pk: str | None = None) -> Response:
        """Close the current stage and open the next."""
        project = services.advance(self.get_object(), by=authenticated_user(request))
        return self._read(project)

    @extend_schema(request=StepWriteSerializer, responses={200: ProjectSerializer})
    @action(detail=True, methods=["post"])
    def step(self, request: Request, pk: str | None = None) -> Response:
        """Plan a stage: its date, the person on it, a note."""
        project = self.get_object()
        form = StepWriteSerializer(data=request.data, context={"request": request})
        form.is_valid(raise_exception=True)
        data = dict(form.validated_data)
        services.update_step(
            project, stage=data.pop("stage"), by=authenticated_user(request), **data
        )
        return self._read(project)

    @extend_schema(request=HandoverSerializer, responses={200: ProjectSerializer})
    @action(detail=True, methods=["post"])
    def handover(self, request: Request, pk: str | None = None) -> Response:
        """The lift is delivered and becomes an elevator in the building."""
        form = HandoverSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        project = services.handover(
            self.get_object(), by=authenticated_user(request), lift=dict(form.validated_data)
        )
        return self._read(project)

    @extend_schema(request=ProjectCancelSerializer, responses={200: ProjectSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request: Request, pk: str | None = None) -> Response:
        """Stop the project; posted instalments are reversed."""
        form = ProjectCancelSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        project = services.cancel(
            self.get_object(),
            reason=form.validated_data["reason"],
            by=authenticated_user(request),
        )
        return self._read(project)
