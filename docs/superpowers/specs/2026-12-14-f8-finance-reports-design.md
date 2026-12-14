# F8: Finance reports

Roadmap issue #148. No questions were asked before building it, following the
standing instruction to finish the roadmap in order. Every decision below was
made by the implementer.

## Reports

All of them are read-only and computed from F0's movements and M3's plan.
Each returns JSON, or a CSV file with `export=csv`. The CSV follows the M7
export: UTF-8 with a BOM, `;` as separator, decimal comma, and headers and
labels in Turkish (kept in `apps/ledger/data/report_labels.py`).

| Endpoint | What |
|---|---|
| `GET /finance/day-end/?date=` | Money in and out on one day, by cash account and by the user who recorded the movement, in one block per currency. A reversal counts the other way. |
| `GET /finance/aging/?as_of=` | What each customer owes, split into 0–30, 31–60, 61–90 and 90+ days. Credits pay the oldest debits first (FIFO). Customers in credit or at zero are left out. |
| `GET /finance/staff-collections/?start&end` | For each technician's pocket: what came in during the period (collected), what went out (handed over), and what is in it now. |
| `GET /finance/maintenance-matrix/?year=` | Lifts by month. A month is done, cancelled, missed (still planned after its due date) or planned; a month with no plan is absent. |

## Permissions

- **The three money reports** use the `ledger` resource, so the owner, admin
  and accountant can read them.
- **The matrix** uses `planned_visit`, the resource for reading the plan. A
  scoped technician sees only the lifts of the customers assigned to them.

## Non-goals

- **PDF exports.** The web prints its report screens instead.
- **Maintenance profitability** (contract income against labour and parts).
  The roadmap places it after F4 has been running long enough to have parts
  data.
