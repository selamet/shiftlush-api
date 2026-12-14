"""The default SMS wording per event (F7). Turkish, so it lives under data/.

Placeholders in braces; an unknown one is left as written. Kept short: one
SMS is 155 Turkish characters, and a link takes about 40 of them.
"""

DEFAULTS: dict[str, str] = {
    "visit_done": "{firma}: {bina} {asansor} bakimi {tarih} tarihinde yapildi. Form: {link}",
    "fault_received": "{firma}: {bina} {asansor} ariza kaydiniz alindi. Kayit no: {no}",
    "fault_assigned": "{firma}: {no} nolu arizaniz icin teknisyenimiz {teknisyen} yonlendirildi.",
    "fault_resolved": "{firma}: {no} nolu ariza giderildi. Rapor: {link}",
}

# Shown beside each template so the office knows what it may write.
PLACEHOLDERS: dict[str, list[str]] = {
    "visit_done": ["firma", "bina", "asansor", "tarih", "link"],
    "fault_received": ["firma", "bina", "asansor", "no"],
    "fault_assigned": ["firma", "bina", "asansor", "no", "teknisyen"],
    "fault_resolved": ["firma", "bina", "asansor", "no", "link"],
}
