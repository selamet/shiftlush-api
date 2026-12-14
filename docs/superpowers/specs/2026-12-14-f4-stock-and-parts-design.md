# F4 — Stock and parts

Roadmap issue #144. Decided without a round of questions, per the standing
instruction to finish the roadmap in order; each call below is ours.

## Why

Parts are the second half of a repair's price and the thing technicians run
out of on site. Until now a fault carried `parts_used` as free text and
`parts_amount` typed by the office at close; nothing knew what was in the
store or in a van.

## Decisions

- **Van stock: yes.** The roadmap's open question. Each technician may have
  one van store (araç stoğu); a firm that does not use vans works from the
  main store alone. A part used on a job comes out of the user's van, else
  the main store, unless a store is named.
- **Use is never refused for want of stock.** The part was used: the store
  goes below zero and the report shows it short. Transfers, adjustments and
  purchase cancellations out of a store are refused below zero
  (`409 STOCK_INSUFFICIENT`); a count sets what was counted.
- **Purchases post to F0.** A purchase is a credit on the supplier's account
  for net plus VAT (new movement source `purchase`); cancelling it reverses
  that movement and takes the parts back out. The part's cost price becomes
  the last purchase's unit cost.
- **Fault pricing.** While a fault is open (up to `resolved`), its parts
  amount is the sum of its usages at the part's sale price when used (net of
  VAT); with no usages it is cleared. The office can still state amounts at
  close, which wins. A closed or cancelled fault takes no more parts
  (`409 PART_USE_CLOSED`).
- **Visits** record parts used (stock drops); they are not billed per visit —
  the contract covers maintenance. Billing parts on a visit is a non-goal.
- **Critical level.** Per part, across every store. The office
  (`notify_stock`: owner, admin, operations) is told once when on-hand falls
  to or below it (`stock_critical`, e-mailed), and again only after it has
  risen above.
- **Offline.** Usage creation is replay-protected (Idempotency-Key), like
  every create; the web queues it with the outbox.
- **Old faults** keep `parts_used` as text.

## Model

`apps/stock`: `Part` (code unique per firm, unit, sale and cost price, VAT
rate, critical level), `Store` (one main, one van per technician),
`StockLevel` (per part and store, written only with a movement, row-locked),
`StockMovement` (signed, immutable: purchase, purchase_cancel, transfer
in/out, use, use_return, adjustment, count), `Purchase` + `PurchaseLine`,
`PartUsage` (fault or visit, customer copied for technician scope).

## API

`/stock/parts/`, `/stock/stores/` (POST opens a van), `/stock/levels/`,
`/stock/movements/`, `/stock/purchases/` (+ `cancel`), `/stock/transfers/`,
`/stock/adjustments/`, `/stock/counts/`, `/stock/report/`,
`/stock/part-usages/` (DELETE takes a usage back).

Permissions: `stock` — everyone reads, the office and the accountant write;
`part_usage` — everyone reads, the field and the office write and take back,
scoped to the technician's customers. A data migration grants existing
firms' seeded roles.

## Non-goals

- Serial numbers, batches, multiple warehouses beyond main + vans.
- Average or FIFO costing: value at last cost.
- Supplier invoices as documents (e-invoice); the purchase is the record.
- Billing parts used on a maintenance visit.
