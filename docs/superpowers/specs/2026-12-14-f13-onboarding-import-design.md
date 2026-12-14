# F13 — Onboarding: spreadsheet import, bulk lift add, support channel

Issue #153. Roadmap: `2026-10-23-competitive-gap-roadmap.md`, F13.

## Why

A firm moving over from another tool or from Excel has hundreds of customers,
buildings and lifts. Typing them in one by one is the biggest reason a trial
stalls. The roadmap asks for an import with a template, a preview, row-level
errors and a dry run, a bulk "add N lifts" on a building, and a per-firm
support channel link.

## Goals

- One import per kind: customers, contacts, buildings, lifts, contracts and
  opening balances (F0).
- A downloadable Excel template per kind, with Turkish headers and a second
  sheet listing the accepted values.
- A preview that checks every row and keeps nothing, and a commit that keeps
  everything or nothing.
- Errors that point at the row and the column, in Turkish.
- Bulk add on a building: N lifts with a numbered name and shared fields.
- A support channel link the firm sees in settings.

## Non-goals

- Updating existing records from a sheet. Import only creates.
- Address lookup (il / ilçe / mahalle) on buildings. Left for an edit
  afterwards; the street, number and address note columns are there.
- Contract lines (which lifts a contract covers). They are attached on the
  contract screen after the import.
- A multi-sheet workbook importing every kind at once.

## Anti-goals

- A record that the screens would refuse getting in through the import.
- A half-imported file the office then has to clean up by hand.

## Approaches

1. **Each row through the existing write serializers and services, inside one
   transaction rolled back on any error or on preview (chosen).** Every rule a
   typed record obeys applies; rows can refer to rows above them; preview and
   commit run the same code.
2. Validate rows separately, then bulk-insert. Faster, but every rule would be
   restated and drift from the serializers.
3. A staged import table with a review screen. More flexible (fix rows in
   place), much larger, and not what a first import needs.

## Design

- `POST /api/v1/imports/` (multipart: `kind`, `file`, `commit`) answers 200 with
  `{kind, problem, columns, total, invalid, committed, rows:[{row, values,
  errors:[{column, message}]}]}`. `problem` holds a file-level reason (cannot
  read it, unknown or missing columns, too many rows) as a sentence, because
  the error envelope carries codes only.
- `GET /api/v1/imports/template/?kind=` returns the `.xlsx` template.
- Files: `.xlsx` (first sheet) or `.csv` (`;` or `,`, UTF-8 or Windows-1254).
  At most 2000 rows and 5 MB.
- Headers match case-insensitively, with or without the `*`. The field name
  works too. Unknown columns are refused by name. Missing optional columns are
  fine.
- Cells: numbers in Turkish (`1.250,50`) or plain form, dates as `GG.AA.YYYY`
  or Excel dates, yes/no as Evet/Hayır, choices as the Turkish label or the
  stored value.
- References: **Müşteri** is a tax number (10 digits), a national ID or tax
  number (11 digits), or the exact name (normalized as the search does).
  **Bina** is the building's name, narrowed by Müşteri when given. No match and
  more than one match are both row errors.
- Writers: customers, contacts and buildings save the way `TenantViewSet` does;
  lifts get a QR token as the lift endpoint gives one; contracts get the next
  number when none is given and VAT 20 when blank; openings go through
  `record_opening` on the customer's account in the given currency (TRY by
  default).
- Permissions: the kind's own resource with write (`customer`, `building`,
  `elevator`, `contract`, and `ledger_admin` for openings). The commit takes an
  optional Idempotency-Key.
- `POST /api/v1/elevators/bulk/` with `{building, count (1–50), name_pattern
  containing "{n}", start (default 1), shared}`. Each lift is validated by the
  lift write serializer; all or none. Takes an optional Idempotency-Key.
- `Company.support_channel_url`, read-only over the API, set with
  `manage.py set_support_channel <company-id> <https url>`. The web shows it in
  settings when set.

## Calls made without asking (per the instruction to not stop for questions)

- Commit is all-or-nothing rather than "import the good rows".
- Contacts, buildings and lifts refer by name or tax number, not by an ID column.
- The support link is set by us, not by the firm.
- `openpyxl` is added as a dependency for reading and writing `.xlsx`.
