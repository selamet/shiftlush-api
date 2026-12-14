# API changelog

What changed in the published contract, and whether a client has to do anything
about it. `openapi/v1.yaml` is generated, so it records *what* changed; this file
records *why*, and it is the only place a breaking change is allowed to be
announced.

**Rules.** Adding an endpoint, an optional request field, a response field or an
error code is backwards compatible. Removing or renaming any of them, making an
optional field required, or narrowing an enum is breaking and needs a new
version — a client switching on a code it no longer receives falls through to
nothing, and nothing is the one outcome that produces no bug report.

CI enforces the first half of this: `oasdiff` fails the build on a breaking
change, and the schema is regenerated and diffed on every commit so the contract
cannot drift from the code.

---

## v1 — unreleased

Phase 1. The contract is not frozen until the first production deployment;
until then breaking changes are made in place and recorded here rather than
carried as compatibility shims nobody will ever remove.

### Added

- **Authentication** — register, login, refresh, logout, password reset,
  e-mail verification, `/auth/me`. The refresh token lives in an httpOnly
  cookie and is rotated on every use; a replayed token revokes every session.
- **Company** — `/company`, a singleton with no id in the path. The only
  company a request can address is the one in its token.
- **Users and invitations** — `/users` (read and update only) and
  `/invitations`. Accounts are created by invitation; there is no endpoint that
  sets somebody else's password, and no endpoint that deletes a user.
- **Address lookup** — provinces, districts and neighbourhoods, read-only.
- **Reverse geocoding** — `GET /geocode/reverse?lat=&lng=`, so the map picker
  never calls a geocoder itself. It answers with the **ids** of the province,
  district and neighbourhood the point resolved to, a `confidence` for each, and
  an `unmatched` list naming the levels that did not resolve. Nothing from the
  provider's own payload is forwarded, which is what keeps the provider
  replaceable without a client change.

  A level is either matched or explicitly not: below the similarity threshold,
  on a tie between two equally good rows, or under a parent that did not match,
  the answer is `null` and a name in `unmatched` rather than a best guess. A
  client should treat that as "ask the user", not as "empty because nothing was
  found yet".

  Provider failures and timeouts answer `503 SERVICE_UNAVAILABLE` — an existing
  code, deliberately, so no client has to learn a new one for a case whose
  handling is the same as every other unavailable dependency. Exhausting the
  rate limit answers `429 THROTTLED`, which is the first endpoint in this API to
  do so.
- **Customers**, **complexes and buildings**, **elevators**, **contracts** —
  full CRUD with soft delete. Contract state changes are their own endpoints
  (`terminate`, `renew`) rather than a status field, because they touch several
  tables and have rules a client should not be trusted to apply.
- **QR** — `/elevators/{id}/regenerate-qr`, `/elevators/by-qr/{token}`, and
  `/elevators/labels`, which returns a printable A4 sheet of twelve labels.
- **Attachments** — `/attachments/upload-url`, `/attachments`,
  `/attachments/{id}/download-url`. File bytes never pass through the API; the
  client uploads straight to storage with a signed URL and confirms afterwards.
- **Audit log** — `/audit-logs`, read-only, owners and administrators only.
- **`Idempotency-Key`** on create endpoints. The same key returns the same
  response; the same key with a different body is refused with 409.
- **`ErrorCode` and `ErrorResponse`** components, generated from
  `core/error_codes.py`. Every code the API can return is in the contract, and
  the frontend's CI fails if one of them has no Turkish message.
- **Maintenance visits** — `POST/GET /maintenance-visits/`,
  `GET/PATCH/DELETE /maintenance-visits/{id}/`,
  `POST /maintenance-visits/{id}/set-checklist/`. Records a technician's
  routine maintenance visit against an elevator, with a 16-item checklist,
  and recalculates the elevator's `next_maintenance_date`. A technician may
  create their own visit and attach an optional photo to it, but only
  `OWNER`/`ADMIN` may edit or delete one afterwards. Elevators gain read-only
  `last_maintenance_date` and `next_maintenance_date`, and attachments accept
  `maintenance_visit` as an `object_type`.
- **Notifications** — the signed-in user's own, and nobody else's. Every role
  may use these; an owner cannot read a colleague's.
  - `GET /notifications/` — newest first, paginated, `?unread=true|false` and
    `?kind=`. Each row is `{id, kind, subject_type, subject_id, data, read_at,
    created_at}`.
  - **No sentence in the response.** The client renders the Turkish from
    `kind` (the new `NotificationKind` enum) and `data`, which holds the facts
    the sentence needs, captured when it was raised. Dates in `data` are ISO
    strings. `subject_type` (`contract`, `elevator`) and `subject_id` are for
    the link.
  - `GET /notifications/unread-count/` — `{count}`, for the bell.
  - `POST /notifications/{id}/read/` — idempotent; marking twice keeps the first
    `read_at`. Somebody else's id is `404 NOT_FOUND`, as for one that never
    existed. Answers with the notification.
  - `POST /notifications/read-all/` — answers `{count}`, how many changed.
  - `GET /notifications/preferences/` — every kind with its `email` flag,
    defaults filled in: on for the four contract kinds, off for
    `maintenance_overdue`. In-app delivery is always on.
  - `PUT /notifications/preferences/` — the same list back. It replaces the
    flags: a kind left out returns to its default, and an unknown kind or the
    same kind twice is `400 VALIDATION_ERROR`.
  - Nothing here creates a record, so none of it takes `Idempotency-Key`; both
    POSTs converge on a retry by themselves.
  - Only the server raises notifications (the M2 contract jobs). An e-mail copy
    goes out after the job commits, when the recipient's preference allows it.
- **Maintenance plan** (M3) — one `planned-visit` per lift under an active
  contract per month, created by a daily job for this month and next, and
  closed by the visit that does the work. Owners, admins and operations
  arrange it; technicians read it; accountants have no access.
  - `GET /planned-visits/?period=YYYY-MM` — `period` is required. Filters:
    `technician` (an id, or `me`), `unassigned`, `status`, `due_before`
    (inclusive), `district`, `customer`, `elevator`. Route order by default
    (district, neighbourhood, building, lift); `?ordering=due_date` too. Each
    row carries the elevator, building, neighbourhood, district and customer
    names, `technician_name`, `is_overdue`, and `latest_visit_status` — the
    status of the linked visit. `planned` with a `latest_visit_status` means
    tried, not done.
  - A technician sees their own rows and the unassigned rows of the customers
    they are assigned to. Another technician's row is `404`.
  - `GET /planned-visits/{id}/` — one row, found by id alone.
  - `PATCH /planned-visits/{id}/` — `technician` (an active user of your firm,
    or `null`) and `planned_date`. Sets `manually_edited`, after which the daily
    job never changes or cancels the row.
  - `POST /planned-visits/bulk-assign/` — `{ids, technician}`, all or nothing:
    one id that is not yours refuses the request with `400` on `ids`, and
    nothing changes. Answers `{count}`. No `Idempotency-Key`; a retry converges.
  - `GET /planned-visits/summary/?period=` — `total`, `by_status`,
    `unassigned`, `overdue`, and per technician `planned`, `done`,
    `cancelled`, `overdue`. The list filters apply.
  - There is no create and no delete: the rows are the server's.
  - **Recording a visit closes the row** for that lift and month: `completed`
    makes it `done`; `incomplete` and `access_denied` leave it `planned` with
    the attempt linked. Deleting the visit reopens the row, and moving its date
    to another month moves the link. Nothing changes in the visit endpoints'
    requests or responses.
  - New notification kind **`visit_assigned`**, `{period, count}`, with
    `subject_type: "plan"` and the recipient's id as `subject_id`. One per
    technician, month and assignment action (the daily job, a PATCH, a bulk
    assignment), never one per row. E-mailed by default.
  - New enum `PlannedVisitStatus`: `planned`, `done`, `cancelled`.
- **Faults** (M4) — from the first report to the closed job.
  - `GET/POST /faults/`, `GET/PATCH /faults/{id}/`. Filters: `status`,
    `priority`, `channel`, `technician`, `elevator`, `customer`,
    `reported_at_after`/`reported_at_before`. `?ordering=priority_rank,reported_at`
    is the board: emergencies first, then the oldest. Each row carries the
    elevator, building and customer names, `reference` (six characters, for the
    phone), every timestamp, and the derived `response_time_seconds` and
    `resolution_time_seconds`.
  - `POST /faults/` — owner, admin, operations and technician. Starts `open`,
    or `assigned` with a `technician`. `someone_trapped: true` makes it
    `emergency` whatever `priority` says. `stopped_elevator: true` puts an
    `active` lift `out_of_service`. A technician reports only on their
    customers' lifts and may name only themselves. Replay-protected like every
    create.
  - Transitions, each its own endpoint so no timestamp is the client's:
    `assign` (office; also reassigns), `arrive` and `resolve` (the assigned
    technician, or the office), `close` and `cancel` (office; `cancel` needs a
    `reason`). From the wrong state each answers `409
    FAULT_TRANSITION_NOT_ALLOWED`, a new code. `resolve` takes
    `resolution_notes`, `parts_used` and `restore_service`, which puts an
    `out_of_service` lift back to `active`.
  - `billable` is derived at resolve from the contract that covered the lift on
    the day of the report: maintenance only → yes, maintenance and repair →
    only with `parts_used`, full coverage → no, none → yes. `PATCH` with
    `billable` overrides it and sets `billable_overridden`; resolve then keeps
    the office's answer.
  - `PATCH` is the office's: `priority`, `description`, `billable`. No
    `DELETE`; a mistaken fault is cancelled.
  - Accountants have no access. Technicians see the faults of their customers.
  - New enums `FaultStatus`, `FaultPriority`, `FaultChannel`.
