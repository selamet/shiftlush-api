# F9 — e-Fatura and e-Arşiv

Issue #149. Roadmap: `2026-10-23-competitive-gap-roadmap.md`, F9. Needs F0.

## Why

Today the office issues the invoice in another program and types its number
into ShiftLush. That is the step where numbers are mistyped and invoices are
forgotten. Sending from ShiftLush makes the integrator's number the only
number.

## Decisions made without asking (per the instruction not to stop for questions)

- **Each firm brings its own integrator contract.** ShiftLush does not resell.
  This matches F7 (SMS): the firm's name, its contract, its cost.
- **No integrator adapter ships yet.** Every integrator (Sovos, Uyumsoft,
  Logo, Mysoft, Paraşüt) needs a contract and a sandbox before its API can be
  trusted. An adapter written blind would send legal documents nobody has
  tested.
  - So the milestone ships everything that does not depend on the
    integrator: the flow, the records, the rules, the screens and the portal.
  - It also ships a provider interface the first adapter will implement:
    `is_registered`, `send`, `status`, `pdf` and `cancel`.
  - Production shows "no integrator connected". Tests and development use an
    in-memory integrator (`EINVOICE_PROVIDER_OVERRIDE = "fake"`).
- **Who:** the people who already issue invoices (the `invoice` resource).
  There is no new permission.
- **The cancel window for e-Arşiv is 7 days** from the invoice date. An
  e-Fatura is never cancelled by the sender: the recipient rejects it, or the
  firm issues a return invoice.
- **A rejected e-Fatura cancels its draft.** The ledger debit is reversed with
  it. If a collection already pays the invoice, the cancellation is refused
  as everywhere else; the e-invoice still shows "rejected", and the office
  reverses the collection first.
- **The portal** shows the customer's sent and accepted e-invoices with their
  PDF. Cancelled and rejected ones are not shown.

## Approaches

1. **Send, then issue with the returned number (chosen).**
   - The draft is issued by the existing `billing.issue`, so the ledger, paid
     status and statements work unchanged.
   - Everything that could refuse the issue is checked before the integrator
     is called: draft state, unpriced lines and a closed period.
   - That leaves one failure case: the integrator accepted but the database
     write failed. It is logged at ERROR, so it reaches Sentry.
2. **Issue first, then send.** The firm's books would hold a number the
   integrator never gave; with integrator-assigned series that is wrong by
   construction.
3. **Queue the send in the background.** This is safer against slow
   integrators. But the office wants the number at once, and a single send
   is quick. It can move to the queue when a real integrator shows it is slow.

## Design

**Records:**
- `EInvoiceSettings`, one per firm: integrator, username, encrypted password
  and sender label.
- `EInvoice`, one per draft: kind, status (sent, accepted, rejected,
  cancelled), number, ETTN, the integrator's reference and its message.

**Kind:**
- e-Fatura when the customer's 10-digit tax number is registered.
- e-Arşiv otherwise.
- With no number, e-Arşiv to GİB's unknown-individual number `11111111111`.

**Endpoints:**
- `GET` and `PATCH /e-invoice/settings/`. The password is write-only;
  `connected` says whether an integrator is available.
- `POST /e-invoices/` with `draft`: send and issue.
- `GET /e-invoices/`.
- `POST /e-invoices/{id}/refresh/`.
- `POST /e-invoices/{id}/cancel/`.
- `GET /e-invoices/{id}/pdf/`.
- `GET /portal/e-invoices/` and `GET /portal/e-invoices/{id}/pdf/`.

A daily job, `refresh_e_invoices` at 07:30, follows every invoice still at
"sent".

## Left to the builder

- **The first real adapter,** when a firm brings a contract and sandbox
  credentials. It is one class in `apps/einvoice/providers.py` and an entry in
  `Integrator`.
- **Return invoices** (iade faturası) are not built.
