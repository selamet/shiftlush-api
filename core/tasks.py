"""Background tasks that belong to infrastructure rather than to one app."""

from __future__ import annotations

from django.core.management import call_command
from django.tasks import task, task_backends

from core.idempotency import purge_expired_keys


@task
def purge_idempotency_keys() -> int:
    return purge_expired_keys()


@task
def prune_task_results() -> None:
    """Drop finished task results: successes after 7 days, failures after 30.

    Failures are kept longer because they are the ones somebody comes looking
    for. Only the database backend stores results; on the immediate backend
    used locally and in tests there is nothing to prune.

    The claims of interval jobs go after 7 days too: one every few minutes
    adds up, and an old slot is never claimed again. Daily claims are kept,
    one row a day per job.
    """
    from django_tasks_db import DatabaseBackend

    prune_interval_claims()
    if not isinstance(task_backends["default"], DatabaseBackend):
        return
    call_command("prune_db_task_results", min_age_days=7, failed_min_age_days=30)


def prune_interval_claims(days: int = 7) -> int:
    """Delete interval jobs' claims older than `days`. Returns how many went.

    An interval claim's period carries a time ("2026-12-13T21:15"); a daily
    one is a bare date, and is left alone.
    """
    from datetime import timedelta

    from django.utils import timezone

    from core.models import ScheduledRun

    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = ScheduledRun.objects.filter(period__contains="T", created_at__lt=cutoff).delete()
    return deleted
