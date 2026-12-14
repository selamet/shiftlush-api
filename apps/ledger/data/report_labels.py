"""Turkish text in the F8 report exports (CSV headers and cell labels)."""

DAY_END_HEADER = ["Tür", "Ad", "Para birimi", "Giren", "Çıkan", "Net"]
DAY_END_KINDS = {"cash": "Kasa", "user": "Kullanıcı", "total": "Toplam"}
AGING_HEADER = ["Cari", "Para birimi", "0-30", "31-60", "61-90", "90+", "Toplam"]
STAFF_HEADER = ["Personel", "Para birimi", "Tahsil edilen", "Teslim edilen", "Üzerinde"]
MATRIX_HEADER = ["Müşteri", "Bina", "Asansör"]
MATRIX_STATES = {
    "done": "Yapıldı",
    "missed": "Kaçırıldı",
    "planned": "Planlı",
    "cancelled": "İptal",
}
