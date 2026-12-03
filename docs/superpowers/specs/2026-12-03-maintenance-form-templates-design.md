# The maintenance form: firm templates by period, and the signed A4 form

Date: 2026-12-03. Issues: #168 (prerequisite), #169. Takes the core of F5 (configurable checklists, #145) and the
visit half of F3 (per-visit document and technician signature, #143), shaped
by the first real firm's paper form.

## Why

The first real firm on production, MİNA Asansör (Erzurum), records every
maintenance visit on a pre-printed "Teknik Servis Formu". It has about sixty
checks in four sections (monthly, in two columns; six-monthly; twelve-monthly),
each answered Evet / Hayır / İlgili yok, plus start and end time, the drive
type, the lift's serial number, three lines of risk analysis, parts changed,
notes, and two signatures: the technician's and the building's.

ShiftLush's visit has 16 fixed checks and one signature. The firm cannot move
its technicians off paper while the form on the phone is a different form. The
user wants the paper to go away: the technician fills the firm's form on the
phone, and the customer gets a signed document that reads like the paper did.

A second, separate problem blocks every visit today (see "Prerequisite").

## Prerequisite: a contract can be activated (separate issue, ships first)

Not part of this design's build, but nothing here works without it.

- Every contract is created `draft`, and the web has no way to make one
  `active`. The visit endpoint requires an active contract
  (`ensure_active_contract`), so MİNA's 10 lifts on two draft contracts cannot
  take a single visit: production logs show repeated
  `POST /maintenance-visits/` → `422 NO_ACTIVE_CONTRACT_FOR_ELEVATOR` on
  2026-11-26.
- The elevator's `current_contract` counts a draft as cover, so the web offers
  "record a visit", the technician fills the whole form, and the save fails.
- Fix: `POST /contracts/{id}/activate/` (draft → active only; owner/admin);
  `current_contract.status` in the elevator payload; the web shows an
  "Aktifleştir" action on a draft contract, and on a lift whose contract is a
  draft says so (with a link) instead of offering the form.

## Goals

- A firm has its own maintenance form template, made of **periods** (Aylık,
  3 Aylık, 6 Aylık, 12 Aylık, …) each holding ordered **items**.
- Every firm starts with the default template below (MİNA's form). A firm can
  add items, rename, reorder and remove (archive) them, and add periods.
- Recording a visit, the technician picks the period. The list is
  **cumulative**: a period shows its own items and those of every shorter
  period. "6 Aylık" shows Aylık + 3 Aylık (if any) + 6 Aylık; "12 Aylık" shows
  everything.
- Each item is answered Evet / Hayır / İlgili yok.
- The form carries the rest of the paper: start and end time, drive type and
  serial number (from the lift), risk analysis, parts changed, notes, the
  building's signature (exists) and the technician's signature (new).
- Every completed visit has an A4 PDF that reads like the paper form, with the
  firm's name, both signatures and every answer.
- Past visits never change: editing the template does not rewrite a recorded
  visit or its PDF.

## Non-goals

- Templates per lift type (electric / hydraulic / MRL). The model leaves room
  (a template can later gain a lift type), but every firm has one template now.
- A ShiftLush-reviewed industry default list. The default is MİNA's form as
  printed; a reviewed list can replace it for new firms later.
- Photos required per item, "note required when Hayır" flags per item (F5
  extras). The existing rule stays: a note box opens under a Hayır answer and
  is optional.
- The public `/d/<token>` link, SMS, thermal slips, customer rating (rest of
  F3, F2, F7).
- Fault service reports.
- The firm's logo upload. The PDF prints the firm's name and contact details
  from its record.

## Anti-goals (it fails if…)

- …a visit recorded before a template edit reads differently afterwards, in
  the app, the portal, the monthly report or its PDF.
- …the 129 existing demo visits (16-item checklist) stop reading correctly.
- …a technician offline with a cached form gets the visit refused because the
  office edited the template meanwhile.
- …one firm's template edit is visible to another firm.
- …a technician has to open two forms on the visit where the six-monthly
  checks fall due.

## Approaches considered

1. **Each firm gets its own copy of the template (chosen).** The default is
   copied into a firm when it is created (and, once, into every existing firm
   by migration). Tables: template → periods → items. A visit stores the
   period it used; each answer points at its item and copies the item's label
   and period name at the time. Firms are independent, old visits always read
   right, and "which lifts had Hayır on the brake check this month" is a plain
   query. Cost: a copy step at firm creation and a data migration.
2. **One shared default plus per-firm additions.** No copying, but renaming or
   removing a default item needs an override layer, and a change to the
   default changes every firm's form at once. Rejected.
3. **The template as a versioned JSON document, answers in JSON.** Versioning
   is free, but per-item queries and reports get hard, and the project is
   relational everywhere else. Rejected.

The user chose 1 on 2026-12-03, and chose the cumulative list (A) over
separate per-period forms (B).

## The record

### Template (new, `apps.maintenance`)

| Model | Fields |
|---|---|
| `ChecklistTemplate` | company (one per company now), `name` |
| `ChecklistPeriod` | template, `name` ("Aylık"), `months` (1–60, unique within the template), `order` |
| `ChecklistTemplateItem` | period, `label` (≤200), `order`, `archived_at` (null = live) |

- Company-owned like everything else (tenant isolation applies).
- Removing an item archives it; it is never deleted, because visits point at
  it. Renaming changes the label for future visits only (answers keep their
  copied label).
- A period with live items cannot be removed; an empty one can be archived.
- Cumulative rule: a visit of period P lists the live items of every period
  whose `months ≤ P.months`, grouped by period in ascending `months`, each in
  its `order`.

### On `MaintenanceVisit`

| Field | Meaning |
|---|---|
| `checklist_period` | FK to `ChecklistPeriod`; null on visits recorded before this change |
| `period_name` | copy of the period's name at recording time ("6 Aylık") |
| `started_at`, `finished_at` | time of day the work started and ended (`TimeField`); optional; `finished_at ≥ started_at` |
| `risk_notes` | free text, the paper's three "risk analizi" lines |

`parts_replaced` and `work_notes` already exist and map to "Değişen parçalar"
and "Düşünce ve notlar". `drive_type`, `serial_number` and
`technician_signature_status` are added too (see decisions 1 and 5 below).

### On `MaintenanceVisitItem`

- New: `template_item` (FK, nullable), `label` (copied), `section` (the
  period name, copied), `order` (position on the form, copied).
- `item` (the 16-value enum) becomes nullable and stays for old rows only.
  Its check constraint allows empty. Exactly one of `item` / `template_item`
  is set (check constraint).
- Old rows get `label` / `section` backfilled by migration from the enum's
  Turkish labels and section "Bakım", so every reader uses `label` and never
  the enum again.
- Uniqueness: one answer per `template_item` per visit (old unique on `item`
  stays for old rows).

### Answers

The result codes stay `ok` / `attention_needed` / `not_applicable` (API,
database, every existing row). Their Turkish labels everywhere become
**Evet / Hayır / İlgili yok**, which is what they mean on the paper ("Evet,
kontrol edildi, uygun"). (My call: one wording across old and new visits beats
two vocabularies for the same three answers.)

### Technician signature (new)

- `Attachment` category `technician_signature`, same flow and limits as the
  building signature (PNG ≤ 200 KB, one per visit, cannot be deleted,
  `SIGNATURE_EXISTS` on a second one).
- Required for a `completed` visit recorded through the new form; the device
  sends it after the visit, like the building's. Visits without one show the
  technician's name only.

## API

- `GET /maintenance/checklist-template/` – the firm's template: periods with
  their live items, in order. Read by everyone who records visits (cached by
  the phone with the form).
- Template editing (owner, admin): create / rename / reorder / archive
  periods and items under `/maintenance/checklist-template/periods/` and
  `/items/`. Permission resource `checklist_template` (WRITE owner, admin;
  READ the visit roles). Fits the roles-as-data work (#164): one new resource.
- Visit create / update accept `checklist_period` and items as
  `{template_item, result, note}`; `item` (the enum) is no longer accepted on
  create. The read side returns, per item, `label`, `section`, `order`,
  `result`, `note`, plus `period_name`, `started_at`, `finished_at`,
  `risk_notes`.
- Validation on a `completed` visit: an answer for every item the period lists
  **that was live when the form was loaded**. The client sends
  `template_loaded_at` (the time it fetched the template); items created after
  it are not required, and answers to items archived after it are accepted.
  This is what keeps an offline phone from being refused for an office edit.
  Every `template_item` must belong to the firm and to a period within the
  cumulative set.
- `GET /maintenance-visits/{id}/form.pdf` – the A4 form, rendered on request
  with WeasyPrint (as the monthly report does), for office roles and the
  portal user of that customer. (My call: render on request rather than store,
  since the visit and its signatures are the source and a stored copy would go
  stale after an owner's amendment; revisit when F3's public link needs a
  frozen copy.)

## The default template (MİNA's form, as printed)

Spelling normalised (KONT. → kont., obvious typos fixed); the list should be
read once by MİNA before it ships (see open questions).

**Aylık (1 ay)** — 38 items
1. Kabin içi havalandırma (fan)
2. Kabin içi aydınlatma
3. Kabin içi acil aydınlatma
4. Kabin içi butonları kont.
5. Kabin içi alarm butonu
6. Kabin içi intercom
7. Kabin içi gösterge
8. Kabin içi stop butonu
9. Kabin içi kapı açma butonu
10. Kabin içi kapı kapatma butonu
11. Kabin içi vatman anahtarı
12. Kabin ve ağırlık ray paten kont.
13. Kabin ve ağırlık rayı yağlanması
14. Kabin ve ağırlık ray yağdanlık kont.
15. Kabin kapısı ve mekanizması kont.
16. Fotosel ve basınç kontağı kont.
17. Kabin mekanizması emniyet devresi kont.
18. Kapı camlarının kont.
19. Dış kapıların emniyet devresi kont.
20. Kapı amortisörlerinin kont.
21. Kapı yayları kont.
22. Kat çağrı butonları ve göstergeleri
23. Kuyu aydınlatması kont.
24. Kuyu dibi tamponları ve kontakları kont.
25. Kuyu dibi kurmalı stop kont.
26. Kuyu dibi priz ve viyen kont. *(printed "PRİZ VAVİYEN"; confirm)*
27. Makine motor fren ve balataları kont.
28. Makine dairesi havalandırması kont.
29. Makine motor soğutma fanı kont.
30. Makine dairesi temizliği
31. Kabin üstü temizliği
32. Kuyu dibi temizliği
33. Dış kapı kilitleri kont.
34. Kat hizası kont.
35. Makine dairesi kurtarma kapağı
36. Yağdanlık ve yağ seviye kontrolü
37. Halat gevşeme kontağı kont.
38. Sınır şalterlerinin kont.

**6 Aylık (6 ay)** — 14 items
1. Kabin üst veya alt kasnakları kont.
2. Ağırlık karkası üstü kasnak kont.
3. Makine motor kasnağı kont.
4. Makine motor yardımcı kasnak kont.
5. Taşıyıcı halatların kont.
6. Hız regülatörü halatı kont.
7. Kuyu dibi hız regülatörü kont.
8. Makine dairesi hız regülatörü kont.
9. Kabin üstü revizyon kutusu kont.
10. Kapı mekanizmaları kont.
11. Denge zinciri kont.
12. Fleksible kont.
13. Makine motor ses ve titreşim kont.
14. Makine motor takometre kont.

**12 Aylık (12 ay)** — 14 items
1. Kabin sabitlemeleri kont.
2. Tavan, taban, yan panel bağlantıları kont.
3. Süspansiyon bağlantıları kont.
4. Ağırlık karkası kont.
5. Kenet, konsol, flanş, cıvataları kont.
6. Halat şişesi, kobilya klemensleri kont.
7. Kuyu içi bağlantı klemensleri kont.
8. Kumanda panosu bağlantı klemensleri kont.
9. Makine motor bağlantı cıvataları kont.
10. Makine motor şasesi kont.
11. Makine dairesi elektrik panosu kont.
12. Kurtarma talimatı kont.
13. Aşırı yük kontağı kontrolü
14. Fren bloğu kont.

No 3 Aylık period ships; a firm adds one if it wants it.

The default lives in code (a data module), copied into a firm by a service
called from firm creation and from a one-time data migration for existing
firms (MİNA, the demo firm, the others). The demo seed uses the same template,
and its existing 129 visits stay on the legacy 16 items.

## The phone form

```
Bakım föyü kaydet                          ASN-0042 · Lalapaşa Apt.
Bakım türü  [ Aylık | 6 Aylık | 12 Aylık ]     (önerilen: 6 Aylık)
Başlama 09:10   Bitiş 09:55   Elektrikli · Seri no 12345
── Aylık (38) ───────────────────── [Tümü Evet]
Kabin içi havalandırma (fan)   [Evet][Hayır][İlg. yok]
…
── 6 Aylık (14) ─────────────────── [Tümü Evet]
…
Risk analizi / ek bilgi  [________]
Değişen parçalar         [________]
Düşünce ve notlar        [________]
Bakım yapan yetkili  ✍  (teknisyen imzası)
Tesis sahibi/yetkili ✍  (mevcut bina imzası akışı)
```

- **Suggested period (my call):** preselect the longest period that is due:
  P is due when the lift has no completed visit of period ≥ P in the last
  P.months. The technician can change it. Cheap, and it removes the
  "who remembers the 6-monthly" question without a new scheduler.
- **"Tümü Evet" per section (my call):** marks every unanswered row of that
  section Evet; it never overwrites an answer already given. With 66 rows,
  this is the difference between a usable and an unusable form.
- Start time is prefilled when the form opens, end time at submit; both
  editable.
- The template is fetched with the form and kept with it in the outbox, with
  `template_loaded_at`.

## The A4 form (PDF)

One page where it fits (a 12-monthly visit may run to two): firm name and
contact from the company record; date, start and end; electric / hydraulic;
serial number; customer and building; the sections in two columns with an
Evet / Hayır / İlg. yok mark per row, as on paper; risk analysis; parts
changed; notes; the two signatures with names. Old visits render the same
layout with their 16 items under one section.

## Everything that reads checklist items

All move from the enum to `label` / `section`:

- API: visit read serializer, monthly report content (`apps/reports/content.py`
  attention lines), portal visit read.
- Web: `ChecklistField`, `lib/visit.ts` (`CHECKLIST_ITEMS`), visit detail,
  portal elevator screen, enum labels for results.

## Testing

- The cumulative rule (1/3/6/12 with and without a 3-monthly period).
- Template edits after a visit leave that visit's read, report and PDF
  unchanged.
- Offline: a visit whose `template_loaded_at` predates an added item is
  accepted without it; one answering an item archived since is accepted.
- Tenant isolation: another firm's template item is refused as not found.
- Migration: old visits read with labels; every existing firm gets the default
  template exactly once (re-running is a no-op).
- The PDF renders for a new visit and an old one.

## Decisions after the builder check (2026-12-03)

All marked as the designer's calls; the user reviews them with this document.

1. **Technician signature: enforced on the server, for the technician's own
   visits.** New field `technician_signature_status` (`signed` / blank) on
   the visit, set by the client when the technician signed; the upload of a
   `technician_signature` image is allowed only when it is `signed`, and the
   read side gets `technician_signature_state` (`signed`, `pending`, `none`)
   the same way the building's works. Required on a `completed` visit with a
   `checklist_period` **when the recording user is the technician named on
   it**. A visit entered by the office on a technician's behalf (operations,
   owner, admin — e.g. typing in paper forms during the switch) does not
   require it; the PDF then prints the technician's name with no signature.
2. **Editing a recorded new-form visit (owner/admin PATCH or
   `set-checklist`).**
   - Answers are updated in place (`result`, `note`); the copied `label`,
     `section` and `order` are never re-copied from the template. The
     delete-and-recreate in `set_checklist` is kept for legacy visits only.
   - Completeness on an edit is checked against the visit's own rows, not
     the current template; no `template_loaded_at` on an edit.
   - Answers to items archived since can still be changed.
   - `checklist_period` cannot be changed after recording (refused as
     read-only); a wrong period is corrected by deleting and recording again.
   - Legacy 16-item visits can still be corrected with the `item` enum; the
     enum is refused only when creating a visit or on a visit with a period.
3. **The template editing screen is in scope** (web, Ayarlar → Bakım föyü):
   periods and items, add / rename / reorder / archive. The user asked that
   firms can add items. The migration ships the list as printed; MİNA
   corrects any wording itself on that screen, so the list does not block
   the release.
4. **The suggested period at launch.** A period is suggested as due only
   from visits recorded with a period. A lift with no periodic visit yet
   suggests **Aylık**, and the form says under the picker "Bu asansör için
   kayıtlı 6/12 aylık bakım yok", so nobody is pushed into a 66-row form on
   day one; after the first 6- or 12-monthly visit the rule in "The phone
   form" applies. No per-lift "last 6/12-monthly date" field now.
5. **Drive type and serial number are copied onto the visit.** New
   `drive_type` and `serial_number` on the visit, prefilled from the lift and
   editable on the form. If the lift's own field is empty, the value the
   technician typed is also written to the lift. The PDF prints the visit's
   copy, so a later change to the lift does not change an old form.
6. `template_loaded_at` comes from the server: the template response carries
   `loaded_at`, the client echoes it, so a phone's clock cannot shift it.
7. `checklist_period` is optional for `incomplete` and `access_denied`
   (their checklist is already optional, M1).
8. The new permission resource is added to today's matrix in
   `core/permissions.py`; whichever of this and roles-as-data (#164) merges
   second carries it across.