- **`POST /public/elevators/{qr_token}/faults/`** — a resident's report from
  the QR sticker, with no account. The only unauthenticated write.
  - Body: `description`, `someone_trapped`, `elevator_stopped`, and optional
    `reporter_name` and `reporter_phone`. Answers `202 {"reference"}` and
    nothing else; an unknown sticker is `404`.
  - Priority comes only from what the resident says: trapped → `emergency`,
    stopped → `high`, otherwise `normal`.
  - A report on a lift that has an open or assigned public report from the
    last 30 minutes is added to it, and answers with its reference.
  - Throttled per sticker (5/hour) and per address (20/hour); `429 THROTTLED`
    with the usual `RateLimit-*` headers.
  - No `Idempotency-Key`: there is no user to key it by, and the merge absorbs
    a retry.
- **Attachments** accept `object_type: "fault"`. A technician may attach photos
  to a fault assigned to them.
- **Notifications:** new kinds `fault_reported`, `fault_emergency`,
  `fault_assigned`, `fault_resolved`, linking to the fault
  (`subject_type: "fault"`). `fault_emergency` is always e-mailed: the
  preference list marks it `locked: true` (a new read-only field on every
  entry), and turning it off is `400` with the new code
  `NOTIFICATION_EMAIL_LOCKED`.
- **Periodic inspections** (M5) — what the accredited inspection body found,
  and what is due before the municipality seals a lift.
  - `GET/POST /inspections/`, `GET/PATCH /inspections/{id}/`. Write: owner,
    admin, operations. Read: those, and technicians for their customers' lifts.
    Accountants have no access. No `DELETE`. Filters: `elevator`, `label`,
    `kind`, `due_before` (next inspection, inclusive), `correction_before`
    (inclusive), `has_open_nonconformities`.
  - `POST` takes `elevator`, `kind` (`periodic` or `follow_up`, which needs
    `follows`), `inspected_on`, `inspection_body`, `report_number`, `label`,
    an optional `next_inspection_due` (a year on by default; a follow-up keeps
    the cycle of the inspection it follows) and an optional `nonconformities`
    list. `next_inspection_due` must fall after `inspected_on`
    (`END_DATE_BEFORE_START_DATE`, the code the elevator form used to give).
  - The read side carries `correction_deadline` (derived from the label:
    yellow 120 days, red 60, blue by the next inspection, green none — a
    follow-up counts from the original inspection), `days_left`,
    `lift_usable`, `sealed_if_missed` and the `nonconformities`.
  - `PATCH` corrects an inspection, and links its report PDF with `report`:
    an attachment of this inspection (`object_type: "inspection"`, new) filed
    as `inspection_report`. Anything else is `422 ATTACHMENT_TARGET_MISMATCH`.
  - Recording one updates the elevator's five inspection fields from the
    latest inspection. A red label puts an `active` lift `out_of_service`; a
    later non-red result puts it back.
  - `POST /inspections/{id}/nonconformities/`, `GET/PATCH /nonconformities/{id}/`
    (`status`, `fixed_on`, `description`; fixed with no date means today).
  - `POST /nonconformities/{id}/open-fault/` opens an M4 fault for the defect,
    `high` for red and `normal` otherwise, and links it in `fault`. `201`; `200`
    with the existing fault if it already has one.
  - `GET /inspections/due/?days=` — inspections and open correction deadlines
    in the window (default 60 days), overdue ones included, ordered by date.
  - New notification kinds `inspection_due`, `correction_deadline_near`,
    `correction_deadline_passed` and `inspection_red_label`; the last two are
    always e-mailed and listed as `locked`.
  - New enums `InspectionResultLabel`, `InspectionKind`, `NonConformityStatus`,
    `InspectionDueType`.

- **Customer portal** (M6) — a customer's contacts read their own lifts and
  report faults, on a principal of their own.
  - **A separate session.** Portal tokens carry `aud: "portal"` and a
    `portal_account_id`; staff endpoints refuse them with `401`, and portal
    endpoints refuse staff tokens with `401`. The contract names the scheme
    `portalJwtAuth`. The refresh token is the `portal_refresh` cookie, scoped to
    `/api/v1/portal/` and rotated on every use, with the staff replay rules.
  - Anonymous: `POST /portal/auth/accept`, `login`, `refresh`, `logout`,
    `password-reset`, `password-reset/confirm`. The same throttle and the same
    lockout as the staff sign-in (per e-mail and address), in a key space of
    their own. Answers carry `{access, account}`.
  - `GET /portal/me` — the account, the contact's and customer's names, and the
    firm's name and phone.
  - Read-only, narrowed to the account's customer: `/portal/elevators/`,
    `/portal/visits/` (`?elevator=`), `/portal/inspections/` (`?elevator=`),
    `/portal/faults/` (`?elevator=`, `?status=`), each with `/{id}/`. Another
    customer's record is `404`. The portal's serializers name their fields one
    by one: no work notes or checklist notes, no billable flag, no contract
    money, no technical data or internal notes, no public reporter's contact
    details, and the technician by first name only.
  - Photos and report PDFs are listed by id; `GET /portal/files/{id}/download-url/`
    signs one, for the customer's visit photos, inspection reports and fault
    photos only.
  - `POST /portal/faults/` — `elevator`, `description`, `someone_trapped`,
    `elevator_stopped`. The public report's priority mapping, without its
    honeypot or merge. Replay-protected by `Idempotency-Key`, now keyed by the
    portal account for these requests. Raises the usual fault notifications.
  - Faults gain the `customer_portal` value of `FaultChannel`.
  - Office: `POST /customers/{id}/portal-invitations/` (`{contact}`; the
    contact must be the customer's — `CONTACT_NOT_OF_CUSTOMER` — and have an
    e-mail — `CONTACT_HAS_NO_EMAIL`; an active account is
    `409 PORTAL_ACCOUNT_ALREADY_ACTIVE`, an e-mail another active account uses
    `409 PORTAL_EMAIL_IN_USE`), `GET /customers/{id}/portal-accounts/`,
    `POST /portal-accounts/{id}/deactivate/`. Owner, admin and operations.
    Accounts carry a `status` (`PortalAccountStatus`: `invited`, `active`,
    `inactive`). A contact that is deleted closes its account at once.

- **Invoice drafts** (M7) — what the firm will bill each contract for a
  period, for the accountant to check, complete and record as issued. Drafts,
  not invoices: issuing stays in the firm's e-Fatura / e-Arşiv system.
  - Owner, admin and accountant read and write (`invoice` resource);
    operations and technicians have no access.
  - `GET /invoice-drafts/` — filters `status`, `customer`, `contract`,
    `period` (`YYYY-MM`, drafts overlapping that month) and `needs_price`.
    `GET/PATCH /invoice-drafts/{id}/` (`notes`, draft only). Each draft carries
    its `lines`, `subtotal`, `vat_amount`, `total` (strings, two places;
    `total` is `subtotal + vat_amount` exactly), `vat_rate` copied at
    generation, and `needs_price`. No create and no delete.
  - Lines: `POST /invoice-drafts/{id}/lines/` adds a `manual` line;
    `GET/PATCH/DELETE /invoice-lines/{id}/` (`description`, `quantity`,
    `unit_price`). Draft only; totals recompute. `amount` is rounded half-up
    once, from the exact value: a fee prorated by covered days bills
    `unit_price × months × covered_days / period_days` (20 of 30 days of 600.00
    is 400.00), and its description states the days ("20/30 günü"); `quantity`
    is shown to four places for the reader. Typing a `quantity` replaces the
    fraction. Entering a price clears `needs_price`. Removing a fault line
    frees the fault.
  - Transitions: `issue` (`invoice_number`, `invoice_date`; freezes the draft;
    refused with `422 INVOICE_LINES_NEED_PRICE` while a line has no price; a
    number already issued in the firm is `409 DUPLICATE_INVOICE_NUMBER`),
    `mark-paid` (`paid_on`, from `issued`), `cancel` (`reason`, from `draft` or
    `issued`; releases the draft's faults and its period, which the next run
    drafts again). From the wrong state: `409 INVOICE_TRANSITION_NOT_ALLOWED`.
  - `GET /invoice-drafts/export.csv` — the filtered list, every row, for
    Turkish Excel: semicolons, UTF-8 with a BOM, decimal commas, dates as
    DD.MM.YYYY. `GET /invoice-drafts/{id}/pdf/` — one page, marked
    "TASLAK — fatura değildir" until issued; `503` where the PDF renderer is
    not installed.
  - Generated by the daily `draft_invoices` job: periods aligned to the
    contract start and stepped by `billing_period`, fees prorated by covered
    days (flat, or per lift for the days each lift was on the contract), one
    line to price per billable fault closed in the period. A terminated
    contract's final period is drafted up to and including its termination
    date. A contract with no
    VAT rate gets no draft and raises `billing_vat_missing` instead.
  - New notification kinds `billing_vat_missing` and `invoice_drafts_ready`.
  - New enums `InvoiceStatus` and `InvoiceLineKind`; `NotificationKind` grows.

