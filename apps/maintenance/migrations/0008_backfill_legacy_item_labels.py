"""Give every legacy checklist answer its label, section and order.

Self-contained on purpose: the labels below are a frozen copy of the Turkish
names the web showed for the fixed 16-item enum, in enum order (order = 1..16).
Historical models carry none of the project's managers, so `objects` is plain:
every company, soft-deleted rows included, no tenant filter.
Reverse is a no-op: the columns stay, and 0007's reverse drops them.
"""

from django.db import migrations

SECTION = "Bakım"

FROZEN_LABELS = (
    ("brake_system", "Fren sistemi"),
    ("hoisting_ropes", "Halatlar ve kablolar"),
    ("landing_doors", "Kat kapıları ve kilitleri"),
    ("car_door_safety_edge", "Kabin kapısı ve fotosel/güvenlik kenarı"),
    ("limit_switches", "Limit şalterleri"),
    ("guide_rail_lubrication", "Ray yağlaması"),
    ("car_lighting", "Kabin aydınlatması"),
    ("emergency_lighting", "Acil aydınlatma"),
    ("emergency_alarm_intercom", "Acil alarm / interkom"),
    ("control_panel_buttons", "Kumanda paneli ve çağrı butonları"),
    ("leveling_accuracy", "Kat seviyeleme hassasiyeti"),
    ("overload_device", "Aşırı yük sensörü"),
    ("automatic_rescue_device", "Otomatik kurtarma (ARD) testi"),
    ("pit_condition", "Kuyu dibi durumu ve temizliği"),
    ("machine_room_condition", "Makine dairesi durumu ve havalandırma"),
    ("earthing_grounding", "Topraklama"),
)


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
