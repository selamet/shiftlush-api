"""Give every existing firm the default maintenance form.

Self-contained on purpose: the labels below are a frozen copy of the default as
it stood when this migration shipped, so later edits to the default never
change what this migration writes. Historical models carry none of the
project's managers, so `objects` is Django's plain manager: every company,
without a tenant filter. A firm that already has a live template is skipped.
Reverse is a no-op: a firm's form is its own data by then.
"""

from django.db import migrations

from apps.maintenance.data.frozen_0006_default_template import FROZEN_PERIODS, TEMPLATE_NAME


def seed(apps, schema_editor):
    company_model = apps.get_model("companies", "Company")
    template_model = apps.get_model("maintenance", "ChecklistTemplate")
    period_model = apps.get_model("maintenance", "ChecklistPeriod")
    item_model = apps.get_model("maintenance", "ChecklistTemplateItem")

    have_one = set(
        template_model.objects.filter(is_deleted=False).values_list("company_id", flat=True)
    )
    for company_id in company_model.objects.values_list("id", flat=True):
        if company_id in have_one:
            continue
        template = template_model.objects.create(company_id=company_id, name=TEMPLATE_NAME)
        for name, months, labels in FROZEN_PERIODS:
            period = period_model.objects.create(
                company_id=company_id, template=template, name=name, months=months
            )
            item_model.objects.bulk_create(
                item_model(company_id=company_id, period=period, label=label, order=position)
                for position, label in enumerate(labels, start=1)
            )


class Migration(migrations.Migration):
    dependencies = [
        ("companies", "0006_company_ledger_closed_through"),
        ("maintenance", "0005_checklist_template"),
    ]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
