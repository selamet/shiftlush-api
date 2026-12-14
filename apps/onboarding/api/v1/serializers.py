from __future__ import annotations

from typing import Any

from rest_framework import serializers

from apps.onboarding.importer import KINDS


class ImportRequestSerializer(serializers.Serializer[Any]):
    kind = serializers.ChoiceField(choices=KINDS)
    file = serializers.FileField(help_text="Excel (.xlsx) or CSV, the header on the first row.")
    commit = serializers.BooleanField(
        default=False,
        help_text="False previews: every row is checked and nothing is kept.",
    )


class ImportCellErrorSerializer(serializers.Serializer[Any]):
    column = serializers.CharField(help_text="The column's header; empty for the whole row.")
    message = serializers.CharField()


class ImportRowSerializer(serializers.Serializer[Any]):
    row = serializers.IntegerField(help_text="The row's number in the sheet, the header being 1.")
    values = serializers.DictField(child=serializers.CharField(allow_blank=True))
    errors = ImportCellErrorSerializer(many=True)  # type: ignore[assignment]


class ImportResultSerializer(serializers.Serializer[Any]):
    kind = serializers.ChoiceField(choices=KINDS)
    problem = serializers.CharField(
        allow_blank=True,
        help_text="Why the file itself could not be read, in Turkish; empty when it was.",
    )
    columns = serializers.ListField(child=serializers.CharField())
    total = serializers.IntegerField()
    invalid = serializers.IntegerField()
    committed = serializers.BooleanField(
        help_text="True only when every row was valid and the caller asked to commit."
    )
    rows = ImportRowSerializer(many=True)
