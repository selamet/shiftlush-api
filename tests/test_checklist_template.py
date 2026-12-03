"""The firm's maintenance checklist template: periods, items and cumulation."""

from __future__ import annotations

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.maintenance.data.default_template import DEFAULT_PERIODS, DEFAULT_TEMPLATE_NAME
from apps.maintenance.models import ChecklistPeriod, ChecklistTemplate, ChecklistTemplateItem
from apps.maintenance.templates import cumulative_items, seed_default_template
from apps.users.services import register_company
from core.context import company_context


def clear_template(company) -> None:
    """Remove the default form a new firm starts with, for tests that build their own."""
    ChecklistTemplateItem.unscoped.filter(company=company).delete()
    ChecklistPeriod.unscoped.filter(company=company).delete()
    ChecklistTemplate.unscoped.filter(company=company).delete()


def make_company(tag: str, *, keep_default: bool = False):
    company, _owner = register_company(
        legal_name=f"Firm {tag} Ltd",
        display_name=f"Firm {tag}",
        first_name=tag,
        last_name="Owner",
        email=f"{tag.lower()}@example.com",
        password="correct-horse-battery",
    )
    if not keep_default:
        clear_template(company)
    return company


@pytest.fixture
def firm(db):
    return make_company("A")


@pytest.fixture
def template(firm):
    with company_context(firm.id):
        return ChecklistTemplate.objects.create(company=firm, name="Standard")


def add_period(firm, template, months, name=None):
    with company_context(firm.id):
        return ChecklistPeriod.objects.create(
            company=firm, template=template, name=name or f"{months}M", months=months
        )


def add_item(firm, period, label, order=1, **extra):
    with company_context(firm.id):
        return ChecklistTemplateItem.objects.create(
            company=firm, period=period, label=label, order=order, **extra
        )


def test_one_live_template_per_company(firm, template):
    with company_context(firm.id), pytest.raises(IntegrityError), transaction.atomic():
        ChecklistTemplate.objects.create(company=firm, name="Second")


def test_a_deleted_template_frees_the_slot(firm, template):
    with company_context(firm.id):
        template.delete()
        ChecklistTemplate.objects.create(company=firm, name="Second")


def test_templates_are_tenant_scoped(firm, template):
    other = make_company("B")
    with company_context(other.id):
        assert ChecklistTemplate.objects.count() == 0
        ChecklistTemplate.objects.create(company=other, name="Theirs")
    with company_context(firm.id):
        assert list(ChecklistTemplate.objects.values_list("name", flat=True)) == ["Standard"]


def test_two_live_periods_cannot_share_months(firm, template):
    add_period(firm, template, 6)
    with pytest.raises(IntegrityError), transaction.atomic():
        add_period(firm, template, 6, name="Again")


def test_an_archived_period_frees_its_months(firm, template):
    old = add_period(firm, template, 6)
    with company_context(firm.id):
        old.archived_at = timezone.now()
        old.save()
    add_period(firm, template, 6, name="New")


@pytest.mark.parametrize("months", [0, 61])
def test_months_must_be_between_1_and_60(firm, template, months):
    with pytest.raises(IntegrityError), transaction.atomic():
        add_period(firm, template, months)


def test_cumulative_items_for_six_months(firm, template):
    periods = {m: add_period(firm, template, m) for m in (12, 1, 6, 3)}
    for m, period in periods.items():
        add_item(firm, period, f"{m}-b", order=2)
        add_item(firm, period, f"{m}-a", order=1)
    with company_context(firm.id):
        labels = [i.label for i in cumulative_items(periods[6])]
    assert labels == ["1-a", "1-b", "3-a", "3-b", "6-a", "6-b"]


def test_cumulative_items_skip_archived_items_and_periods(firm, template):
    one = add_period(firm, template, 1)
    three = add_period(firm, template, 3)
    six = add_period(firm, template, 6)
    gone = add_period(firm, template, 2)
    add_item(firm, one, "keep")
    add_item(firm, one, "archived", order=2, archived_at=timezone.now())
    add_item(firm, gone, "in archived period")
    deleted = add_item(firm, three, "deleted", order=1)
    with company_context(firm.id):
        deleted.delete()
        gone.archived_at = timezone.now()
        gone.save()
        labels = [i.label for i in cumulative_items(six)]
    assert labels == ["keep"]


def test_default_has_66_items_in_three_periods():
    assert [(name, months, len(labels)) for name, months, labels in DEFAULT_PERIODS] == [
        ("Aylık", 1, 38),
        ("6 Aylık", 6, 14),
        ("12 Aylık", 12, 14),
    ]
    assert DEFAULT_PERIODS[0][2][0] == "Kabin içi havalandırma (fan)"
    assert DEFAULT_PERIODS[0][2][25] == "Kuyu dibi priz ve viyen kont."
    assert DEFAULT_PERIODS[2][2][-1] == "Fren bloğu kont."


def test_seeding_twice_leaves_one_template(firm):
    first = seed_default_template(firm.id)
    second = seed_default_template(firm.id)
    assert first.pk == second.pk
    assert first.name == DEFAULT_TEMPLATE_NAME
    with company_context(firm.id):
        assert ChecklistTemplate.objects.count() == 1
        assert ChecklistPeriod.objects.count() == 3
        assert ChecklistTemplateItem.objects.count() == 66
        aylik = ChecklistPeriod.objects.get(months=1)
        assert list(aylik.items.values_list("order", flat=True))[:3] == [1, 2, 3]
        assert [i.label for i in cumulative_items(ChecklistPeriod.objects.get(months=12))][
            -1
        ] == "Fren bloğu kont."
        assert len(cumulative_items(aylik)) == 38


def test_a_registered_firm_has_the_default_template(db):
    firm = make_company("Fresh", keep_default=True)
    with company_context(firm.id):
        assert ChecklistTemplate.objects.count() == 1
        assert ChecklistTemplateItem.objects.count() == 66