- **Monthly customer report** — on the 1st, last month's PDF per customer,
  stored as a `monthly_report` attachment and mailed to the contacts with
  `receives_monthly_report`.
  - `GET /customer-reports/`, `GET /customer-reports/{id}/`,
    `POST /customer-reports/{id}/send/` (`Idempotency-Key` required),
    `POST /customer-reports/preview/` (PDF, nothing stored),
    `POST /customer-reports/{id}/regenerate/` (owner, admin) and
    `GET /customer-reports/{id}/download-url/`.
  - The portal lists a customer's own reports among its files.
  - `monthly_report` attachments cannot be uploaded (`400
    CATEGORY_NOT_UPLOADABLE` on `category`) or deleted
    (`409 REPORT_FILE_CANNOT_BE_DELETED`), and technicians do not see them.
  - New notification kind `monthly_reports_ready`; `AttachmentCategory` gains
    `monthly_report`.
- **Error code `IDEMPOTENCY_KEY_IN_FLIGHT` (409)** on every replay-protected
  `POST` (issue #155).
  - The `Idempotency-Key` is now reserved before the work starts, not stored
    after it. A request that arrives while an earlier one with the same key is
    still running is refused with this code, and nothing is done.
  - Before this, both requests ran: a timed-out report send that was retried
    mailed every recipient twice.
  - A request's work and its stored answer commit together. A failed request
    (any non-2xx, or a crash) is rolled back and releases its key, so the retry
    runs. A reservation left by a request that never finished is released after
    60 seconds; if that request was in fact still working, its work is rolled
    back and it answers `409 IDEMPOTENCY_KEY_IN_FLIGHT` too.
  - Backwards compatible: a new code on a status the endpoints already return.

- **The ledger (F0)** — under `/ledger/`: each party's account, the firm's
  cash accounts, suppliers, the documents that move money, and the finance
  summary. A balance is never stored or typed in: it is the sum of the
  movements. Reading is owner, admin and accountant; collections and payments
  out are also recorded by operations, which reads the cash-account and
  supplier lists to pick from and a customer's balance on the customer page,
  and nothing else of the ledger; manual entries, transfers, opening balances
  and the closed-through date are the owner's and the accountant's alone. The
  technician has no access (`403`).
  - `GET /ledger/accounts/` — each account with its `balance` (debits less
    credits; positive means the party owes the firm), and `totals`
    (`receivables`, `payables`, `net`) beside the usual envelope, summed over
    every row the filters select. Filters: `kind`, `is_active`, `search`
    (name), `has_balance`, and `overdue` (owes, and has an issued invoice
    still unpaid older than `overdue_days`, 30 by default).
    `GET /ledger/accounts/{id}/` adds `last_movement`. `POST /ledger/accounts/`
    (owner, accountant) opens an account for a party that has none in the
    given `currency` — a staff member, mostly; a party that has one in that
    currency is `400 unique`.
  - **One account per party and currency.** A contract, and so an invoice, can
    be in any currency, and amounts in two currencies are never added. A
    customer's TRY account is made with the customer; its account in another
    currency is made by the first invoice in that currency, which posts there.
    A rename renames every account of the customer. Collections pay invoices
    of the account's own currency only (`400 CURRENCY_MISMATCH` on
    `applies`), and `overdue` looks at invoices in the account's currency.
  - `GET/POST /ledger/collections/`, `POST /ledger/collections/{id}/cancel/`.
    The body is `account`, `cash_account`, `amount`, `method`, `date` (today
    when omitted), `note` and `applies: [{invoice, amount}]`; none applied is
    an advance. Numbered `T-000001` per firm. An inactive account or cash
    account takes no new document (`400 does_not_exist`).
  - `POST /ledger/collections/{id}/apply/` with `{applies: [{invoice,
    amount}]}` settles invoices from a standing collection — an advance
    operations took at the door, say. It **requires** `Idempotency-Key`.
    Each invoice up to what it still owes (`400 OVERPAYMENT_ON_INVOICE` on
    `applies`), all together up to the collection's unallocated amount, its
    amount less what it already applies (`400 invalid` on `applies`, as for
    a create that applies more than it brought in); an invoice this
    collection already pays is `400 unique` on `applies`. The collection's own
    customer and currency only; a cancelled collection is
    `409 ALREADY_REVERSED`. It moves no money — the collection posted when it
    was recorded — and answers the collection with its `applies`. Owner,
    admin, accountant and operations.
  - `GET /ledger/accounts/{id}/open-invoices/` — what `apply` (and a create's
    `applies`) can pay on this account: its customer's issued invoices in its
    currency with something left, oldest first, as `[{id, invoice_number,
    invoice_date, total, remaining}]`, unpaginated; empty for a supplier or
    staff account. Readable by operations too, which sees no balance here.
  - `GET/POST /ledger/payments-out/` (numbered `O-…`), `/manual-entries/`
    (with a required `reason`), `/transfers/` (`kind` `account` or `cash`)
    and `/opening-balances/` (on an account or a cash account), each with
    `POST …/{id}/cancel/`, which posts the reversal; a second cancel is
    `409 ALREADY_REVERSED`. No document is ever edited or deleted.
  - Every document create **requires** `Idempotency-Key` (`400
    IDEMPOTENCY_KEY_REQUIRED` without it); a retry with the same key and body
    answers the first response and records nothing more.
  - `GET/POST/PATCH /ledger/cash-accounts/` with `balance`, and
    `GET /ledger/cash-accounts/{id}/movements/`, newest first. A cash
    account's `currency` cannot change once it has a movement. The list and
    detail are readable by operations too, in a picker shape (`id`, `name`,
    `kind`, `currency`, `is_active`; schema `CashAccountListItem`, a oneOf of
    `CashAccountRead` and `CashAccountPicker`) with no `balance` or `iban`, and
    `?ordering=balance` ignored; the movements are not readable by operations.
  - `GET/POST/PATCH /ledger/suppliers/`. A supplier is created with its
    account, which follows a rename.
  - `GET /ledger/finance/summary/?period=today|yesterday|week|month` — a
    `currencies` list, one entry per currency (amounts in two currencies are
    never added): `receivables` and `payables` today, `cash_accounts` (every
    cash account that is active, holds money or moved in the period, with
    `is_active`, its `balance` today and its `money_in` and `money_out` in the
    period), and `money_in`/`money_out`, which are those lines added up.
    Transfers between cash accounts and opening balances are neither in nor
    out, and a document cancelled within the period contributes nothing. Each
    cash line carries `role`: `default` for the main till, `carried_over` for
    a "Devir" till, blank otherwise. A Devir till holds the invoices M7 marked
    paid before the ledger existed, carried over as collections because
    nobody recorded which till they went to: on the first day its balance is
    historical money, not cash on hand, and the web labels it so. The
    accountant empties it into the real tills with transfers.
  - The default till and the Devir tills cannot be made inactive
    (`PATCH … {is_active: false}` is `400 invalid` on `is_active`).
  - `GET /ledger/accounts/{id}/statement/?start=&end=` — the account's
    statement: `opening` (the balance before `start`, 0 without one), `rows`
    (`movement_id`, `date`, `description`, `debit`, `credit`, the running
    `balance`, `document_type`, `document_id`, `is_reversal`; a cancelled
    document is two rows that net to zero), `total_debit`, `total_credit` and
    `closing`. Both dates are optional and inclusive; `start` after `end` is
    `400 END_DATE_BEFORE_START_DATE` on `start`. The same as
    `…/statement.csv/` (UTF-8 with a BOM, `;`, decimal comma) and
    `…/statement.pdf/` (`503` without the renderer). `POST
    …/statement/send/` with `{start, end}` **requires** `Idempotency-Key` and
    e-mails the PDF to the customer's contacts who receive reports, after the
    request commits; it answers `{recipients}`, and none is
    `409 REPORT_NO_RECIPIENT`. Owner, admin and accountant; operations gets
    `403`.
  - `GET/PATCH /ledger/settings/` (owner, accountant) —
    `{closed_through: date|null}`. Nothing can be dated on or before it
    (`400 PERIOD_CLOSED`); a date after today is `400 invalid`; moving it back
    or clearing it reopens the books. Every change is on the audit trail.
  - `GET /customers/` and `GET /customers/{id}/` gain `accounts`
    (`[{id, balance, currency}]`, one per currency, TRY first) for the roles
    that may see balances (owner, admin, accountant, operations). It is absent
    for the technician, and so optional in the contract.
  - Every id in a request is looked up in the requesting firm only; another
    firm's is `400 does_not_exist` on that field, as an unknown id is.
  - Errors: `400 CURRENCY_MISMATCH`, `400 PERIOD_CLOSED`,
    `400 OVERPAYMENT_ON_INVOICE`, `409 ALREADY_REVERSED`.
  - New enums `LedgerAccountKind`, `CashAccountKind`, `CashAccountRole`,
    `TransferKind`, `LedgerDirection`, `CashDirection` and `MovementSource`.

