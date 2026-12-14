from __future__ import annotations

from typing import Any, cast

from rest_framework import serializers

from apps.ledger.models import Account, AccountKind, CashAccount, CashKind
from apps.notes.models import Note, NoteEvent, NoteKind, NoteSide, NoteStatus
from core.scheduling import local_today


class StrictMixin:
    """Rejects a field the client sent that this serializer does not declare.

    Copied rather than imported, as in every other app.
    """

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        unknown = set(getattr(self, "initial_data", {})) - set(self.fields)  # type: ignore[attr-defined]
        if unknown:
            raise serializers.ValidationError(dict.fromkeys(sorted(unknown), "unexpected field"))
        validated: dict[str, Any] = super().validate(attrs)  # type: ignore[misc]
        return validated


def _related(model: type[Any], help_text: str, **kwargs: Any) -> Any:
    return serializers.PrimaryKeyRelatedField(
        queryset=model.objects.none(), help_text=help_text, **kwargs
    )


def _scope(fields: dict[str, Any], name: str, queryset: Any) -> None:
    cast(serializers.PrimaryKeyRelatedField[Any], fields[name]).queryset = queryset


class NoteEventSerializer(serializers.ModelSerializer[NoteEvent]):
    by_name = serializers.SerializerMethodField()

    class Meta:
        model = NoteEvent
        fields = ["id", "status", "date", "comment", "by_name", "created_at"]

    def get_by_name(self, event: NoteEvent) -> str:
        user = event.created_by
        return user.full_name if user is not None else ""


class NoteSerializer(serializers.ModelSerializer[Note]):
    party_name = serializers.CharField(source="account.name", read_only=True)
    endorsed_to_name = serializers.SerializerMethodField()
    settled_through_name = serializers.SerializerMethodField()
    events = NoteEventSerializer(many=True, read_only=True)

    class Meta:
        model = Note
        fields = [
            "id",
            "side",
            "kind",
            "number",
            "bank",
            "branch",
            "drawer",
            "account",
            "party_name",
            "amount",
            "currency",
            "date",
            "due_date",
            "status",
            "endorsed_to",
            "endorsed_to_name",
            "settled_through",
            "settled_through_name",
            "note",
            "events",
            "created_at",
        ]
        read_only_fields = fields

    def get_endorsed_to_name(self, note: Note) -> str:
        return note.endorsed_to.name if note.endorsed_to is not None else ""

    def get_settled_through_name(self, note: Note) -> str:
        return note.settled_through.name if note.settled_through is not None else ""


class NoteCreateSerializer(StrictMixin, serializers.Serializer[Any]):
    side = serializers.ChoiceField(choices=NoteSide.choices)
    kind = serializers.ChoiceField(choices=NoteKind.choices)
    number = serializers.CharField(max_length=40)
    bank = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    branch = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    drawer = serializers.CharField(
        max_length=200,
        required=False,
        allow_blank=True,
        default="",
        help_text="Who signed it. The customer's name when omitted on a received note.",
    )
    account = _related(Account, "The customer's account (received) or the supplier's (given).")
    amount = serializers.DecimalField(max_digits=14, decimal_places=2)
    date = serializers.DateField(required=False, default=local_today)
    due_date = serializers.DateField()
    note = serializers.CharField(required=False, allow_blank=True, default="")

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        _scope(
            fields,
            "account",
            Account.objects.filter(
                kind__in=[AccountKind.CUSTOMER, AccountKind.SUPPLIER],
                is_deleted=False,
                is_active=True,
            ),
        )
        return fields


class NoteMoveSerializer(StrictMixin, serializers.Serializer[Any]):
    to = serializers.ChoiceField(
        choices=NoteStatus.choices,
        help_text="Where the note goes; in_hand takes one back from the bank.",
    )
    date = serializers.DateField(required=False, default=local_today)
    cash_account = _related(CashAccount, "For collected or paid: the bank or till.", required=False)
    endorsed_to = _related(Account, "For endorsed: the supplier's account.", required=False)
    comment = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")

    def get_fields(self) -> dict[str, Any]:
        fields = super().get_fields()
        _scope(
            fields,
            "cash_account",
            CashAccount.objects.filter(is_deleted=False, is_active=True).exclude(
                kind=CashKind.NOTES
            ),
        )
        _scope(
            fields,
            "endorsed_to",
            Account.objects.filter(kind=AccountKind.SUPPLIER, is_deleted=False, is_active=True),
        )
        return fields
