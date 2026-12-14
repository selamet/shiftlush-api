"""F12: blank old questions and answers, run daily (core/scheduling.py)."""

from __future__ import annotations

from django.tasks import task

from apps.assistant.services import forget_old_questions
from core.context import system_context


@task
def forget_assistant_questions() -> int:
    with system_context():
        return forget_old_questions()