### Changed

- **The notification kind enum grew** (`monthly_reports_ready`) and so did
  `AttachmentCategory` (`monthly_report`). A client that switches on either must
  handle values it does not know; `oasdiff` reports each addition as a
  breaking response change.

- **Invoices post to the customer's account (F0).** Issuing a draft posts its
  total as a debit on the customer's account; cancelling an issued draft posts
  the reversal, and is refused with `409 INVOICE_HAS_COLLECTIONS` while a
  collection pays any of it (cancel the collection first). Drafts gain
  `collected` and `remaining`. `status` follows the collections: `paid` once
  they cover the total, with `paid_on` the date of the latest of them, and
  back to `issued` when one is cancelled. A draft issued for a zero total owes
  nothing: it reads `paid` at once, with `paid_on` its `invoice_date`, and
  posts no movement. `cancel` now also accepts a `paid` invoice: with no
  collection behind it (a zero total) it cancels; with one it is
  `409 INVOICE_HAS_COLLECTIONS`, where it used to be
  `409 INVOICE_TRANSITION_NOT_ALLOWED`.
  - `POST /invoice-drafts/{id}/mark-paid/` is **deprecated** in favour of a
    collection with `applies`. It keeps working: it records a collection of
    everything the invoice still owes, dated `paid_on`, into the optional
    `cash_account` (the firm's main till when omitted) with the optional
    `method` (`transfer` by default, enum `PaymentMethod`). The main till is in
    TRY: an invoice in another currency with no `cash_account` is
    `400 CURRENCY_MISMATCH` on `cash_account` — pick a till in the invoice's
    currency.
  - A draft the previous release issues or marks paid while a deploy is in
    flight, after the carry-over migration, is posted (and, if paid,
    collected into the carried-over till) by the nightly `carry_over_invoices`
    job. Until then it reads `collected` 0, and its customer's balance leaves
    it out.
  - An `invoice_date` or `paid_on` after today, or inside the firm's closed
    period, is now refused with a `400` on the field the request sent:
    `invoice_date` for `issue` (`invalid` after today, `PERIOD_CLOSED` in a
    closed month), `paid_on` for `mark-paid`. No movement is dated in the
    future or in a closed month.

- **The customer portal has its own rate limit:** `PORTAL_RATE_LIMIT`,
  default `120/min` per portal account, instead of the staff user limit. Over
  it, the portal answers `429 THROTTLED` with the usual `RateLimit-*`
  headers.
- **Two first public reports on the same lift in the same instant make one
  fault**, not two. The second waits for the first and merges into it.

- **`PATCH /inspections/{id}/` and `PATCH /nonconformities/{id}/` are
  described with the fields they take.** The inspection edit was described
  with the create body, and the non-conformity edit with no body at all.
  Nothing on the wire changed.

- **`PATCH /faults/{id}/` is described with the fields it takes**
  (`priority`, `description`, `billable`). The contract used to describe the
  create body. Nothing on the wire changed.

- **Breaking: the elevator's inspection fields are read-only.**
  - `last_inspection_date`, `inspection_label`, `next_inspection_date`,
    `inspection_body` and `inspection_report_number` are no longer accepted by
    `POST` and `PATCH /elevators/`. Sending one is `400`, as for any unknown
    field. They are still returned.
  - The latest recorded inspection writes them, so the elevator cannot
    disagree with what the inspector said. Record an inspection instead.
  - Made in place, because v1 is unreleased and the only client
    (`shiftlush-web`) is changing its elevator form in the same milestone.
- **The notification kind enum grew** (four inspection kinds). A client that
  switches on `kind` must handle values it does not know; `oasdiff` reports
  each addition to the preference list as a breaking response change.
- **Foreign-key filters work.** `?elevator=`, `?customer=`, `?building=` and
  every other filter on a firm-owned record were answered with
  `400 VALIDATION_ERROR` (`invalid_choice`) for any id, including the
  elevator page's maintenance history. They now filter. Another firm's id
  still matches nothing.

- **Create and edit responses are described as what they return.**
  - Every create (`POST`) and edit (`PATCH`) on the business endpoints has
    always answered with the record as it is read: `id`, names, derived
    fields.
  - The contract described those responses as the request body echoed back.
    That was 6 creates and 8 edits (buildings, complexes, contracts, customer
    contacts, customers, elevators, maintenance visits, planned visits).
  - It now names the read schema, and the unused `…Write` response components
    are gone. Request bodies are unchanged.
  - Nothing on the wire changed, only the description of it. A generated client
    gains the fields it was already receiving.

- **`POST /maintenance-visits/` replays a retried request for 30 days, not 24
  hours.** A phone can hold a visit in its outbox for days. If the first send
  landed and only the response was lost, a retry on day three now returns the
  same visit instead of recording it again. Every other create keeps the
  24-hour window.

- **Contracts now end on their own.** A daily job (00:30 Istanbul) closes every
  `ACTIVE` contract whose `end_date` has passed:
  - **Without `auto_renew`:** it becomes `expired`, and its elevators become
    `uncontracted`.
  - **With `auto_renew`:** it becomes `renewed`, and an `active` successor
    carries the same terms and elevators into the next term.
  - **With `auto_renew` but no VAT rate:** the successor stays a `draft`.
  - Clients that never saw `expired`, or saw `renewed` only after a manual
    renewal, will now see both without anyone acting. Each change raises a
    notification (`contract_expired`, `contract_auto_renewed` or
    `contract_auto_renewal_blocked`).
- **Two daily notices:**
  - `contract_renewal_due`, `renewal_notice_days` before a contract ends.
  - `maintenance_overdue`, once an active-contract elevator's
    `next_maintenance_date` has passed.

- **What the visit screens needed** (all backwards compatible):
  - **Elevator detail** returns `last_maintenance_date` and
    `next_maintenance_date`. Both are read-only and derived from completed
    visits.
  - **`GET /maintenance-visits/technicians/`** returns the firm's active
    technicians as `{id, name}`, for the "who did the work" field. It is open to
    anyone who may read visits. The user list stays owners' and admins' only.
  - **`GET /maintenance-visits/`** filters by `visit_date_after` and
    `visit_date_before`, both inclusive.
  - **The contract** now describes the create response as `MaintenanceVisitRead`,
    which is what the view always returned. It used to describe the request body
    without an `id`. Edit responses are described the same way.
- **Breaking: `POST /maintenance-visits/` requires an `Idempotency-Key`
  header.**
  - Without it the request is `400 IDEMPOTENCY_KEY_REQUIRED`, and nothing is
    recorded.
  - This is the endpoint a phone retries from its outbox on a bad connection
    (spec 8.10), so a missing key would record a retried visit twice.
  - Generate the key once per visit form and reuse it on every retry.
  - Made in place, because the only client (`shiftlush-web`) creates no visits
    yet. The screen that will is the first to send it.
- **`POST` and `PATCH /maintenance-visits/` accept `items`.**
  - Same shape as `set-checklist`.
  - Applied in the same transaction as the visit, so one request records the
    whole form.
  - Sending `items` replaces the checklist; leaving it out keeps it.
  - The same item twice, or an unknown item, refuses the whole request.
  - Creating and editing a visit is now atomic: the visit, its checklist and
    the elevator's maintenance dates commit together or not at all.
- **`POST /maintenance-visits/` — `technician` must be an active user of your
  own firm.**
  - Before, any user id was accepted, including one from another firm, and the
    response then read back that user's name. Such an id is now
    `400 VALIDATION_ERROR`, reported on `technician` with the code
    `does_not_exist` — the same answer as an id that was never issued.
  - A technician may leave `technician` out, and the visit is recorded as theirs.
  - A technician who names somebody else gets `TECHNICIAN_RECORDS_OWN_VISITS`
    on the `technician` field.
  - Everyone else still has to send the field.
  - The same scoping applies to `PATCH`.
- **Every endpoint is now rate limited, so `429 THROTTLED` is reachable
  API-wide.** Twenty requests a minute per address without a token, three
  hundred a minute per user with one (§8.13). Until now only
  `/geocode/reverse` could answer 429; a client that treated it as a
  geocoding-only case has to handle it everywhere.

  Nothing in the contract changes shape: no request or response field moves, no
  error code is added — `THROTTLED` has been in the vocabulary since the first
  draft. What changes is which endpoints can produce it, which is why it is
  recorded here rather than left to the schema diff, where it does not appear
  at all.

  The anonymous limit is per address and applies to the endpoints that admit
  anonymous callers — login, refresh, registration, password reset. It is
  shared by everyone behind one office address, and it is deliberately low:
  twenty login attempts a minute from one address is not an honest client. The
  authenticated limit is per user, so an office of twenty people does not share
  one allowance, and a technician moving between wifi and mobile data does not
  get a fresh one on each network.

  `/geocode/reverse` keeps its own, smaller budget and is not counted twice.
  `/health` and `/ready` are not counted at all.

  **What a client should do.** Read `RateLimit-Remaining` and slow down before
  it reaches zero; on a 429, wait the number of seconds in `Retry-After` rather
  than retrying immediately. A client that retries a 429 straight away spends
  its next window on refusals and never recovers.

- **`POST /customers` now requires the identifier that matches the type.** An
  `individual` needs `national_id` and may not carry `tax_number` or
  `tax_office`; the four organisation types need `tax_number` and may not carry
  `national_id`. Refused with 400 and a per-field code —
  `FIELD_REQUIRED_FOR_CUSTOMER_TYPE` or `FIELD_NOT_VALID_FOR_CUSTOMER_TYPE`.

  Breaking: a field that was optional is now required. Made in place because v1
  is unreleased. The schema still lists both as optional, because OpenAPI cannot
  express "required depending on the value of another field" without splitting
  the model into a union — so a client that omits one gets a 400 rather than a
  type error, and the form has to show it.

  `PATCH` is deliberately narrower: the requirement is checked when the request
  carries the field or changes the type, never otherwise. A customer created
  before this change can still have its notes edited; it cannot have its
  identifier cleared, and it cannot be moved to a type it does not fit.

- **A tax number or national ID is unique within a company.** A second customer
  with one already in use is refused with 409 `DUPLICATE_TAX_NUMBER` or
  `DUPLICATE_NATIONAL_ID`. Soft-deleted customers release theirs, and two
  different companies may of course hold the same one.

- **`?search=` on `/customers` folds Turkish.** `sisli`, `şişli` and `ŞİŞLİ` all
  find `Şişli Site Yönetimi`; before, none of them did. No request or response
  field changes — the same query now returns the rows it always should have.

- **Marking a second contact primary succeeds** and moves the flag off the
  previous one, rather than answering 500. No client change is needed; a client
  that worked around it by clearing the old flag first can stop.

- **`POST /contracts` now requires `vat_rate`, and a contract with no rate no
  longer has a total.** Three things that used to be one number are now three
  different answers.

  Elevator maintenance is VAT-liable in Turkey, so a blank rate is an omission
  far more often than a decision — and the decision already had a way to say
  itself, `0.00`. A missing rate used to be read as zero, which produced a
  `monthly_total` that looked complete and was short by the VAT. Nobody
  re-reads a number that filled itself in; it surfaced at reconciliation months
  later, across every invoice raised from that contract.

  - `vat_rate` is **required on create** and may never be `null`. Breaking: an
    optional request field became required. Made in place because v1 is
    unreleased. `PATCH` stays partial — an existing contract can have its notes
    edited without restating its rate — but `"vat_rate": null` is a 400, so a
    rate cannot be cleared once it has been stated.
  - `vat_rate` must be between `0` and `100`. Refused with 400 on the field.
    The bound is not in the schema, because a money value crosses the wire as a
    string and OpenAPI cannot put a numeric range on one; the form has to show
    the 400. `2000` typed for 20% fit `decimal(5, 2)` and invoiced twenty times
    the agreed amount.
  - **`vat_amount` and `monthly_total` are now nullable.** They are `null` when
    no rate was ever stated. `monthly_subtotal` is still answered — that part is
    known. This is a behaviour change as well as a document one: those two
    fields used to answer `"0.00"` and the subtotal.
  - **`vat_status`** is new on `ContractRead`: `applied`, `zero_rated` or
    `unset`. A screen switches on it rather than inferring the case from a null,
    which is what a hint reading "VAT is not calculated" was doing by guesswork.
    Like every other enum here it is a code; the Turkish belongs to the
    translation file.

  A contract can still legitimately have no rate — `POST /contracts/{id}/renew`
  with `copy_terms: false` produces a draft whose terms are still being
  negotiated. That is why the column stayed nullable, and it is exactly the
  state `unset` was added to describe.

  Regenerate the client. TypeScript will point at every place that read
  `monthly_total` as always present, which is the list of screens that would
  have shown the wrong figure.

### Added since the first draft

- **The assistant (F12).** `POST /assistant/ask/` answers a question about the
  firm's own records with read-only tools scoped to the user's role, and
  returns the records it cites (`sources`: `key`, `type`, `id`, `label`) and
  the questions left this month (`remaining`). Off until the server has a key
  and the firm turns it on under `/assistant/settings/` (owner, admin). New
  resources `assistant` and `assistant_settings`; new error codes
  `ASSISTANT_NOT_SET_UP`, `ASSISTANT_OFF` and `ASSISTANT_LIMIT_REACHED`.

- **Installation and modernisation projects (F11).** `/projects/` tracks a
  new lift or a modernisation from quote to handover through seven fixed
  stages (`quote`, `contract`, `design`, `manufacture`, `installation`,
  `testing`, `handover`), each with a planned date, a done date, a
  responsible user and a note (`POST /projects/{id}/step/`). `advance` moves
  one stage forward; `handover` creates the lift (or updates the existing
  one for a modernisation); `cancel` reverses every posted instalment.
  Instalments must add up to `amount`; each is posted to the customer's
  account on its due date by a daily job (ledger source `project`). Filters:
  `status`, `stage`, `kind`, `customer`. New resource `projects`; new error
  codes `PROJECT_CLOSED` and `PROJECT_STAGE_NOT_ALLOWED`.

- **Location check-in (F10).** `POST /check-ins/`, with `visit` or `fault`,
  `latitude`, `longitude` and `accuracy_m`, records where the technician's
  phone was. It is judged `on_site`, `away` or `unknown` against the
  building's position. `GET /check-ins/` filters by `verdict`, `user`,
  `elevator` and date. Raw positions are wiped after 90 days. New resource
  `checkins`; new error code `CHECK_IN_EXISTS`.

- **e-Fatura and e-Arşiv (F9).** `POST /e-invoices/` sends a draft through the
  firm's integrator and issues it with the number the integrator returns.
  Follow it with `refresh`, `cancel` (e-Arşiv, within 7 days) and `pdf`.
  Settings are under `/e-invoice/settings/`; the customer sees its e-invoices
  under `/portal/e-invoices/`. No integrator adapter is connected yet:
  production answers `EINVOICE_NOT_SET_UP`. New error codes:
  `EINVOICE_NOT_SET_UP`, `EINVOICE_REFUSED` and `EINVOICE_NOT_CANCELLABLE`.

- **SMS (F7).** The firm's own Netgsm account is set up under
  `/messaging/settings/`. Each event (visit done, fault received, assigned and
  resolved) is off until the firm turns it on, and its wording can be changed.
  `/messaging/balance/`, `/messaging/test/`, `/messaging/bulk/` (service or
  commercial, the latter by consent and with the firm's opt-out line) and the
  `/messaging/messages/` log are added. Contacts gain `commercial_sms_consent`.
  New error codes: `SMS_NOT_SET_UP` and `SMS_OPT_OUT_MISSING`.
- **Cheques and promissory notes (F6).** `/notes/` covers notes received and
  given. Each step posts to the ledger through the system portfolio cash
  accounts (kind `notes`); a bounce or a return reverses the note's postings.
  Moves go through `/notes/{id}/move/`. A `note_due` notification comes 3 days
  before the due date. New: movement source `note`, cash account kind `notes`,
  and error code `NOTE_MOVE_NOT_ALLOWED`.

- **Spreadsheet import (F13).** `GET /imports/template/?kind=` returns an Excel
  template for customers, contacts, buildings, elevators, contracts or
  openings. `POST /imports/` (multipart `kind`, `file`, `commit`) checks every
  row and, with `commit`, writes them all or none. The answer lists each row's
  values and errors by column; `problem` says why a file could not be read.
- **Bulk lift add (F13).** `POST /elevators/bulk/` adds 1–50 lifts to a
  building with a `{n}` name pattern and shared fields.
- **Support channel (F13).** `Company.support_channel_url`, read-only.

- **F8: finance reports** (#148): `GET /finance/day-end/`, `/finance/aging/`,
  `/finance/staff-collections/` and `/finance/maintenance-matrix/`. Each
  answers JSON, or a CSV file with `export=csv`.

- **F4: stock and parts** (#144).
  - New `/stock/` endpoints: the part catalogue, the main store and one van
    per technician, levels, movements, transfers, adjustments, counts,
    purchases (with cancel) and a stock report valued at cost.
  - A purchase is owed to the supplier's account (new movement source
    `purchase`).
  - `/stock/part-usages/`: parts used on a fault or visit, out of the user's
    van else the main store; on an open fault they set its `parts_amount`.
    `409 PART_USE_CLOSED` once the fault is closed or cancelled.
  - `409 STOCK_INSUFFICIENT` for a transfer or adjustment the store cannot
    cover.
  - New notification `stock_critical` (resource `notify_stock`); new
    permission resources `stock` and `part_usage`.

- **F5: configurable checklists** (#145).
  - Template items gain `category`, `requires_note` and `drive_types` (empty
    for every lift), returned by the template and editable through the item
    create and PATCH endpoints (PATCH no longer requires `label`).
  - A completed visit answers only the items for its drive type; an
    "attention needed" answer on a `requires_note` item needs a note
    (`400 CHECKLIST_NOTE_REQUIRED`).
  - A visit answer's `section` is the item's category where it has one.
  - The default form's items carry areas and rules; existing firms' default
    items get them once (migration 0011).
- **F2: thermal printing** (#142).
  - `POST /print/qr/ {text}` returns `{svg}`: a QR code for the printable slip
    on phones without Web Bluetooth. Signed-in users only.
  - `GET /ledger/field-collections/` filters by `visit` and `fault`.

- **F3: signed documents and public links** (#143).
  - `GET /faults/{id}/report.pdf`: the fault's A4 service report (no prices).
  - `document-links`: `POST` (`visit` or `fault`, returns the live link or
    makes one), `GET` list filtered by `visit`/`fault`, `POST {id}/revoke/`
    (`409 LINK_ALREADY_REVOKED`). Permission resource `document_link`.
  - Public, unauthenticated: `GET /public/documents/{token}/` and
    `.../document.pdf`; 404 for unknown, revoked or expired links.
    Throttle scope `public_document`.
  - Visits gain `rating` (1-5) and `rating_comment`.

- **Collecting in the field (F1)** (GH-141).
  - `POST /ledger/field-collections/` (Idempotency-Key): `customer`, `amount`,
    `method`, `note`, optional `visit` and `fault` (the customer's own). Cash
    goes to the collector's pocket, transfer and card to the default till; it
    pays the oldest open invoices first. A technician collects from assigned
    customers only, up to the firm's `field_collection_limit`.
  - `GET /ledger/field-collections/` (own, or all for ledger readers; filters
    `date_after`, `date_before`, `collected_by`), `GET .../pocket/` (balance,
    `today_total`, `today_count`), `GET .../{id}/receipt/` (PDF makbuz).
  - `POST /ledger/handovers/` (Idempotency-Key): `pocket`, optional `amount`
    (whole pocket by default) and `to_cash` (default till), `note`; a cash
    transfer, `201` with the transfer.
  - Cash accounts: `role` may be `pocket`; new `holder`, `holder_name`.
    Collections: new `visit`, `fault`. Ledger settings: new
    `field_collection_limit`; `PATCH` changes only the fields sent.
  - Customers' `accounts` balances are shown to technicians too.
  - New permission resources `field_collection` and `ledger_handover`, granted
    to the seeded roles of firms that existed before (migration 0010).

- **The firm's maintenance form and every answer by its label** (GH-169).
  - `GET /maintenance/checklist-template/` returns the firm's template (`id`,
    `name`, `loaded_at`, `periods[]` with `id`, `name`, `months`, `items[]` with
    `id`, `label`, `order`): live periods and items only, in form order. A firm
    without one is given the default form rather than a 404. With
    `?elevator=<id>` it also carries `suggested_period` (a period id) and
    `periodic_history` (false when the lift has no completed periodic visit,
    so the suggestion is only the shortest period). Owner, admin, operations
    and technician read it; accounting gets 403.
  - A visit read item is now `{id, template_item, label, section, order, item,
    result, note}`; the portal's is `{label, section, order, item, result}`.
    **`item` is deprecated and nullable**: it is `null` for answers to the
    firm's own form. Read `label`. It is removed after one release.
  - A visit read gains `checklist_period`, `period_name`, `started_at`,
    `finished_at`, `risk_notes`, `drive_type`, `serial_number`,
    `technician_signature_status` and `technician_signature_state`
    (`signed`, `pending` or `none`).
  - The monthly report's attention lines print the question's label followed by
    `: Hayır`.
- `AttachmentCategory` grew `technician_signature`: one PNG up to 200 KB per
  visit, accepted only when the visit's `technician_signature_status` is
  `signed` (`409 SIGNATURE_NOT_EXPECTED` otherwise, `409 SIGNATURE_EXISTS` for a
  second) and never deleted (`409 SIGNATURE_CANNOT_BE_DELETED`). It lives beside
  the building's signature, not instead of it.
- The portal's visit read gains `technician_signature` (a file, or null), and
  the portal may download it.
- **`GET /maintenance-visits/{id}/form.pdf` and `GET /portal/visits/{id}/form.pdf`**
  — the visit's A4 form as `application/pdf` (`Content-Disposition: inline;
  filename="bakim-foyu-<registration number or id>-<date>.pdf"`), laid out like
  the paper form: the firm's header from the company record, date, times, drive
  type and serial number, every answer with its Evet / Hayır / İlg. yok mark,
  risk notes, parts, notes and both signatures. Rendered on request from what
  the visit recorded, so editing the firm's template never changes a past form.
  The office route follows the visit read (a technician only gets visits they
  can already see); the portal route is scoped to the contact's customer. Both
  answer `404` for a visit outside that scope and `503 SERVICE_UNAVAILABLE`
  where the renderer is not installed. The form carries the visit's notes, so
  the portal reads them there although its JSON read leaves them out.
- **Editing the firm's maintenance form** — owner and admin only (`403` for
  anyone else; everybody who fills a visit still reads it). All under
  `/maintenance/checklist-template/`:
  `POST periods/` `{name, months}` (`201`; `400 CHECKLIST_PERIOD_MONTHS_TAKEN`
  when a live period already has those months);
  `PATCH periods/{id}/` `{name?, months?}` (a rename always works; changing
  `months` is `409 RECORD_IN_USE` once any visit used the period);
  `POST periods/{id}/archive/` (`409 RECORD_IN_USE` while it has live items;
  `400 CHECKLIST_LAST_PERIOD` for the form's last live period;
  archiving an archived period answers `200` again);
  `POST periods/{id}/reorder/` `{item_ids}` (exactly the period's live items,
  each once, else `400 CHECKLIST_REORDER_MISMATCH`; rewrites their order 1..n);
  `POST items/` `{period, label}` (`201`, appended after every item the period
  ever had);
  `PATCH items/{id}/` `{label}`; `POST items/{id}/archive/` (idempotent).
  Another firm's period or item is `404`. Archiving only takes an item off the
  template read and off new forms: a recorded visit keeps its copied labels and
  period name, so no edit rewrites a past visit.
- **Maintenance visit writes, tightened** — a visit whose `finished_at` is
  before its `started_at` is `400 FINISHED_BEFORE_STARTED` on `finished_at`
  (it was `409 CONSTRAINT_VIOLATION`; a visit crossing midnight is not
  supported). A `checklist_period` the office archived after `template_loaded_at`
  is accepted on create; one archived at or before it is `400 does_not_exist`.
  `PATCH` turning a visit recorded without a period into `completed` is
  `400 required` on `checklist_period`, and `technician_signature_status` is
  `400 read_only` on `PATCH`, like the building's signature fields.

- **`district_id` and `province_id` on every named address read** (`BuildingRead`,
  `ComplexRead`), so a client can fill a province and district picker from a
  record. Both are null when the record has no neighbourhood.
- **`neighborhood_name`, `district_name` and `province_name` on `CustomerRead`.**
  The billing address (§5.6) could be written and not read: the response carried
  an id, which no screen can display and no edit form can open a picker on.
  Buildings and complexes already returned all three.
- **`GET, POST /customers/{id}/contacts`** — specification §8.6, previously
  routed only as the flat `/customer-contacts`. The customer comes from the
  path; naming it in the body is a 400. `Idempotency-Key` is honoured.
- **`GET, POST /customers/{id}/addresses` and the flat `/customer-addresses`**
  — a customer's saved addresses, with one optional billing address
  (`is_billing`). Marking another address billing moves the flag rather than
  failing. The customer comes from the path on the nested route; naming it in
  the body is a 400. `Idempotency-Key` is honoured. New error code
  **`ADDRESS_EMPTY`** (400, on `label`): an address needs a neighbourhood, a
  street, a number or a note.
- **`CONSTRAINT_VIOLATION`**, 409. A last resort for a database constraint that
  reaches the client without a rule of its own having caught it first. It
  replaces the `INTERNAL_ERROR` such a case used to produce, which told clients
  to retry something that could never succeed.
- **`POST /auth/password`** — change a password from inside a live session. Takes
  `current_password` and `new_password`, and answers with the same
  `TokenResponse` sign-in does. Backwards compatible: a new endpoint, no existing
  one changes. No new error code — a wrong current password is `422
  INVALID_CREDENTIALS`, deliberately distinct from the `400 VALIDATION_ERROR`
  that a password failing the policy gives, because the screen puts those two
  messages under different fields.

  Until now the only route to a new password was the reset link, which is the
  flow for somebody locked out and which ends every session — including the one
  the person was using. The settings screen had to ship a reset-link button
  behind a confirmation naming that consequence; it can stop.

  **Sessions on a voluntary change: every other session ends, the caller's does
  not.** §7.3 ends all sessions on a *reset*, and that is right there — a reset
  is completed by whoever holds the mailbox, and nothing in it proves the person
  at the keyboard is the one already signed in. A voluntary change is the
  opposite on both counts: possession of the current password was just proved, so
  the caller's session is the one known not to be the problem, and it is the
  session in their hand. Every other session is exactly what somebody changing
  their password wants gone.

  A client should treat the response the way it treats a sign-in: replace the
  access token it holds in memory. The refresh cookie is replaced too — the
  caller's old refresh token is revoked with all the others, so a change also
  retires it if it had leaked. The access token already issued stays valid until
  it expires, at most fifteen minutes, which is inherent to a stateless JWT.

  Rate limited per user, `429 THROTTLED` on exhaustion. Unthrottled the endpoint
  answers guesses about a secret.

- **`GET /auth/sessions`, `DELETE /auth/sessions/{id}`, `POST
  /auth/sessions/revoke-others`** — see and end the sessions on your own account.
  Somebody who signed in on a phone they no longer have had no way to end that
  session, or to know it existed.

  **One entry per device, not per refresh token.** Refresh rotation writes a new
  row every fifteen minutes, so a listing built on rows would show one browser as
  three thousand devices in a month. `id` names the session, is stable for its
  whole life, and is what `DELETE` takes — a row id would often have rotated away
  between the client rendering the list and the user clicking. Each entry carries
  `signed_in_at` (when the sign-in happened, not the last rotation),
  `last_used_at`, `expires_at`, `user_agent`, `ip_address` and `is_current`.

  `is_current` is answered from the refresh cookie, which is why these live under
  `/auth`: the cookie is path-scoped there, and the access token says who is
  calling but never from which device. Exactly one entry is current, unless the
  request carried no usable refresh cookie — then none is, and
  `revoke-others` ends everything including the caller's own session, because
  "all but this one" has no meaning when this one cannot be named.

  **Scoped to the caller and to nobody else.** There is no parameter that widens
  it and no role that does either: an owner administering the firm can deactivate
  a leaver, which ends that person's sessions, but cannot read which devices a
  colleague carries or pick one off. Another user's session id answers `404`, the
  same as an id that never existed — a `403` would confirm the id names a real
  session.

  The list is a plain array, the one list endpoint in this API without the
  pagination envelope. The collection is bounded by the number of devices one
  person is signed in on.

- **Contract lifecycle** (GH-172).
  - `POST /contracts/{id}/renew/` takes `activate` (default `false`). With
    `true` the successor is activated in the same request, under the checks of
    `/activate`; if it cannot be, the whole renewal is refused and nothing
    changes. This is how a renewal leaves no day on which a lift refuses a visit.
  - Renewing an **expired** contract carries the lifts it let go at expiry
    (unless `carry_elevators` is `false`), except a lift another contract has
    taken since or one that was taken off before the contract ended.
  - `PATCH /contracts/{id}/elevators/{elevator_id}/` with `{unit_price}` changes
    the price of an open line; a draft invoice already made keeps the old one.
  - `GET /contracts/` filters `end_date_after` and `end_date_before`
    (inclusive), for "ending in the next N days".
  - New error codes, all `422`: `CONTRACT_HAS_NO_ELEVATORS`,
    `CONTRACT_VAT_MISSING`, `CONTRACT_ALREADY_ENDED` (activation and renewal
    with `activate`), `CONTRACT_NOT_RENEWABLE`, `CONTRACT_CLOSED` (adding,
    removing or repricing a line on a contract that is not draft or active),
    `ELEVATOR_OF_ANOTHER_CUSTOMER`.

- **The customer on each visit, and an attention filter** (GH-174).
  - Every visit read carries `customer` (id) and `customer_name`, from the
    lift's building.
  - `GET /maintenance-visits/?attention=true` lists visits with at least one
    `attention_needed` answer; `false` lists the rest.

- **The office hears about attention answers, and a fault opens from a visit**
  (GH-176).
  - New notification kind `visit_attention`, raised once when a visit is
    recorded with at least one `attention_needed` answer, to the people who
    hear about faults, minus whoever recorded it. Subject `maintenance_visit`;
    data `elevator_name`, `building_name`, `visit_date`, `technician_name`,
    `count`, `items` (the first five labels). E-mail off by default.
  - `POST /faults/` accepts `source_visit`, a visit of the same lift
    (`FAULT_VISIT_OTHER_ELEVATOR` otherwise). Every fault read carries
    `source_visit` (null when none).
  - Every visit read carries `opened_faults`: `[{id, reference, status}]`.

- **The office's home** (GH-178).
  - `GET /attention/`: what needs the office today, as counts — `plan`
    (`overdue`, `unassigned` this month), `faults` (`active`, `emergency`,
    `unassigned`), `visits` (`attention_without_fault` since `since`, 30 days
    back), `contracts` (`ending` within 30 days, `drafts`), `inspections`
    (`due` within 30 days, `overdue`), `billing` (`drafts`, `needs_price`).
    Each count is the matching list's total for the same filters. A section
    the role may not read is `null`; a technician is refused (403).
  - `GET /maintenance-visits/?has_fault=true|false`: whether a fault was
    opened from the visit.

- **Raising prices on renewal** (GH-180).
  - `POST /contracts/{id}/renew/` takes `price_increase_percent` (0–1000):
    the copied `monthly_fee` and every carried line's `unit_price` rise by it,
    each rounded to kuruş, half up. With `copy_terms=false` it is refused
    (`PRICE_INCREASE_WITHOUT_TERMS`).
  - Contracts carry `renewal_increase_percent` (nullable): the rise an
    automatic renewal applies. It is copied to the successor, so each
    year's renewal rises again. Null keeps the prices, as before.

- **Invoice drafts say when maintenance was not done** (GH-182). Every invoice
  read carries `maintenance_pending`: the lifts on the draft's contract in
  the period whose planned visit due in the period is still `planned`.

- **Closing a fault with what the repair is billed at** (GH-184).
  `POST /faults/{id}/close/` takes `labour_amount` and `parts_amount` (net
  of VAT, ≥ 0, both optional); fault reads carry them. A fault with either
  amount reaches its invoice draft priced at labour + parts, with
  `needs_price=false`.

- **Escalating an unassigned emergency** (GH-186). A new notification kind,
  `fault_escalated` (data: `reference`, `elevator_name`, `building_name`,
  `priority`, `minutes`), goes to the office once per fault when an
  emergency is still `open` 15 minutes after it was reported. Always
  e-mailed: it is listed as `locked` in the preferences, like
  `fault_emergency`. Fault reads are unchanged.

- **Repair quotes** (GH-188). `/repair-quotes/` (resource `repair_quote`:
  admin and operations write, accountant reads): a quote for one lift,
  usually from an inspection's nonconformity (`nonconformity`, whose
  description it copies when none is given) or for the lift alone
  (`elevator`), with `labour_amount`, `parts_amount`, `vat_rate`,
  `valid_until` and `notes`. Numbered `T<year>-0001`. Drafts are edited and
  sent (`POST .../send/`, `QUOTE_EMPTY` without an amount); a sent quote is
  approved or rejected (`POST .../approve/`, `.../reject/` with
  `decided_by_name`, and `reason` for a rejection) or cancelled. Approval
  opens a billable fault priced at the quote and links it to the
  nonconformity; `QUOTE_EXPIRED` after `valid_until`,
  `QUOTE_TRANSITION_NOT_ALLOWED` from the wrong state. `GET .../pdf/` is the
  quote as A4. The portal reads its own sent and decided quotes at
  `/portal/repair-quotes/` and answers them there.

### Changed since the first draft

- **Breaking: a visit is created on the firm's form; `item` is refused on
  create** (GH-169).
  - `POST /maintenance-visits/` takes `checklist_period` (one of the firm's
    live periods; another firm's or an archived one is `does_not_exist`),
    `template_loaded_at` (required with a period: echo the template's
    `loaded_at`; a time ahead of the server's counts as now), `started_at`,
    `finished_at`, `risk_notes`, `drive_type`, `serial_number` and
    `technician_signature_status`.
  - `items` on create are `{template_item, result, note}`. An answer with the
    legacy `item` key is `400` with code `legacy_item` on `items`; answers sent
    without `checklist_period` are `400 required` on `checklist_period`.
  - A `completed` visit must carry `checklist_period` (`400 required`
    otherwise); `incomplete` and `access_denied` may leave it out (decision 7).
    An unknown or another firm's `template_item` is `400 does_not_exist` on
    `items.template_item`.
  - An answer to an item that was not on the period's form when it was loaded
    (another period's, or archived before `template_loaded_at`) is
    `400 CHECKLIST_ITEM_NOT_IN_PERIOD`. A `completed` visit that leaves out an
    item that was live at `template_loaded_at` is `400 CHECKLIST_INCOMPLETE`;
    items added since are not required, and answers to items archived since
    are accepted. `incomplete` and `access_denied` visits may answer part of
    the form, or send no period at all.
  - The server copies each answer's label, section (the period's name) and
    order onto the visit, and sets `period_name`.
  - A `completed` visit with a period recorded by the technician named on it
    needs `technician_signature_status: "signed"` (`400 required`). A visit the
    office records for a technician does not.
  - The lift's `drive_type` and `serial_number` are filled from the visit when
    the lift has none; a value the lift already has is never overwritten.
  - Correcting a recorded visit (`PATCH` or `POST .../set-checklist/`): a
    visit with a period takes `{template_item, result, note}` answers and
    updates those rows in place; the copied label, section and order never
    change, and answers to items archived since can still be corrected. An
    item the visit has no answer for is `400 CHECKLIST_ITEM_NOT_IN_PERIOD`.
    `item` is refused on a visit with a period (`400 legacy_item`) and
    `template_item` on a legacy visit; legacy visits are still corrected with
    `item` and replaced as a set. `checklist_period` and `template_loaded_at`
    in a `PATCH` are `400 read_only`; a wrong period is fixed by deleting the
    visit and recording it again. `set-checklist` now takes the same answers
    as the visit (`template_item` or `item`).
  - Made in place because v1 is not frozen; the web form moves to the
    template in the same release.

- **A draft contract can be activated.** `POST /contracts/{id}/activate/`
  (owner, admin, operations) moves a `draft` contract to `active` and returns
  the contract; any other status is a 422 `CONTRACT_NOT_DRAFT`. Until now
  nothing could make a contract active, so a visit could not be recorded
  against it. `current_contract.status` is new on the elevator read.
- **Breaking: the customer no longer carries an address of its own.**
  `CustomerWrite` no longer accepts `neighborhood`, `street`, `building_number`
  or `unit_number` (sending one is a 400, like any undeclared field), and
  `CustomerRead` no longer returns `neighborhood_id`, `neighborhood_name`,
  `district_name`, `province_name`, `street`, `building_number` or
  `unit_number`. Read the customer's `addresses` (`CustomerAddressRead[]`, the
  billing address first) and write them through `/customers/{id}/addresses`.
  Every existing customer address was migrated into the address book as the
  billing address, labelled "Fatura adresi"; a customer that had none has an
  empty list. Made in place because v1 is not frozen.
- **Roles are per company and stored as data.** What a user may do is now read
  from their company's role (a row of grants per resource) rather than from a
  fixed enum. Nothing changes for existing users: every company is seeded with
  the five roles it always had (`owner`, `admin`, `operations`, `technician`,
  `accountant`) holding exactly today's access, each user is moved onto their
  company's copy, and the `role` field on users and invitations still reads
  and writes those same five keys. The owner role is the one flagged
  `is_owner`: it holds every action, and the "last active owner" and "only an
  owner gives the owner role" rules follow that flag.
  Recipient lookups for notifications now skip soft-deleted users; the old
  queries used the unfiltered manager, so a soft-deleted but still active user
  used to be notified.
- **Delete is its own permission, and voiding counts as delete.** Removing a record, and
  any action that voids or reverses one, now needs the resource's delete action
  rather than write. With the seeded roles the people who may do it are the same as before.
- **The access token no longer carries a `role` claim.** Nothing read it; the
  role is looked up on the user for every request. A token issued before this
  change, still carrying `role`, is accepted and the claim is ignored, so
  nobody is signed out. A client that decoded the claim should read the role
  from `GET /auth/me` instead.
- **Customer assignments follow the role's `field_staff` flag, not the
  technician role.** `PUT /users/{id}/customers/` on a user whose role is not
  field staff is now `422 ONLY_FIELD_STAFF_ARE_ASSIGNED`.
  `ONLY_TECHNICIANS_ARE_ASSIGNED` is **deprecated**: it stays in the
  `ErrorCode` enum for one release so a client switching on it still compiles,
  but it is no longer returned — map `ONLY_FIELD_STAFF_ARE_ASSIGNED` to the same
  message. With the seeded roles nothing else moves: the technician is the one
  role that is field staff and scoped (`assigned_only`). Who is listed by
  `GET /maintenance-visits/technicians/`, who is told about a customer's faults,
  inspections and overdue lifts, and who may photograph their own visit or
  fault without `attachment` write follow `field_staff`; narrowing to assigned
  customers and acting on one's own visits and faults only follow
  `assigned_only`.
- **A public fault report needs a phone number.** `POST
  /public/elevators/{qr_token}/faults/` now refuses a missing or blank
  `reporter_phone` (`required`) and one that is not a Turkish number
  (`INVALID_PHONE`); the number is stored normalised to E.164, like every other
  phone in the system. The office has to be able to call the resident back to
  confirm a report. A trapped passenger still needs no description, and the
  name stays optional. This tightens a request, so a client that sent no phone
  must now ask for one; the only such client is the web's QR page, changed in
  the same release.
- **An organisation's tax number and a building's address note are optional.**
  A customer of any organisation type can be created or saved without
  `tax_number` (`FIELD_REQUIRED_FOR_CUSTOMER_TYPE` is no longer returned for it),
  and `address_note` may be omitted or empty on a building. A tax number that is
  given is still validated and still unique within the company; an individual
  still needs a national ID. Relaxing a requirement is backwards compatible.
- **A revoked refresh token no longer always revokes every session.** Replaying a
  token that rotation superseded still does, unchanged: that chain has a live
  successor, two parties hold tokens for one live session, and there is no way to
  tell which is which. A token from a session somebody deliberately *ended* is
  now simply refused with `422 TOKEN_INVALID`.

  Without the distinction the sessions endpoints could not work: the evicted
  phone refreshes fifteen minutes later, that read as a replay, and ending the
  old device signed the user out of the laptop in their hand. Nothing is
  weakened — a token from an ended session cannot be exchanged for anything, so
  the blanket revocation it used to trigger was taking out sessions the replay
  had never reached.

- **Contract rules a client could rely on being absent** (GH-172).
  - `status` is no longer accepted on `POST`/`PATCH /contracts/`; it is `400`
    as an unknown field. Status changes only through `/activate`, `/renew`,
    `/terminate` and the expiry job.
  - Renewing a `draft` contract is now `422 CONTRACT_NOT_RENEWABLE`; renewing a
    terminated or renewed one returns that code instead of `VALIDATION_ERROR`.
  - Activation refuses a contract with no open line, no VAT rate, or an end
    date in the past.
  - A lift whose contract ends (termination, expiry, renewal without carrying)
    or that is taken off becomes `uncontracted` only if it was `active`. A
    sealed, suspended or out-of-service lift keeps its status.

- **A visit cannot be dated after today** (GH-174). `visit_date` later than
  the firm's local today is `400` with `VISIT_DATE_IN_FUTURE` on `visit_date`,
  on create and on update. Earlier days are still accepted.

### Corrected

- **Address names behind a nullable key were declared as always present.**
  `customer`, `building` and `complex` may each be entered before anyone knows
  where they are, and `neighborhood_name`, `district_name` and `province_name`
  are `null` on those rows. The contract said `string`, so a generated client
  read them as always there and the screen printed an empty line without
  anything having failed.

  Not a behaviour change: no response changes shape. Breaking against the
  document only, the same class of thing as the pagination envelope below.
  Regenerate the client; the three fields become nullable and TypeScript will
  point at the places that assumed otherwise.

- **Pagination envelope.** The contract declared DRF's default
  `{count, next, previous, results}` on every list endpoint. The server has
  always sent `{results, pagination: {page, page_size, total, total_pages}}` —
  `StandardPagination` overrode `get_paginated_response` but not
  `get_paginated_response_schema`, and the generator reads the second.

  Not a behaviour change: no server response changes shape, and no client can
  have depended on the documented fields because they were never sent. It is
  breaking against the *document*, which is why it is recorded here rather than
  in the added list. A client generated from the old contract read `count` as
  undefined and rendered a row count of zero — the types compiled and the build
  passed, which is why it survived this long.

  Regenerate the client. There is now a test that compares a real list response
  against the schema, so this class of drift fails the build rather than
  reaching a screen.

### Notes for clients

- Every response body is the resource itself. There is no success envelope: the
  HTTP status carries that, so no client has to parse a body to find out whether
  a call worked.
- Errors are always `{"error": {"code", "request_id", "details?"}}`. There is no
  `message` field — the words belong to the client's translation file.
- Money crosses the wire as a string. JavaScript's float arithmetic never
  touches a contract value.
- Timestamps are UTC, always. Localisation to Europe/Istanbul happens in the
  browser.
- Ids are UUIDv7 and are the only way to address a record. Nothing sequential is
  ever exposed, so nobody can infer how many customers a competitor has.
- Every response carries `RateLimit-Limit`, `RateLimit-Remaining` and
  `RateLimit-Reset`; a 429 carries `Retry-After` as well. `Reset` and
  `Retry-After` are both seconds, and both mean "when one more request is
  allowed" — at zero remaining they are the same number. All four are listed in
  `Access-Control-Expose-Headers`, so a browser client can actually read them.
- `409 IDEMPOTENCY_KEY_IN_FLIGHT` means "your earlier request with this key is
  still running", not "this failed". Retry later with the **same** key and the
  same body: you then get the stored answer, or the request runs if the first
  attempt failed. A few seconds of backoff is enough for every endpoint today.
  Never retry it with a new key, which is how the same thing gets done twice.
