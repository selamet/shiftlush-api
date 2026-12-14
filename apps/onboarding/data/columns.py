"""What an import sheet looks like, in the words the office reads (F13).

Turkish, so it lives under `data/`. Each kind is a list of columns:
(field, header, type, required). Types: text, int, decimal, date, bool,
a choice group from CHOICES, or a reference (customer, building).
"""

from __future__ import annotations

COLUMNS: dict[str, list[tuple[str, str, str, bool]]] = {
    "customers": [
        ("type", "Müşteri tipi", "customer_type", True),
        ("legal_name", "Ünvan / ad soyad", "text", True),
        ("tax_office", "Vergi dairesi", "text", False),
        ("tax_number", "Vergi no", "text", False),
        ("national_id", "TC kimlik no", "text", False),
        ("phone", "Telefon", "text", False),
        ("email", "E-posta", "text", False),
        ("notes", "Not", "text", False),
    ],
    "contacts": [
        ("customer", "Müşteri", "customer", True),
        ("full_name", "Ad soyad", "text", True),
        ("role", "Görevi", "contact_role", False),
        ("phone", "Telefon", "text", False),
        ("email", "E-posta", "text", False),
        ("is_primary", "Birincil kişi", "bool", False),
        ("receives_monthly_report", "Aylık rapor alır", "bool", False),
        ("notes", "Not", "text", False),
    ],
    "buildings": [
        ("customer", "Müşteri", "customer", True),
        ("name", "Bina adı", "text", True),
        ("type", "Bina tipi", "building_type", True),
        ("street", "Cadde / sokak", "text", False),
        ("building_number", "Bina no", "text", False),
        ("address_note", "Adres tarifi", "text", False),
        ("floor_count", "Kat sayısı", "int", False),
        ("unit_count", "Bağımsız bölüm sayısı", "int", False),
    ],
    "elevators": [
        ("customer", "Müşteri", "customer", False),
        ("building", "Bina", "building", True),
        ("name", "Asansör adı", "text", False),
        ("registration_number", "Tescil no", "text", False),
        ("internal_code", "İç kod", "text", False),
        ("category", "Kategori", "elevator_category", False),
        ("drive_type", "Tahrik", "drive_type", False),
        ("door_type", "Kapı tipi", "door_type", False),
        ("control_type", "Kumanda", "control_type", False),
        ("machine_room", "Makine dairesi", "machine_room", False),
        ("capacity_kg", "Kapasite (kg)", "int", False),
        ("capacity_persons", "Kapasite (kişi)", "int", False),
        ("stop_count", "Durak sayısı", "int", False),
        ("speed_mps", "Hız (m/s)", "decimal", False),
        ("brand", "Marka", "text", False),
        ("model", "Model", "text", False),
        ("serial_number", "Seri no", "text", False),
        ("installation_date", "Montaj tarihi", "date", False),
        ("maintenance_interval_days", "Bakım aralığı (gün)", "int", False),
        ("notes", "Not", "text", False),
    ],
    "contracts": [
        ("customer", "Müşteri", "customer", True),
        ("contract_number", "Sözleşme no", "text", False),
        ("scope", "Kapsam", "contract_scope", True),
        ("start_date", "Başlangıç", "date", True),
        ("end_date", "Bitiş", "date", True),
        ("pricing_type", "Fiyatlama", "pricing_type", True),
        ("monthly_fee", "Aylık ücret", "decimal", False),
        ("currency", "Para birimi", "text", False),
        ("vat_rate", "KDV %", "decimal", False),
        ("billing_period", "Faturalama dönemi", "billing_period", False),
        ("auto_renew", "Otomatik yenile", "bool", False),
        ("renewal_notice_days", "Yenileme uyarısı (gün)", "int", False),
        ("notes", "Not", "text", False),
    ],
    "openings": [
        ("customer", "Müşteri", "customer", True),
        ("direction", "Yön", "direction", True),
        ("amount", "Tutar", "decimal", True),
        ("date", "Tarih", "date", True),
        ("currency", "Para birimi", "text", False),
    ],
}

SHEET_TITLES: dict[str, str] = {
    "customers": "Müşteriler",
    "contacts": "Yetkililer",
    "buildings": "Binalar",
    "elevators": "Asansörler",
    "contracts": "Sözleşmeler",
    "openings": "Açılış bakiyeleri",
}

