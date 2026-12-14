"""Visit and answer fields for the maintenance form, and labels on legacy answers."""

from __future__ import annotations

from datetime import time
from typing import Any

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.maintenance.models import (
    ChecklistItem,
    ChecklistResult,
    MaintenanceVisit,
    MaintenanceVisitItem,
    VisitStatus,
)
from core.context import company_context
from core.scheduling import local_today
from tests.test_maintenance_visits import visit_fixture  # noqa: F401

BEFORE = ("maintenance", "0007_visit_form_fields")
AFTER = ("maintenance", "0008_backfill_legacy_item_labels")


def make_visit(company, owner, elevator, contract, **extra: Any) -> MaintenanceVisit:
    return MaintenanceVisit.objects.create(
        company=company,
        elevator=elevator,
        contract=contract,
        technician=owner,
        visit_date=local_today(),
        status=VisitStatus.COMPLETED,
        **extra,
    )


def first_template_item(company):
    from apps.maintenance.models import ChecklistTemplateItem

    return ChecklistTemplateItem.objects.filter(company_id=company.id).first()


class TestAnswerConstraints:
    def test_an_answer_needs_an_item_or_a_template_item(self, visit_fixture):  # noqa: F811
        company, owner, elevator, contract = visit_fixture
        with company_context(company.id):
            visit = make_visit(company, owner, elevator, contract)
            tpl = first_template_item(company)
            with pytest.raises(IntegrityError), transaction.atomic():
                MaintenanceVisitItem.objects.create(
                    company=company, visit=visit, result=ChecklistResult.OK
                )
            with pytest.raises(IntegrityError), transaction.atomic():
                MaintenanceVisitItem.objects.create(
                    company=company,
                    visit=visit,
                    item=ChecklistItem.BRAKE_SYSTEM,
                    template_item=tpl,
                    result=ChecklistResult.OK,
                )
            MaintenanceVisitItem.objects.create(
                company=company,
                visit=visit,
                template_item=tpl,
                label=tpl.label,
                result=ChecklistResult.OK,
            )

    def test_one_answer_per_template_item(self, visit_fixture):  # noqa: F811
        company, owner, elevator, contract = visit_fixture
        with company_context(company.id):
            visit = make_visit(company, owner, elevator, contract)
            tpl = first_template_item(company)
            kwargs = {
                "company": company,
                "visit": visit,
                "template_item": tpl,
                "result": ChecklistResult.OK,
            }
            MaintenanceVisitItem.objects.create(**kwargs)
            with pytest.raises(IntegrityError), transaction.atomic():
                MaintenanceVisitItem.objects.create(**kwargs)

    def test_finished_before_started_is_refused(self, visit_fixture):  # noqa: F811
        company, owner, elevator, contract = visit_fixture
        with company_context(company.id):
            with pytest.raises(IntegrityError), transaction.atomic():
                make_visit(
                    company,
                    owner,
                    elevator,
                    contract,
                    started_at=time(10, 0),
                    finished_at=time(9, 0),
                )
            make_visit(
                company, owner, elevator, contract, started_at=time(9, 0), finished_at=time(10, 0)
            )
            make_visit(company, owner, elevator, contract, finished_at=time(9, 0))


def migrate_to(target: tuple[str, str]) -> Any:
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps


def migrate_to_latest() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_backfill_labels_legacy_answers(visit_fixture):  # noqa: F811
    company, owner, elevator, contract = visit_fixture
    try:
        old_apps = migrate_to(BEFORE)
        visit_model = old_apps.get_model("maintenance", "MaintenanceVisit")
        item_model = old_apps.get_model("maintenance", "MaintenanceVisitItem")
        visit = visit_model.objects.create(
            company_id=company.id,
            elevator_id=elevator.id,
            contract_id=contract.id,
            technician_id=owner.id,
            visit_date=local_today(),
            status="completed",
        )
        item_model.objects.create(
            company_id=company.id, visit_id=visit.id, item="brake_system", result="ok"
        )
        item_model.objects.create(
            company_id=company.id, visit_id=visit.id, item="earthing_grounding", result="ok"
        )

        new_apps = migrate_to(AFTER)
        rows = {
            r.item: r
            for r in new_apps.get_model("maintenance", "MaintenanceVisitItem").objects.all()
        }
        assert (rows["brake_system"].label, rows["brake_system"].section) == (
            "Fren sistemi",
            "Bakım",
        )
        assert rows["brake_system"].order == 1
        assert (rows["earthing_grounding"].label, rows["earthing_grounding"].order) == (
            "Topraklama",
            16,
        )
    finally:
        migrate_to_latest()
