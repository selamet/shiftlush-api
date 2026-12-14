"""F11: post project instalments as they fall due, run daily (core/scheduling.py)."""

from __future__ import annotations

from django.tasks import task

from apps.projects.services import post_due
from core.context import system_context
from core.scheduling import local_today


@task
def post_project_instalments() -> int:
    with system_context():
        return post_due(today=local_today())
