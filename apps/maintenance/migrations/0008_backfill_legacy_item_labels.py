"""Give every legacy checklist answer its label, section and order.

Self-contained on purpose: the labels below are a frozen copy of the Turkish
names the web showed for the fixed 16-item enum, in enum order (order = 1..16).
Historical models carry none of the project's managers, so `objects` is plain:
every company, soft-deleted rows included, no tenant filter.
Reverse is a no-op: the columns stay, and 0007's reverse drops them.
"""

from django.db import migrations

from apps.maintenance.data.frozen_0008_legacy_labels import FROZEN_LABELS, SECTION


def backfill_labels(apps, schema_editor):
    item_model = apps.get_model("maintenance", "MaintenanceVisitItem")
    for position, (value, label) in enumerate(FROZEN_LABELS, start=1):
        item_model.objects.filter(item=value).update(label=label, section=SECTION, order=position)


class Migration(migrations.Migration):
    dependencies = [
        ("maintenance", "0007_visit_form_fields"),
    ]

    operations = [
        migrations.RunPython(backfill_labels, migrations.RunPython.noop),
    ]
