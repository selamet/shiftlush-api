"""F10: forget raw positions after the retention window, run daily (core/scheduling.py)."""

from __future__ import annotations

from django.tasks import task

from apps.checkins.services import forget_positions
from core.context import system_context


@task
def forget_check_in_positions() -> int:
    with system_context():
        return forget_positions()
