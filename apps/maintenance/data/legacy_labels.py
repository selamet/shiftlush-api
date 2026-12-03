"""The fixed 16-item list that visits were answered against before form templates."""

#: Migration 0008 keeps its own frozen copy of these.
LEGACY_SECTION = "Bakım"
LEGACY_LABELS: dict[str, str] = {
    "brake_system": "Fren sistemi",
    "hoisting_ropes": "Halatlar ve kablolar",
    "landing_doors": "Kat kapıları ve kilitleri",
    "car_door_safety_edge": "Kabin kapısı ve fotosel/güvenlik kenarı",
    "limit_switches": "Limit şalterleri",
    "guide_rail_lubrication": "Ray yağlaması",
    "car_lighting": "Kabin aydınlatması",
    "emergency_lighting": "Acil aydınlatma",
    "emergency_alarm_intercom": "Acil alarm / interkom",
    "control_panel_buttons": "Kumanda paneli ve çağrı butonları",
    "leveling_accuracy": "Kat seviyeleme hassasiyeti",
    "overload_device": "Aşırı yük sensörü",
    "automatic_rescue_device": "Otomatik kurtarma (ARD) testi",
    "pit_condition": "Kuyu dibi durumu ve temizliği",
    "machine_room_condition": "Makine dairesi durumu ve havalandırma",
    "earthing_grounding": "Topraklama",
}
