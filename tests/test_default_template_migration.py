"""Migration 0006: every existing firm gets the default maintenance form, once."""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.maintenance.data.default_template import DEFAULT_PERIODS
from apps.users.services import register_company

BEFORE = ("maintenance", "0005_checklist_template")
AFTER = ("maintenance", "0006_seed_default_templates")


def migrate_to(target: tuple[str, str]) -> Any:
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps


def migrate_to_latest() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def make_company(name: str) -> Any:
    company, _ = register_company(
        legal_name=f"{name} Ltd",
        display_name=name,
        first_name=name,
        last_name="Owner",
        email=f"{name.lower()}@example.com",
        password="correct-horse-battery",
    )
    return company


def counts(apps: Any, company_id: Any) -> tuple[int, int]:
    template = apps.get_model("maintenance", "ChecklistTemplate")
    item = apps.get_model("maintenance", "ChecklistTemplateItem")
    return (
        template.objects.filter(company_id=company_id, is_deleted=False).count(),
        item.objects.filter(company_id=company_id).count(),
    )


@pytest.mark.django_db(transaction=True)
def test_the_migration_seeds_existing_firms_once():
    try:
        first = make_company("First")
        second = make_company("Second")
        old_apps = migrate_to(BEFORE)
        template = old_apps.get_model("maintenance", "ChecklistTemplate")
        # Registration already seeded both; strip one so the migration has work,
        # and leave the other to prove a firm with a live form is skipped.
        item = old_apps.get_model("maintenance", "ChecklistTemplateItem")
        period = old_apps.get_model("maintenance", "ChecklistPeriod")
        item.objects.filter(company_id=second.id).delete()
        period.objects.filter(company_id=second.id).delete()
        template.objects.filter(company_id=second.id).delete()
        assert counts(old_apps, second.id) == (0, 0)

        new_apps = migrate_to(AFTER)
        assert counts(new_apps, first.id) == (1, 66)
        assert counts(new_apps, second.id) == (1, 66)

        migrate_to(BEFORE)
        again = migrate_to(AFTER)
        assert counts(again, first.id) == (1, 66)
        assert counts(again, second.id) == (1, 66)
    finally:
        migrate_to_latest()


def test_frozen_migration_data_matches_the_default():
    migration = importlib.import_module("apps.maintenance.migrations.0006_seed_default_templates")
    assert tuple(migration.FROZEN_PERIODS) == DEFAULT_PERIODS