# Turkish label → stored value. The stored value itself is accepted too.
CHOICES: dict[str, dict[str, str]] = {
    "customer_type": {
        "Site yönetimi": "complex_management",
        "Bina yönetimi": "building_management",
        "Kurumsal": "corporate",
        "Kamu": "public",
        "Bireysel": "individual",
    },
    "contact_role": {
        "Yönetici": "manager",
        "Denetçi": "auditor",
        "Kapıcı": "caretaker",
        "Teknik sorumlu": "technical_lead",
        "Muhasebe": "accounting",
        "Diğer": "other",
    },
    "building_type": {
        "Konut": "residential",
        "Ticari": "commercial",
        "Karma": "mixed_use",
        "Kamu": "public",
        "Hastane": "hospital",
        "AVM": "mall",
        "Otel": "hotel",
        "Okul": "school",
    },
    "elevator_category": {
        "İnsan": "passenger",
        "Yük": "freight",
        "İnsan-yük": "passenger_freight",
        "Servis": "dumbwaiter",
        "Engelli platformu": "accessibility_platform",
        "Araç": "vehicle",
    },
    "drive_type": {
        "Elektrikli redüktörlü": "geared_electric",
        "Elektrikli redüktörsüz": "gearless_electric",
        "Hidrolik": "hydraulic",
    },
    "door_type": {
        "Otomatik merkezi": "automatic_center",
        "Otomatik yana açılır": "automatic_side",
        "Yarı otomatik": "semi_automatic",
        "Manuel": "manual",
    },
    "control_type": {
        "Basit toplama": "simple_collective",
        "Aşağı toplama": "down_collective",
        "Tam toplama": "full_collective",
        "Grup kumanda": "group_control",
    },
    "machine_room": {"Var": "present", "Yok": "absent", "Kısmi": "partial"},
    "contract_scope": {
        "Sadece bakım": "maintenance_only",
        "Bakım ve onarım": "maintenance_and_repair",
        "Tam kapsam": "full_coverage",
    },
    "pricing_type": {"Asansör başına": "per_elevator", "Sabit": "flat"},
    "billing_period": {
        "Aylık": "monthly",
        "Üç aylık": "quarterly",
        "Altı aylık": "semiannual",
        "Yıllık": "annual",
    },
    "direction": {"Borç": "debit", "Alacak": "credit"},
}

TRUE_WORDS = {"evet", "e", "x", "1", "true", "var", "yes"}
FALSE_WORDS = {"hayır", "hayir", "h", "0", "false", "yok", "no"}

GUIDE_TITLE = "Açıklama"
GUIDE_LINES = [
    "İlk satır başlıktır; sütun adlarını değiştirmeyin, gereksiz sütunları silebilirsiniz.",
    "Yıldızlı (*) sütunlar zorunludur.",
    "Tarih: GG.AA.YYYY. Evet/hayır sütunları: Evet ya da Hayır.",
    "Müşteri sütununa vergi no, TC kimlik no ya da tam ünvan yazın.",
    "Bina sütununa bina adını yazın; aynı adda iki bina varsa Müşteri sütununu da doldurun.",
    "Önce önizleyin: hiçbir şey kaydedilmez. Bütün satırlar geçerliyse tek seferde kaydedilir.",
]

MESSAGES = {
    "required": "Zorunlu.",
    "not_number": "Sayı değil.",
    "not_date": "Tarih değil (GG.AA.YYYY).",
    "not_bool": "Evet ya da Hayır olmalı.",
    "not_choice": "Geçerli değerler: {values}.",
    "customer_missing": "Bu müşteri bulunamadı.",
    "customer_ambiguous": "Bu adla birden fazla müşteri var; vergi numarasını yazın.",
    "building_missing": "Bu bina bulunamadı.",
    "building_ambiguous": "Bu adla birden fazla bina var; Müşteri sütununu doldurun.",
    "duplicate": "Bu kayıt zaten var.",
    "file_unreadable": "Dosya okunamadı. Excel (.xlsx) ya da CSV yükleyin.",
    "file_empty": "Dosyada başlık satırı yok.",
    "file_too_large": "En fazla {limit} satır yüklenebilir.",
    "file_too_heavy": "Dosya 5 MB'tan büyük olamaz.",
    "unknown_columns": "Tanınmayan sütunlar: {columns}.",
    "missing_columns": "Zorunlu sütunlar eksik: {columns}.",
}
