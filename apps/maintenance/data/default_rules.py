"""F5: the default form's items grouped by area, with their rules.

Spec 2026-12-14-f5-configurable-checklists-design. Keyed by the default
form's labels (data/default_template.py). A new firm's form is seeded with
these; an existing firm's items that still carry a default label get them once
(migration 0011, from a frozen copy). Items not listed here keep no area.
No item is hydraulic-only: a firm adds those itself and marks them so.
"""

from __future__ import annotations

CAR = "Kabin"
DOORS = "Kapılar"
SHAFT = "Kuyu ve kuyu dibi"
MACHINE = "Makine dairesi"
ROPES = "Halat, kasnak ve regülatör"
SAFETY = "Güvenlik devreleri"
FIXINGS = "Bağlantılar ve pano"

ELECTRIC = ("geared_electric", "gearless_electric")

#: label -> (area, requires a note when it needs attention, drive types or () for all)
RULES: dict[str, tuple[str, bool, tuple[str, ...]]] = {
    "Kabin içi havalandırma (fan)": (CAR, False, ()),
    "Kabin içi aydınlatma": (CAR, False, ()),
    "Kabin içi acil aydınlatma": (CAR, True, ()),
    "Kabin içi butonları kont.": (CAR, False, ()),
    "Kabin içi alarm butonu": (CAR, True, ()),
    "Kabin içi intercom": (CAR, True, ()),
    "Kabin içi gösterge": (CAR, False, ()),
    "Kabin içi stop butonu": (CAR, True, ()),
    "Kabin içi kapı açma butonu": (CAR, False, ()),
    "Kabin içi kapı kapatma butonu": (CAR, False, ()),
    "Kabin içi vatman anahtarı": (CAR, False, ()),
    "Kabin ve ağırlık ray paten kont.": (SHAFT, False, ()),
    "Kabin ve ağırlık rayı yağlanması": (SHAFT, False, ()),
    "Kabin ve ağırlık ray yağdanlık kont.": (SHAFT, False, ()),
    "Kabin kapısı ve mekanizması kont.": (DOORS, True, ()),
    "Fotosel ve basınç kontağı kont.": (DOORS, True, ()),
    "Kabin mekanizması emniyet devresi kont.": (SAFETY, True, ()),
    "Kapı camlarının kont.": (DOORS, False, ()),
    "Dış kapıların emniyet devresi kont.": (SAFETY, True, ()),
    "Kapı amortisörlerinin kont.": (DOORS, False, ()),
    "Kapı yayları kont.": (DOORS, False, ()),
    "Kat çağrı butonları ve göstergeleri": (DOORS, False, ()),
    "Kuyu aydınlatması kont.": (SHAFT, False, ()),
    "Kuyu dibi tamponları ve kontakları kont.": (SHAFT, True, ()),
    "Kuyu dibi kurmalı stop kont.": (SHAFT, True, ()),
    "Kuyu dibi priz ve viyen kont.": (SHAFT, False, ()),
    "Makine motor fren ve balataları kont.": (MACHINE, True, ELECTRIC),
    "Makine dairesi havalandırması kont.": (MACHINE, False, ()),
    "Makine motor soğutma fanı kont.": (MACHINE, False, ELECTRIC),
    "Makine dairesi temizliği": (MACHINE, False, ()),
    "Kabin üstü temizliği": (CAR, False, ()),
    "Kuyu dibi temizliği": (SHAFT, False, ()),
    "Dış kapı kilitleri kont.": (SAFETY, True, ()),
    "Kat hizası kont.": (CAR, False, ()),
    "Makine dairesi kurtarma kapağı": (MACHINE, False, ()),
    "Yağdanlık ve yağ seviye kontrolü": (MACHINE, False, ()),
    "Halat gevşeme kontağı kont.": (SAFETY, True, ()),
    "Sınır şalterlerinin kont.": (SAFETY, True, ()),
    "Kabin üst veya alt kasnakları kont.": (ROPES, False, ()),
    "Ağırlık karkası üstü kasnak kont.": (ROPES, False, ELECTRIC),
    "Makine motor kasnağı kont.": (ROPES, False, ELECTRIC),
    "Makine motor yardımcı kasnak kont.": (ROPES, False, ELECTRIC),
    "Taşıyıcı halatların kont.": (ROPES, True, ()),
    "Hız regülatörü halatı kont.": (ROPES, True, ()),
    "Kuyu dibi hız regülatörü kont.": (ROPES, True, ()),
    "Makine dairesi hız regülatörü kont.": (ROPES, True, ()),
    "Kabin üstü revizyon kutusu kont.": (SAFETY, True, ()),
    "Kapı mekanizmaları kont.": (DOORS, False, ()),
    "Denge zinciri kont.": (ROPES, False, ELECTRIC),
    "Fleksible kont.": (FIXINGS, False, ()),
    "Makine motor ses ve titreşim kont.": (MACHINE, True, ELECTRIC),
    "Makine motor takometre kont.": (MACHINE, False, ELECTRIC),
    "Kabin sabitlemeleri kont.": (FIXINGS, False, ()),
    "Tavan, taban, yan panel bağlantıları kont.": (FIXINGS, False, ()),
    "Süspansiyon bağlantıları kont.": (FIXINGS, False, ()),
    "Ağırlık karkası kont.": (FIXINGS, False, ELECTRIC),
    "Kenet, konsol, flanş, cıvataları kont.": (FIXINGS, False, ()),
    "Halat şişesi, kobilya klemensleri kont.": (ROPES, True, ()),
    "Kuyu içi bağlantı klemensleri kont.": (FIXINGS, False, ()),
    "Kumanda panosu bağlantı klemensleri kont.": (FIXINGS, False, ()),
    "Makine motor bağlantı cıvataları kont.": (FIXINGS, False, ELECTRIC),
    "Makine motor şasesi kont.": (FIXINGS, False, ELECTRIC),
    "Makine dairesi elektrik panosu kont.": (FIXINGS, False, ()),
    "Kurtarma talimatı kont.": (SAFETY, False, ()),
    "Aşırı yük kontağı kontrolü": (SAFETY, True, ()),
    "Fren bloğu kont.": (SAFETY, True, ELECTRIC),
}
