# Maintenance Form Templates (Web) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Activate draft contracts from the web, and replace the 16-row visit checklist with the firm's own form (period, cumulative sections, Evet/Hayır/İlgili yok, times, lift details, risk notes, two signatures), with a template editor in Settings and the A4 PDF linked from the visit.

**Architecture:** Part A (shiftlush-web#138, branch `GH-138`) is one screen action and one guard. Part B (shiftlush-web#139, branch `GH-139`) moves the checklist from the `MaintenanceChecklistItem` enum to template items keyed by id: `lib/visit.ts` holds the pure rules (cumulative list, missing answers, "Tümü Evet", request body), `ChecklistField` renders sections, the outbox body carries `template_loaded_at`, and a new `ChecklistTemplateSettings` screen edits the template.

**Tech Stack:** React, TypeScript, TanStack Router and Query, react-i18next, Vitest. API types from `src/api/generated.ts` (synced from the API's `openapi/v1.yaml`).

**Spec:** `shiftlush-api/docs/superpowers/specs/2026-12-03-maintenance-form-templates-design.md`
**API plan:** `shiftlush-api/docs/superpowers/plans/2026-12-03-maintenance-form-templates-api.md`

## Global Constraints

- Part A starts after shiftlush-api#168 is merged; Part B after shiftlush-api#169. Each begins by pulling the published contract (`npm run sync-spec` or the project's equivalent) so `lint:contract` passes.
- Branches `GH-138` / `GH-139`, worktrees `~/projects/shiftlush-web-GH-138` / `-GH-139`; commits `GH-138-<type>: …` / `GH-139-<type>: …`; no AI attribution; PR bodies `Closes #138` / `Closes #139`.
- User-facing text only in `messages/tr.json` (`lint:tr`, `lint:i18n`). Answer labels become: `ok` → "Evet", `attention_needed` → "Hayır", `not_applicable` → "İlgili yok" (the "Dikkat" wording disappears everywhere).
- New error codes (`CONTRACT_NOT_DRAFT`, `CHECKLIST_INCOMPLETE`, `CHECKLIST_ITEM_NOT_IN_PERIOD`) get Turkish messages (`lint:errors`).
- No native `<select>` (`lint:selects`); every button does something (`lint:buttons`).
- Before every commit: `npm run typecheck && npm run lint && npm test` plus the `lint:*` scripts CI runs.

## Review Focus

1. **A form opened, the phone offline for an hour, the office adds an item.** The queued visit still sends (the body carries the template's `loaded_at`). Test in Task 3.
2. **"Tümü Evet" after the technician already marked two rows Hayır.** Those two stay Hayır. Test in Task 3.
3. **Switching the period from 12 Aylık to Aylık after answering.** Answers to rows no longer listed are not sent. Test in Task 3.
4. **A legacy visit (16 enum rows) on the detail screen and in the portal.** It reads by label under "Bakım". Test in Task 5.
5. **The template editor reorder with an archived item in the period.** Only live ids are sent. Test in Task 6.

---

## Part A — #138

### Task 1: Activate a draft contract; a lift on a draft says so

**Files:**
- Modify: `src/api/queries.ts` (add `activateContract(id: string): Promise<ContractRecord>` next to `terminateContract`)
- Modify: `src/screens/ContractDetailScreen.tsx` (an "Aktifleştir" button beside the terminate/renew actions, shown when `contract.status === "draft"` and the role may write contracts; uses `useSubmit` like `terminate` at line ~282; invalidates the contract and elevator queries)
- Modify: `src/lib/contract.ts` (`canActivate(status, role): boolean`)
- Modify: `src/components/visits/ElevatorVisits.tsx:50-63` and `src/screens/VisitFormScreen.tsx:166-180` (a draft contract → notice `visit.contractDraft` with a link to `/contracts/$id`, no form)
- Modify: `messages/tr.json` (`contractDetail.activate`, `contractDetail.activated`, `visit.contractDraft`, error `CONTRACT_NOT_DRAFT`)
- Test: `tests/contract.test.ts` (or the existing contract test file), `tests/visit.test.ts`

- [ ] **Step 1: Failing tests:** `canActivate("draft", "owner") === true`; `canActivate("active", "owner") === false`; `canActivate("draft", "technician") === false`; `visitBlocker({ current_contract: { status: "draft" } }) === "draft"` and `null` for active (extract the guard as `visitBlocker(elevator): "none" | "draft" | null` in `lib/visit.ts`).
- [ ] **Step 2–4:** run `npx vitest run tests/visit.test.ts` → FAIL; implement; → PASS.
- [ ] **Step 5:** run the app (`run` skill) against a local API with a draft contract: activate it, open its lift, see the button return. Commit `GH-138-feat: activate a draft contract, and a lift on a draft one says so`; PR; CI; merge per the user's go-ahead.

---

## Part B — #139

### Task 2: Template types and queries

**Files:**
- Modify: `src/api/queries.ts` (`checklistTemplateQuery(elevatorId?: string)` → `GET /maintenance/checklist-template/?elevator=`; types `ChecklistTemplate`, `ChecklistPeriod`, `ChecklistTemplateItem` aliased from `generated.ts`)
- Modify: `src/api/enums.ts` (drop `MaintenanceChecklistItem` uses outside legacy reading)

**Interfaces:**
- Produces: `checklistTemplateQuery(elevatorId?: string)` returning `{ id, name, loaded_at, periods: { id, name, months, items: { id, label, order }[] }[], suggested_period?: string, periodic_history?: boolean }`.

- [ ] Typecheck passes after `sync-spec`; commit with Task 3.

### Task 3: The form rules in `lib/visit.ts`

**Files:**
- Modify: `src/lib/visit.ts`
- Test: `tests/visit.test.ts`

**Interfaces (replace the enum-keyed versions):**
- `type Checklist = Record<string /* template item id */, ChecklistAnswer>`
- `formSections(template, periodId): { periodId: string; name: string; items: { id: string; label: string }[] }[]` — cumulative: live periods with `months ≤` the chosen one, ascending.
- `answeredCount(sections, checklist)`, `firstUnanswered(sections, checklist): string | null`, `submitBlocker(status, sections, checklist): { missing: number } | null`.
- `markSectionOk(section, checklist): Checklist` — sets `ok` on unanswered rows only.
- `buildVisitBody(input): MaintenanceVisitWrite` — sends `checklist_period`, `template_loaded_at` (the template's `loaded_at`), `items: { template_item, result, note }[]` **only for rows in the current sections**, note only under `attention_needed`; plus `started_at`, `finished_at` (`HH:MM`), `risk_notes`, `drive_type`, `serial_number`, `technician_signature_status`.

- [ ] **Step 1: Failing tests:** cumulative sections for 1/6/12 with and without a 3-month period; `markSectionOk` keeps an existing Hayır (Review Focus 2); `buildVisitBody` drops answers of rows no longer listed after switching to Aylık (Review Focus 3); the body carries `template_loaded_at` equal to the template's `loaded_at`, not the device clock (Review Focus 1); `submitBlocker` counts only listed rows.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5: Commit** `GH-139-feat: the visit form's rules work on the firm's template`.

### Task 4: The visit form screen

**Files:**
- Modify: `src/screens/VisitFormScreen.tsx`, `src/components/visits/ChecklistField.tsx` (sections with a header, count and "Tümü Evet"; rows keyed by template item id; row ids `visit-check-<itemId>`)
- Create: `src/components/visits/PeriodPicker.tsx` (segmented control of periods; preselects `suggested_period`; shows `visit.noPeriodicHistory` when `periodic_history === false`)
- Modify: `src/components/visits/SignatureStep.tsx` (a second pad: "Bakım yapan yetkili", required for a completed visit when the user is the technician; its image queued as category `technician_signature`)
- Modify: `src/lib/outbox.ts:46` (`category?: "photo" | "signature" | "technician_signature"`), `src/lib/visit-outbox.ts:108` (treat `technician_signature` like `signature` for "already there")
- Modify: `messages/tr.json` (period picker, section counts, "Tümü Evet", "Başlama", "Bitiş", "Elektrikli/Hidrolik", "Seri no", "Risk analizi / ek bilgi", "Değişen parçalar", "Düşünce ve notlar", "Bakım yapan yetkili", "Tesis sahibi/yetkili", `visit.noPeriodicHistory` = "Bu asansör için kayıtlı 6/12 aylık bakım yok", result labels Evet/Hayır/İlgili yok, error messages)
- Test: `tests/visit.test.ts`, `tests/signature.test.ts`, `tests/upload.test.ts` (outbox category)

- [ ] **Step 1: Failing tests:** outbox sends `technician_signature` after the visit and treats `SIGNATURE_EXISTS` on it as done; the technician pad is required only when `role === "technician"` and status completed.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** run the app on a phone-sized window: record a 6 Aylık visit (52 rows) with "Tümü Evet", one Hayır with a note, both signatures; go offline in devtools, submit, come back online, see it sent. Commit `GH-139-feat: record a visit on the firm's form`.

### Task 5: Reading a visit

**Files:**
- Modify: `src/screens/VisitDetailScreen.tsx` (rows grouped by `section`, ordered by `order`; header with period, times, drive type, serial; risk notes; both signatures via `VisitSignature`; a "Föyü indir (PDF)" link to `/maintenance-visits/{id}/form.pdf` opened the way report downloads are, see `SL-182`)
- Modify: `src/screens/portal/PortalElevatorScreen.tsx` (labels and PDF link for the portal endpoint)
- Modify: `src/lib/visit.ts` (`attentionCount(items)` reads `result` only, unchanged signature), `src/components/ui/status-chip.tsx` (result labels)
- Test: `tests/visit.test.ts`, `tests/portal.test.ts`

- [ ] **Step 1: Failing tests:** `groupAnswers(items)` groups a legacy visit under "Bakım" in enum order and a form visit by section in `order` (Review Focus 4).
- [ ] **Step 2–5:** FAIL → implement → PASS; commit `GH-139-feat: a visit reads as its form, with its PDF`.

### Task 6: Settings → Bakım föyü

**Files:**
- Create: `src/screens/ChecklistTemplateSettingsScreen.tsx`, route `/settings/maintenance-form` in `src/router.tsx` near line 1055, a link from `SettingsScreen.tsx` (owner, admin only)
- Modify: `src/api/queries.ts` (create/rename/archive period and item, reorder)
- Create: `src/lib/checklist-template.ts` (`reorderIds(items, fromIndex, toIndex): string[]` over live items only)
- Test: `tests/checklist-template.test.ts`

- [ ] **Step 1: Failing tests:** `reorderIds` ignores archived items and returns the full live set (Review Focus 5); a role check hides the screen from operations.
- [ ] **Step 2–4:** FAIL → implement (per period: list, add item at the end, rename inline, archive with confirm dialog per `test:dialogs`, move up/down buttons; add period with name + months) → PASS.
- [ ] **Step 5:** run the app: add an item to Aylık, open a new visit form, see it; open an older visit's PDF, unchanged. Commit `GH-139-feat: a firm edits its maintenance form`.
- [ ] **Step 6:** Final: `npm run build` and all CI scripts in a detached worktree at the branch head; PR (Closes #139); CI; report; merge per the user's go-ahead. After Vercel deploys, check the live bundle for the new route as before.
