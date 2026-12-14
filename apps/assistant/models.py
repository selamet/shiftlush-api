"""F12: the assistant's per-firm switch and the questions it was asked."""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.models import CompanyOwnedModel


class AssistantSettings(CompanyOwnedModel):
    """One row per firm. The assistant stays off until an owner turns it on.

    Turning it on is the firm's decision to send the questions, and the records
    the answers are built from, to the model provider: see the KVKK note in the
    F12 design.
    """

    enabled = models.BooleanField(default=False)

    class Meta:
        db_table = "assistant_settings"
        constraints = [
            models.UniqueConstraint(
                fields=["company"],
                condition=models.Q(is_deleted=False),
                name="uq_assistant_settings_company",
            )
        ]


class AssistantQuestion(CompanyOwnedModel):
    """A question asked, kept for the monthly limit and for a while for support.

    The question, the answer and the sources are blanked after
    `services.RETENTION_DAYS`; the row and its token counts stay for the limit
    and the bill.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assistant_questions"
    )
    question = models.TextField(blank=True)
    answer = models.TextField(blank=True)
    sources = models.JSONField(default=list, blank=True)
    model = models.CharField(max_length=64)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    forgotten = models.BooleanField(default=False)

    class Meta:
        db_table = "assistant_question"
        ordering = ["-created_at", "id"]
        indexes = [models.Index(fields=["company", "created_at"])]
