# F11: Installation and modernisation projects

Issue #NNN. Roadmap: `2026-10-23-competitive-gap-roadmap.md`, F11. Needs F0
(the ledger).

## Why

Many maintenance firms also install lifts. That work lives in spreadsheets:
which stage each job is at, who is on it, what the customer still owes, and
the lift that only appears in ShiftLush once someone types it in.

## Decisions made without asking (per the instruction not to stop for questions)

- **Seven fixed stages, in order:** quote, contract, design and permit,
  manufacture and order, installation, testing and CE, handover. A firm cannot
  add stages in this version. Each stage is a step with a planned date, a done
  date, the person on it and a note. The note serves as the checklist for now.
- **Stages move forward only,** one at a time ("advance"). Going back is a note,
  not a state change.
- **The payment schedule** is a list of instalments (label, due date, amount)
  that must add up to the agreed amount (VAT included).
  - A daily job (`post_project_instalments`, 06:30) posts each instalment to
    the customer's account on the day it falls due. The source is `project`
    and the instalment is the document.
  - Collections are recorded as for any other debt.
- **Cancelling** a project reverses every instalment it posted. Instalments
  not yet due never post.
- **Handover** is allowed only at the handover stage.
  - It creates the elevator in the project's building, with its QR label, CE
    number, dates and next inspection date.
  - For a modernisation it updates the lift named on the project instead.
  - The lift starts uncontracted, which already puts it on the office's
    "no contract" lists: that is how a maintenance contract gets offered.
- **Who:**
  - owner, admin and operations run projects;
  - the accountant reads them, because they carry money;
  - technicians stay out in this version.
- **Material orders through F4 purchases are not linked yet.** Purchases are
  recorded as today. A `project` link on a purchase is the next step.

## Approaches

1. **A project with fixed stages as rows (chosen).** The steps are rows from
   day one, so per-firm stages or checklists can come later without a
   migration of meaning.
2. **Free-form stages per firm.** More flexible, but every report and filter
   would need to know each firm's stages. That is not needed before anyone has
   used the fixed set.
3. **A project as a kind of contract.** Contracts are about monthly
   maintenance fees per lift. A project's money and life are different, and
   mixing them would bend the billing run.

## Design

- **Models:**
  - `Project`: customer, building, kind, title, stage, status, manager,
    currency, amount, planned and actual handover, elevator, notes and cancel
    reason.
  - `ProjectStep`: one per stage.
  - `ProjectInstalment`.
- **Endpoints:**
  - `/projects/`: list, create (with `instalments`, idempotency key required),
    read, and patch (title, manager, planned handover, notes).
  - Actions: `advance`, `step`, `handover` and `cancel`.
- **Errors:** `PROJECT_CLOSED` (a cancelled or handed-over project) and
  `PROJECT_STAGE_NOT_ALLOWED`. A building of another customer answers
  `BUILDING_CUSTOMER_MISMATCH`.
- **Permission:** new resource `projects`, with a grant migration.

## Left to the builder

- Linking supplier purchases (F4) to a project.
- Documents per stage through the attachments app.
- Per-firm stages and checklists.
- Editing the payment schedule after creation.
