"""F11: creating a project, walking its stages, posting its instalments, handing it over."""

from __future__ import annotations

from datetime import date as Date
from decimal import Decimal
from typing import Any

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.elevators.models import Elevator
from apps.elevators.services import save_with_qr_token
from apps.ledger.models import Direction, MovementSource
from apps.ledger.posting import post, reverse_document
from apps.ledger.services import account_for_customer
from apps.projects.models import (
    STAGES,
    Project,
    ProjectInstalment,
    ProjectStage,
    ProjectStatus,
    ProjectStep,
)
from apps.users.models import User
from core.error_codes import ErrorCode
from core.exceptions import Conflict
from core.scheduling import local_today


def _open(project: Project) -> Project:
    locked = Project.objects.select_for_update().get(pk=project.pk)
    if locked.status != ProjectStatus.ACTIVE:
        raise Conflict(ErrorCode.PROJECT_CLOSED)
    return locked


@transaction.atomic
def create(*, data: dict[str, Any], instalments: list[dict[str, Any]], by: User) -> Project:
    customer, building = data["customer"], data["building"]
    if building.customer_id != customer.pk:
        raise Conflict(ErrorCode.BUILDING_CUSTOMER_MISMATCH)
    total = sum((Decimal(row["amount"]) for row in instalments), Decimal("0"))
    if instalments and total != Decimal(data.get("amount") or 0):
        raise ValidationError({"instalments": ["The instalments must add up to the amount."]})
    project = Project.objects.create(
        company_id=customer.company_id, created_by=by, updated_by=by, **data
    )
    ProjectStep.objects.bulk_create(
        [
            ProjectStep(
                company_id=project.company_id,
                project=project,
                stage=stage,
                position=index,
                created_by=by,
                updated_by=by,
            )
            for index, stage in enumerate(STAGES)
        ]
    )
    ProjectInstalment.objects.bulk_create(
        [
            ProjectInstalment(
                company_id=project.company_id,
                project=project,
                created_by=by,
                updated_by=by,
                **row,
            )
            for row in instalments
        ]
    )
    return project


@transaction.atomic
def advance(project: Project, *, by: User, today: Date | None = None) -> Project:
    """Close the current stage and open the next. Handover has its own action."""
    project = _open(project)
    index = STAGES.index(project.stage)
    if index + 1 >= len(STAGES):
        raise Conflict(ErrorCode.PROJECT_STAGE_NOT_ALLOWED)
    ProjectStep.objects.filter(project=project, stage=project.stage).update(
        done_on=today or local_today(), updated_by=by
    )
    project.stage = STAGES[index + 1]
    project.updated_by = by
    project.save(update_fields=["stage", "updated_by", "updated_at"])
    return project


@transaction.atomic
def update_step(project: Project, *, stage: str, by: User, **fields: Any) -> ProjectStep:
    project = _open(project)
    step = ProjectStep.objects.get(project=project, stage=stage)
    for name, value in fields.items():
        setattr(step, name, value)
    step.updated_by = by
    step.save()
    return step


@transaction.atomic
def handover(project: Project, *, by: User, lift: dict[str, Any]) -> Project:
    """The lift is delivered: it becomes (or updates) an Elevator in the building."""
    project = _open(project)
    if project.stage != ProjectStage.HANDOVER:
        raise Conflict(ErrorCode.PROJECT_STAGE_NOT_ALLOWED)
    today = local_today()
    fields = {
        "installation_date": lift.get("installation_date") or today,
        "commissioning_date": lift.get("commissioning_date") or today,
        **{key: value for key, value in lift.items() if value not in (None, "")},
    }
    if project.elevator_id:
        elevator = Elevator.objects.get(pk=project.elevator_id)
        for name, value in fields.items():
            setattr(elevator, name, value)
        elevator.updated_by = by
        elevator.save()
    else:
        elevator = save_with_qr_token(
            lambda token: Elevator.objects.create(
                company_id=project.company_id,
                building=project.building,
                qr_token=token,
                created_by=by,
                updated_by=by,
                **fields,
            )
        )
    ProjectStep.objects.filter(project=project, stage=ProjectStage.HANDOVER).update(
        done_on=today, updated_by=by
    )
    project.elevator = elevator
    project.status = ProjectStatus.HANDED_OVER
    project.handed_over_on = today
    project.updated_by = by
    project.save(update_fields=["elevator", "status", "handed_over_on", "updated_by", "updated_at"])
    return project


@transaction.atomic
def cancel(project: Project, *, reason: str, by: User) -> Project:
    """Stop the project; whatever its instalments posted is reversed."""
    project = _open(project)
    today = local_today()
    for instalment in project.instalments.filter(posted_on__isnull=False):
        reverse_document(instalment, date=today, by=by)
    project.status = ProjectStatus.CANCELLED
    project.cancel_reason = reason
    project.updated_by = by
    project.save(update_fields=["status", "cancel_reason", "updated_by", "updated_at"])
    return project


def post_instalment(instalment: ProjectInstalment, *, today: Date, by: User | None) -> None:
    with transaction.atomic():
        locked = ProjectInstalment.objects.select_for_update().get(pk=instalment.pk)
        if locked.posted_on is not None:
            return
        project = locked.project
        post(
            account=account_for_customer(project.customer, project.currency),
            cash_account=None,
            direction=Direction.DEBIT,
            cash_direction=None,
            amount=Decimal(locked.amount),
            currency=project.currency,
            date=today,
            source=MovementSource.PROJECT,
            document=locked,
            description=f"{project.title} - {locked.label}"[:255],
            by=by,
        )
        locked.posted_on = today
        locked.save(update_fields=["posted_on", "updated_at"])


def post_due(*, today: Date) -> int:
    """Every instalment that has fallen due on a live project. Every firm in scope."""
    due = ProjectInstalment.objects.filter(
        is_deleted=False,
        posted_on__isnull=True,
        due_date__lte=today,
        project__status__in=[ProjectStatus.ACTIVE, ProjectStatus.HANDED_OVER],
    ).select_related("project__customer")
    count = 0
    for instalment in due.order_by("due_date", "id"):
        post_instalment(instalment, today=today, by=None)
        count += 1
    return count
