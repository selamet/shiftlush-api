"""F5: give existing firms' default items their area and rules, once.

Only items that still carry a default label and have no area yet: a firm that
renamed or grouped an item keeps its own choice. No item is added: the
hydraulic-only items go to new firms' forms, and an existing firm adds them
itself if it wants them on its lifts.
"""

from django.db import migrations

from apps.maintenance.data.frozen_0011_default_rules import RULES


def apply(apps, schema_editor):
    item_model = apps.get_model("maintenance", "ChecklistTemplateItem")
    rows = list(
        item_model._base_manager.filter(label__in=list(RULES), category="", is_deleted=False)
    )
    for row in rows:
        row.category, row.requires_note, drive_types = RULES[row.label]
        row.drive_types = list(drive_types)
    item_model._base_manager.bulk_update(
        rows, ["category", "requires_note", "drive_types"], batch_size=500
    )


class Migration(migrations.Migration):
    dependencies = [("maintenance", "0010_checklist_item_rules")]

    operations = [migrations.RunPython(apply, migrations.RunPython.noop)]
