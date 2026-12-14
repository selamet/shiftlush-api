# F6 — Cheques and promissory notes

Issue #146. Roadmap: `2026-10-23-competitive-gap-roadmap.md`, F6. Needs F0.

## Why

Firms are paid by post-dated cheque and senet as often as by transfer. Today a
cheque is a collection "by transfer" with a note in the margin, the due date
lives in a drawer, and an endorsed or bounced cheque has no place in the books.

## Decisions made without asking (per the instruction not to stop for questions)

- **A note is its own document,** not a collection with a new payment method.
  Its lifecycle posts several times, and a bounce must undo all of it. The F0
  posting rules already do that for a document: `reverse_document`.
- **The portfolio is a system cash account.** There are two per currency, made
  on first use:
  - **"Çek/senet portföyü"** (`notes_in`) holds the notes received.
  - **"Verilen çek/senetler"** (`notes_out`) carries the firm's own given
    notes as a negative balance until each is paid.

  Their kind is `notes`; a person cannot make one by hand. They show on the
  day-end report like any other cash account.
- **A received note does not mark an invoice paid.** It lowers the customer's
  balance, so the statement and the aging report see it. Applying it to an
  invoice is left for later; most firms settle the invoice when the cheque
  clears.
- **Who:** the owner, admin and accountant (resource `notes`). Operations
  records collections in the field, not notes.
- **The reminder** comes 3 days before the due date, once per note and due
  date, to whoever receives billing notifications (`notify_billing`).
  E-mailing it is on by default.

## Approaches

1. **A note document posting through F0 (chosen).** One code path writes
   movements; bounce and return are a reversal; the ledger stays the single
   truth.
2. **A note as a collection with `method = cheque`.** It reuses invoice
   application. But endorsement, collection and bounce would each need a
   second document, and cancelling a collection is not the same as a bounce on
   a later date.
3. **A register outside the ledger.** It is simple, but the money it
   represents would never reach the statements, which is the gap F6 is meant to
   close.

## Design

**Received notes:**

| Step | Books |
|---|---|
| In hand (received) | Customer credit, portfolio in |
| At bank | Nothing moves |
| Back to in hand | Nothing moves |
| Endorsed | Supplier debit, portfolio out |
| Collected | Portfolio out, the chosen bank or till in |
| Bounced or returned | Every posting of the note reversed |

**Given notes:**

| Step | Books |
|---|---|
| Given | Supplier debit, `notes_out` out |
| Paid | The chosen bank or till out, `notes_out` in |
| Bounced or returned | Every posting reversed |

**Allowed moves:**
- in_hand → at_bank, endorsed, collected, bounced, returned
- at_bank → in_hand, collected, bounced
- endorsed → bounced (the supplier brings it back)
- given → paid, bounced, returned

Any other move is `409 NOTE_MOVE_NOT_ALLOWED`.

**Endpoints:**
- `GET /notes/`, filtered by side, kind, status, open, `due_from`/`due_to`
  (the calendar), account and a search.
- `POST /notes/`.
- `POST /notes/{id}/move/`.

Each step is kept as a `NoteEvent`, which is the note's history.

## Left to the builder

- No partial collection of a note.
- No interest or protest fees.
