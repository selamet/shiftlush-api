"""Spreadsheet import (F13): a template per kind, then preview and commit."""

from __future__ import annotations

import io
from typing import Any

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.onboarding.api.v1.serializers import ImportRequestSerializer, ImportResultSerializer
from apps.onboarding.data.columns import CHOICES, COLUMNS, GUIDE_LINES, GUIDE_TITLE, SHEET_TITLES
from apps.onboarding.importer import (
    KINDS,
    RESOURCES,
    Unreadable,
    header_of,
    read_rows,
    run_import,
)
from core.idempotency import replay_protected
from core.permission_catalogue import WRITE
from core.permissions import may

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _allowed(request: Request, kind: str) -> None:
    if not may(request.user, RESOURCES[kind], WRITE):
        raise PermissionDenied


def template_bytes(kind: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = SHEET_TITLES[kind][:31]
    specs = COLUMNS[kind]
    sheet.append([header_of(title, required) for _, title, _, required in specs])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for index, (_, title, _, _) in enumerate(specs, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = max(14, len(title) + 4)
    guide = book.create_sheet(GUIDE_TITLE)
    for line in GUIDE_LINES:
        guide.append([line])
    guide.append([])
    for _, title, kind_of, _ in specs:
        if kind_of in CHOICES:
            guide.append([title, ", ".join(CHOICES[kind_of])])
    guide.column_dimensions["A"].width = 30
    guide.column_dimensions["B"].width = 90
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class ImportTemplateView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[OpenApiParameter("kind", str, enum=list(KINDS), required=True)],
        responses={(200, XLSX): OpenApiTypes.BINARY},
        description="The empty sheet for one kind, with a second sheet of instructions.",
    )
    def get(self, request: Request) -> HttpResponse:
        kind = request.query_params.get("kind", "")
        if kind not in KINDS:
            raise ValidationError({"kind": [f"One of {', '.join(KINDS)}."]})
        _allowed(request, kind)
        response = HttpResponse(template_bytes(kind), content_type=XLSX)
        response["Content-Disposition"] = f'attachment; filename="shiftlush-{kind}.xlsx"'
        return response


class ImportView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": ImportRequestSerializer},
        responses={200: ImportResultSerializer},
        parameters=[
            OpenApiParameter(
                "Idempotency-Key",
                str,
                OpenApiParameter.HEADER,
                required=False,
                description="A commit retried with the same key is not written twice.",
            )
        ],
        description=(
            "Checks every row of the sheet and, with commit, writes them: all or "
            "nothing. The answer lists each row's values and errors either way."
        ),
    )
    @replay_protected
    def post(self, request: Request) -> Response:
        form = ImportRequestSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        kind = form.validated_data["kind"]
        _allowed(request, kind)
        upload = form.validated_data["file"]
        try:
            rows = read_rows(upload.name or "", upload.read())
            result = run_import(kind, rows, request=request, commit=form.validated_data["commit"])
        except Unreadable as error:
            # Answered rather than refused: the error envelope carries codes,
            # and this is a sentence the office has to read to fix its sheet.
            empty = {"kind": kind, "problem": str(error), "columns": [], "total": 0}
            refused = {**empty, "invalid": 0, "committed": False, "rows": []}
            return Response(ImportResultSerializer(refused).data)
        body: dict[str, Any] = {
            "kind": result.kind,
            "problem": "",
            "columns": result.columns,
            "total": len(result.rows),
            "invalid": result.invalid,
            "committed": result.committed,
            "rows": [
                {"row": row.row, "values": row.values, "errors": row.errors} for row in result.rows
            ],
        }
        return Response(ImportResultSerializer(body).data, status=status.HTTP_200_OK)
