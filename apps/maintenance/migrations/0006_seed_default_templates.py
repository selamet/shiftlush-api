"""Give every existing firm the default maintenance form.

Self-contained on purpose: the labels below are a frozen copy of the default as
it stood when this migration shipped, so later edits to the default never
change what this migration writes. Historical models carry none of the
project's managers, so `objects` is Django's plain manager: every company,
without a tenant filter. A firm that already has a live template is skipped.
Reverse is a no-op: a firm's form is its own data by then.
"""

from django.db import migrations

TEMPLATE_NAME = "Bakım föyü"

FROZEN_PERIODS = (
    (
        "Aylık",
        1,
        (
            "Kabin içi havalandırma (fan)",
            "Kabin içi aydınlatma",
            "Kabin içi acil aydınlatma",
            "Kabin içi butonları kont.",
            "Kabin içi alarm butonu",
            "Kabin içi intercom",
            "Kabin içi gösterge",
            "Kabin içi stop butonu",
            "Kabin içi kapı açma butonu",
            "Kabin içi kapı kapatma butonu",
            "Kabin içi vatman anahtarı",
            "Kabin ve ağırlık ray paten kont.",
            "Kabin ve ağırlık rayı yağlanması",
            "Kabin ve ağırlık ray yağdanlık kont.",
            "Kabin kapısı ve mekanizması kont.",
            "Fotosel ve basınç kontağı kont.",
            "Kabin mekanizması emniyet devresi kont.",
            "Kapı camlarının kont.",
            "Dış kapıların emniyet devresi kont.",
            "Kapı amortisörlerinin kont.",
            "Kapı yayları kont.",
            "Kat çağrı butonları ve göstergeleri",
            "Kuyu aydınlatması kont.",
            "Kuyu dibi tamponları ve kontakları kont.",
            "Kuyu dibi kurmalı stop kont.",
            "Kuyu dibi priz ve viyen kont.",
            "Makine motor fren ve balataları kont.",
            "Makine dairesi havalandırması kont.",
            "Makine motor soğutma fanı kont.",
            "Makine dairesi temizliği",
            "Kabin üstü temizliği",
            "Kuyu dibi temizliği",
            "Dış kapı kilitleri kont.",
            "Kat hizası kont.",
            "Makine dairesi kurtarma kapağı",
            "Yağdanlık ve yağ seviye kontrolü",
            "Halat gevşeme kontağı kont.",
            "Sınır şalterlerinin kont.",
        ),
    ),
    (
        "6 Aylık",
        6,
        (
            "Kabin üst veya alt kasnakları kont.",
            "Ağırlık karkası üstü kasnak kont.",
            "Makine motor kasnağı kont.",
            "Makine motor yardımcı kasnak kont.",
            "Taşıyıcı halatların kont.",
            "Hız regülatörü halatı kont.",
            "Kuyu dibi hız regülatörü kont.",
            "Makine dairesi hız regülatörü kont.",
            "Kabin üstü revizyon kutusu kont.",
            "Kapı mekanizmaları kont.",
            "Denge zinciri kont.",
            "Fleksible kont.",
            "Makine motor ses ve titreşim kont.",
            "Makine motor takometre kont.",
        ),
    ),
    (
        "12 Aylık",
        12,
        (
            "Kabin sabitlemeleri kont.",
            "Tavan, taban, yan panel bağlantıları kont.",
            "Süspansiyon bağlantıları kont.",
            "Ağırlık karkası kont.",
            "Kenet, konsol, flanş, cıvataları kont.",
            "Halat şişesi, kobilya klemensleri kont.",
            "Kuyu içi bağlantı klemensleri kont.",
            "Kumanda panosu bağlantı klemensleri kont.",
            "Makine motor bağlantı cıvataları kont.",
            "Makine motor şasesi kont.",
            "Makine dairesi elektrik panosu kont.",
            "Kurtarma talimatı kont.",
            "Aşırı yük kontağı kontrolü",
            "Fren bloğu kont.",
        ),
    ),
)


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
