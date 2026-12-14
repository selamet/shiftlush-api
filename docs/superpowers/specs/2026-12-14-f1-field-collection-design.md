# F1: Collecting in the field

Issue #141. Builds on F0 (`2026-10-23-f0-ledger-design.md`). Roadmap entry in
`2026-10-23-competitive-gap-roadmap.md`.

## Why

A small lift firm's technician leaves a site with cash in their pocket. Today
that money exists only in the office's memory until someone records it. F1
lets the technician record it on the spot, keeps "who holds how much" on
screen, and lets the office take it back into the main till.

## Decisions (made for the user, who asked to proceed without questions)

- **Technicians may collect.** An optional per-collection upper limit is a
  firm setting (`field_collection_limit`, blank = no limit), set by the owner or
  accountant on the ledger settings.
- **Card is recorded only.** No POS integration in F1.
- **Cash goes to the technician's pocket.** Each user who collects cash gets a
  pocket cash account (`role = pocket`, `holder = user`), made on first use.
  Transfer (havale/EFT) and card are money the technician never holds, so
  they go to the firm's default till.
- **A field collection pays the oldest open invoices first**, as the office
  dialog does by default. What is left is an advance.
- **Technicians cannot cancel.** Correcting one is an office cancellation of
  the collection (existing `ledger_document` delete).
- **Fault pricing** is already done (#185); F1 adds nothing there.

## API

- `field_collection` resource: write for owner, admin, operations and
  technician; scoped, so a technician collects only from assigned customers.
- `ledger_handover` resource: write for owner, admin, accountant.
- `POST /ledger/field-collections/` (Idempotency-Key): `customer`, `amount`,
  `method`, `note`, optional `visit`, optional `fault`. The visit or fault must
  be the customer's. Date is today in the firm's time zone.
- `GET /ledger/field-collections/`: the caller's own collections; whoever
  reads the ledger sees everyone's. Filter `collected_by`, `date`.
- `GET /ledger/field-collections/pocket/`: the caller's pocket balance and
  today's total and count.
- `GET /ledger/field-collections/{id}/receipt/`: the numbered receipt
  (makbuz) as a PDF.
- `POST /ledger/handovers/` (Idempotency-Key): `pocket`, optional `amount`
  (defaults to the whole balance), `to_cash` (defaults to the default till),
  `note`. Records a cash transfer, so it is cancelled like any transfer.
- Cash accounts carry `holder` and `holder_name`, so the cash screen shows
  each pocket and who holds it.
- `Collection` gains optional `visit` and `fault`, shown on the receipt.

## Web

- "Tahsilat al" on the visit detail and fault detail for whoever may collect,
  and on the technician's home. The dialog shows the customer's balance,
  takes amount, method and note, and goes through the outbox (one entry per
  collection, its id the idempotency key), so it works offline.
- "Cebim": the technician's pocket balance, today's collections and receipts.
- Cash screen: pockets with their holder, and "Teslim al" for the office.
- Ledger settings: the field collection limit.

## Acceptance

- [ ] A collection retried with the same key arrives once.
- [ ] The customer's balance and the technician's pocket move together.
- [ ] A handover empties the pocket into the main till.
- [ ] A technician cannot collect from a customer not assigned to them, above
      the firm's limit, or cancel a collection.
