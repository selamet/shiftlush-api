# Maintenance Form Templates (API) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a firm record a maintenance visit on its own form (periods, items, Evet/Hayır/İlgili yok, start/end, risk notes, two signatures) and download it as an A4 PDF; and, first, let a draft contract be activated so any visit can be recorded at all.

**Architecture:** Part A (#168, branch `GH-168`) adds `POST /contracts/{id}/activate/` and the contract's status to the elevator payload. Part B (#169, branch `GH-169`) adds three company-owned models in `apps/maintenance` (`ChecklistTemplate` → `ChecklistPeriod` → `ChecklistTemplateItem`), copies a default template into every firm, extends `MaintenanceVisit`/`MaintenanceVisitItem` so a visit stores its period and copies each answered item's label, section and order, adds a technician signature beside the building's, and renders the form with WeasyPrint the way `apps/reports/documents.py` renders the monthly report.

**Tech Stack:** Django, Django REST Framework, drf-spectacular, WeasyPrint, pytest. SQLite locally, PostgreSQL in CI and production.

**Spec:** `docs/superpowers/specs/2026-12-03-maintenance-form-templates-design.md`

**Companion plan:** `docs/superpowers/plans/2026-12-03-maintenance-form-templates-web.md` (each web part starts after its API part is merged).

## Global Constraints

- Part A: branch `GH-168`, worktree `~/projects/shiftlush-api-GH-168`, commits `GH-168-<type>: …`. Part B: branch `GH-169`, worktree `~/projects/shiftlush-api-GH-169`, commits `GH-169-<type>: …`. Part B rebases on `main` after Part A merges. No AI attribution lines in commits or PRs. PR bodies say `Closes #168` / `Closes #169`.
- Code, comments, commits, PR text: English. Turkish appears only in the default template data module, the PDF template, and enum labels that are already Turkish elsewhere.
- Every migration and constraint runs on SQLite and PostgreSQL (`make test` and `make test-pg`).
- `openapi/v1.yaml` is generated with `make spec`, never hand-edited; a contract change commits the regenerated file. A breaking change touches `CHANGELOG-API.md` in the same commit (CI's `oasdiff`).
- Write serializers use the module's `StrictMixin` and list fields one by one. Field-level business errors use `core.exceptions.field_error(field, ErrorCode.X)`; state errors use `BusinessRuleError` (422) or `Conflict` (409).
- New company-owned models are registered in `tests/test_tenant_isolation.py`'s model registry.
- Before every commit: `make lint && make mypy`.
- Production rule (memory): read-only on the server; the data migration's effect on production is MİNA (10 lifts), the demo firm and three empty firms.

## Review Focus

1. **A technician offline with a form loaded before the office added an item.** The visit is accepted without that item. Test in Task 6.
2. **An owner corrects one note on a signed new-form visit after the template item was renamed.** The visit keeps the old label; `amended_after_signature` is set. Test in Task 7.
3. **The migration runs twice, or a firm is created after it.** Each firm has exactly one template with 3 periods and 66 items. Test in Task 3.
4. **The demo firm's 129 legacy visits.** Their read, the monthly report's attention lines and the portal read show labels, not enum codes. Test in Task 4 and Task 9.
5. **A 12-monthly visit's PDF with long notes.** It renders to more than one page without error. Test in Task 9.

---

## Part A — #168: a draft contract can be activated

### Task 1: `POST /contracts/{id}/activate/` and `current_contract.status`

**Files:**
- Modify: `apps/contracts/services.py` (add `activate`)
- Modify: `apps/contracts/api/v1/views.py` (action next to `terminate`, line ~137)
- Modify: `apps/elevators/api/v1/serializers.py:72-85` (`CurrentContractSerializer.status`) and `get_current_contract` (pass `line.contract.status`)
- Modify: `core/error_codes.py` (new `CONTRACT_NOT_DRAFT`)
- Modify: `openapi/v1.yaml` (generated), `CHANGELOG-API.md`
- Test: `tests/test_contract_activation.py` (new)

**Interfaces:**
- Produces: `apps.contracts.services.activate(*, contract: Contract) -> Contract`; raises `BusinessRuleError(ErrorCode.CONTRACT_NOT_DRAFT)` unless `contract.status == DRAFT`; sets `ACTIVE`, saves `status`, `updated_at`.
- Produces: `ErrorCode.CONTRACT_NOT_DRAFT = "CONTRACT_NOT_DRAFT", "Only a draft contract can be activated"`.
- Produces: `CurrentContractSerializer.status` (`ChoiceField(choices=ContractStatus.choices, read_only=True)`).
- Permission: the action uses the viewset's `contract` resource (WRITE: owner, admin, operations), the same as `terminate`. Update #168's text from "owner, admin" to "owner, admin, operations" when opening the PR.

- [ ] **Step 1: Write the failing tests** (copy the firm/contract fixture shape from `tests/test_contracts*.py`):

```python
def test_owner_activates_a_draft(api_owner, draft_contract):
    r = api_owner.post(f"/api/v1/contracts/{draft_contract.id}/activate/")
    assert r.status_code == 200
    assert r.json()["status"] == "active"

@pytest.mark.parametrize("status", ["active", "expired", "terminated", "renewed"])
def test_only_a_draft_is_activated(api_owner, draft_contract, status):
    draft_contract.status = status; draft_contract.save()
    r = api_owner.post(f"/api/v1/contracts/{draft_contract.id}/activate/")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONTRACT_NOT_DRAFT"

@pytest.mark.parametrize("role", ["technician", "accountant"])
def test_technician_and_accountant_cannot_activate(client_for, draft_contract, role):
    assert client_for(role).post(f"/api/v1/contracts/{draft_contract.id}/activate/").status_code == 403

def test_a_visit_is_accepted_once_the_contract_is_active(api_owner, draft_contract, covered_elevator, technician):
    # before: 422 NO_ACTIVE_CONTRACT_FOR_ELEVATOR; after activate: 201
    ...

def test_elevator_read_carries_the_contract_status(api_owner, draft_contract, covered_elevator):
    r = api_owner.get(f"/api/v1/elevators/{covered_elevator.id}/")
    assert r.json()["current_contract"]["status"] == "draft"
```

- [ ] **Step 2: Run** `pytest tests/test_contract_activation.py -v` → FAIL (404 on the action, missing `status`).
- [ ] **Step 3: Implement** `services.activate`, the `activate` action (`@extend_schema(request=None, responses={200: ContractReadSerializer})`, returns `self.get_serializer(contract).data` like `terminate`), the error code and the serializer field.
- [ ] **Step 4: Run** `pytest tests/test_contract_activation.py -v` → PASS; then `make test`.
- [ ] **Step 5:** `make spec`; add a `CHANGELOG-API.md` entry under "Changed since the first draft" ("A draft contract can be activated…; `current_contract.status` is new"); `make lint && make mypy`.
- [ ] **Step 6: Commit** `GH-168-feat: a draft contract can be activated, and the elevator says its contract's status`; push; `gh pr create` (Closes #168); wait for CI; merge per the user's go-ahead.

---

## Part B — #169: firm templates and the signed A4 form

### Task 2: The template models

**Files:**
- Modify: `apps/maintenance/models.py`
- Create: `apps/maintenance/migrations/0005_checklist_template.py` (generated)
- Modify: `tests/test_tenant_isolation.py` (registry)
- Test: `tests/test_checklist_template.py` (new)

**Interfaces:**
- Produces: `ChecklistTemplate(CompanyOwnedModel)`: `name` (`CharField(100)`); `UniqueConstraint(fields=["company"], condition=Q(is_deleted=False), name="uq_checklist_template_company")`; `db_table="checklist_template"`.
- Produces: `ChecklistPeriod(CompanyOwnedModel)`: `template` (FK, `PROTECT`, `related_name="periods"`), `name` (`CharField(60)`), `months` (`PositiveSmallIntegerField`, check `1 ≤ months ≤ 60`), `archived_at` (`DateTimeField(null=True, blank=True)`); unique live `(template, months)` among non-archived; ordering `["months", "id"]`; `db_table="checklist_period"`.
- Produces: `ChecklistTemplateItem(CompanyOwnedModel)`: `period` (FK, `PROTECT`, `related_name="items"`), `label` (`CharField(200)`), `order` (`PositiveIntegerField`), `archived_at` (null); ordering `["period__months", "order", "id"]`; `db_table="checklist_template_item"`.
- Produces: `apps.maintenance.templates.cumulative_items(period: ChecklistPeriod) -> QuerySet[ChecklistTemplateItem]` — live items of live periods of the same template with `months ≤ period.months`, ordered by `period.months`, `order`, `id`, `select_related("period")`.

- [ ] **Step 1: Write failing tests** in `tests/test_checklist_template.py`:
  - `test_one_live_template_per_company` (second create → `IntegrityError`).
  - `test_two_live_periods_cannot_share_months`; `test_an_archived_period_frees_its_months`.
  - `test_months_must_be_between_1_and_60` (0 and 61 → `IntegrityError`).
  - `test_cumulative_items_for_six_months` — template with periods 1, 3, 6, 12 and two items each → the 6-month list is the 1, 3 and 6 items in that order, no 12-month item.
  - `test_cumulative_items_skip_archived_items_and_periods`.
- [ ] **Step 2: Run** → FAIL (import errors).
- [ ] **Step 3: Implement** the models and `apps/maintenance/templates.py`; `python manage.py makemigrations maintenance -n checklist_template`; register the three models in the isolation registry.
- [ ] **Step 4: Run** `pytest tests/test_checklist_template.py tests/test_tenant_isolation.py -v` → PASS.
- [ ] **Step 5: Commit** `GH-169-feat: checklist templates, periods and items per firm`.

### Task 3: The default template, for new firms and for every existing firm

**Files:**
- Create: `apps/maintenance/default_template.py` (data only)
- Modify: `apps/maintenance/templates.py` (`seed_default_template`)
- Modify: `apps/users/services.py:129-138` (`register_company`, after `create_default_cash_account`)
- Modify: `core/management/commands/create_demo_account.py:141` (after the company is created)
- Create: `apps/maintenance/migrations/0006_seed_default_templates.py` (hand-written `RunPython`)
- Test: `tests/test_checklist_template.py`

**Interfaces:**
- Produces: `DEFAULT_TEMPLATE_NAME = "Bakım föyü"` and `DEFAULT_PERIODS: tuple[tuple[str, int, tuple[str, ...]], ...]` = `(("Aylık", 1, (...38 labels...)), ("6 Aylık", 6, (...14...)), ("12 Aylık", 12, (...14...)))` — labels copied verbatim, in order, from the spec's "The default template" section.
- Produces: `seed_default_template(company_id: UUID) -> ChecklistTemplate` — idempotent: returns the live template if one exists, otherwise creates template, periods and items (`order` = 1-based index). Uses `.unscoped`/explicit `company_id` so it runs in system context.
- The migration's `RunPython` must not import the live models or `default_template` indirectly through app code that may change: copy `DEFAULT_PERIODS` into the migration as a literal (frozen data), use `apps.get_model`, and skip a company that already has a live template. Reverse is a no-op.

- [ ] **Step 1: Write failing tests:**
  - `test_default_has_66_items_in_three_periods` — counts 38 / 14 / 14, months 1 / 6 / 12, first Aylık label `"Kabin içi havalandırma (fan)"`, last 12 Aylık label `"Fren bloğu kont."`.
  - `test_seeding_twice_leaves_one_template`.
  - `test_a_registered_firm_has_the_default_template` (through `register_company`).
  - `test_the_migration_seeds_existing_firms_once` — use the project's migration-test pattern from `tests/test_customer_address_migration.py` (migrate to `0005`, create two companies, migrate to `0006`, assert one template each with 66 items; migrate again → still one).
  - `test_frozen_migration_data_matches_the_default` — the migration's literal equals `DEFAULT_PERIODS` (so the two never drift at ship time).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the data module, `seed_default_template`, the two call sites and the migration.
- [ ] **Step 4: Run** `pytest tests/test_checklist_template.py tests/test_demo_account.py -v` → PASS.
- [ ] **Step 5: Commit** `GH-169-feat: every firm starts with the default maintenance form`.

### Task 4: Visit and answer fields; legacy answers get labels

**Files:**
- Modify: `apps/maintenance/models.py` (`MaintenanceVisit`, `MaintenanceVisitItem`)
- Create: `apps/maintenance/migrations/0007_visit_form_fields.py` (generated schema) and `0008_backfill_legacy_item_labels.py` (`RunPython`)
- Test: `tests/test_visit_form_fields.py` (new)

**Interfaces:**
- `MaintenanceVisit` gains: `checklist_period` (FK `ChecklistPeriod`, `PROTECT`, null, `related_name="visits"`), `period_name` (`CharField(60, blank=True)`), `started_at`, `finished_at` (`TimeField(null=True, blank=True)`), `risk_notes` (`TextField(blank=True)`), `drive_type` (`CharField(32, choices=elevators.DriveType.choices, blank=True)`), `serial_number` (`CharField(100, blank=True)`), `technician_signature_status` (`CharField(20, choices=[("signed","Signed")], blank=True)`). Check constraint `finished_at >= started_at` when both set.
- `MaintenanceVisitItem` gains: `template_item` (FK `ChecklistTemplateItem`, `PROTECT`, null, `related_name="answers"`), `label` (`CharField(200, blank=True)`), `section` (`CharField(60, blank=True)`), `order` (`PositiveIntegerField(default=0)`). `item` becomes `blank=True`; its check constraint becomes `Q(item__in=[*ChecklistItem.values, ""])`. New check: exactly one of `item != ""` / `template_item IS NOT NULL`. New unique `(visit, template_item)` where `is_deleted=False AND template_item IS NOT NULL`; the old `uq_maintenance_visit_item` gains `condition=Q(is_deleted=False) & ~Q(item="")`. Model ordering becomes `["visit_id", "order", "id"]`.
- Backfill: every legacy row gets `label` = the Turkish label for its enum value (the dictionary the web uses today, copied as a literal into the migration: e.g. `brake_system` → `"Fren sistemi"`; take all 16 from `shiftlush-web/src/i18n` `visit.checklistItem.*` keys), `section = "Bakım"`, `order` = the enum's position 1–16.
- Produces: `apps.maintenance.models.LEGACY_SECTION = "Bakım"`.

- [ ] **Step 1: Write failing tests:**
  - `test_an_answer_needs_an_item_or_a_template_item` (neither / both → `IntegrityError`).
  - `test_one_answer_per_template_item`.
  - `test_finished_before_started_is_refused`.
  - `test_backfill_labels_legacy_answers` — migration test: create a legacy item `brake_system` at `0007`, migrate to `0008`, assert `label == "Fren sistemi"`, `section == "Bakım"`, `order == 1`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `pytest tests/test_visit_form_fields.py tests/test_maintenance_visits.py -v` → PASS.
- [ ] **Step 5: Commit** `GH-169-feat: a visit records its period, times, risk notes and the lift's details`.

### Task 5: Read side — the template endpoint and labelled answers everywhere

**Files:**
- Create: `apps/maintenance/api/v1/template_views.py`, add to `apps/maintenance/api/v1/urls.py`
- Modify: `apps/maintenance/api/v1/serializers.py` (`MaintenanceVisitItemSerializer`, `MaintenanceVisitReadSerializer`)
- Modify: `apps/portal/api/v1/serializers.py` (`PortalVisitItemSerializer`)
- Modify: `apps/reports/content.py:259` (attention lines use `item.label`), `templates/reports/monthly.html:72` (print the label; drop `|label:"items"`; "Dikkat gerekiyor" → "Hayır")
- Modify: `core/permissions.py` (resource `checklist_template`: READ owner, admin, operations, technician; WRITE owner, admin)
- Test: `tests/test_checklist_template_api.py` (new), `tests/test_maintenance_visits.py`, `tests/test_monthly_report*.py`

**Interfaces:**
- `GET /api/v1/maintenance/checklist-template/` → `{"id", "name", "loaded_at": <server now, ISO>, "periods": [{"id", "name", "months", "items": [{"id", "label", "order"}]}]}` — live periods and live items only, ordered. 200 with the firm's template; a firm without one gets it seeded (`seed_default_template`) rather than a 404.
- With `?elevator=<id>` the template response also carries `suggested_period` (period id) and `periodic_history` (bool), from `apps.maintenance.templates.suggest_period(elevator: Elevator, template: ChecklistTemplate, today: date) -> tuple[ChecklistPeriod, bool]`: the longest live period P such that the lift has no completed visit whose period has `months ≥ P.months` within the last `P.months` months; but if the lift has no completed visit with any period at all, the shortest period and `periodic_history = False` (spec decision 4). Tests: `test_no_periodic_history_suggests_monthly`; `test_six_months_since_last_six_monthly_suggests_six_monthly`; `test_recent_twelve_monthly_covers_six_monthly`.
- Visit read items become `{"id", "template_item", "label", "section", "order", "result", "note"}` (`item` stays in the payload, nullable, for one release; note it in the changelog as deprecated). Visit read gains `checklist_period`, `period_name`, `started_at`, `finished_at`, `risk_notes`, `drive_type`, `serial_number`, `technician_signature_status`, `technician_signature_state`.
- Produces for Task 8: `technician_signature_state(visit) -> str` in `apps/maintenance/signatures.py`, values `signed` / `pending` / `none`; and `with_signature` also annotates `has_technician_signature_image`.

- [ ] **Step 1: Write failing tests:**
  - `test_template_lists_live_periods_and_items_in_order`; `test_template_hides_archived`; `test_template_carries_loaded_at`.
  - `test_accountant_cannot_read_the_template` (403); `test_another_firms_template_is_never_returned`.
  - `test_legacy_visit_reads_with_labels` (`items[0]["label"] == "Fren sistemi"`).
  - `test_report_attention_line_prints_the_label` (legacy and new answer with `attention_needed`).
  - `test_portal_visit_items_carry_labels`.
- [ ] **Step 2–4:** run → FAIL, implement, run → PASS (`make test`).
- [ ] **Step 5:** `make spec`, changelog entry; commit `GH-169-feat: read the firm's maintenance form, and every answer by its label`.

### Task 6: Recording a visit on the form

**Files:**
- Modify: `apps/maintenance/api/v1/serializers.py` (`MaintenanceVisitWriteSerializer`, new `FormAnswerSerializer`)
- Modify: `apps/maintenance/services.py` (`record_form_answers`)
- Modify: `apps/elevators` nothing; the lift write-back lives in the service
- Modify: `core/error_codes.py` (`CHECKLIST_INCOMPLETE`, `CHECKLIST_ITEM_NOT_IN_PERIOD`)
- Test: `tests/test_visit_form_create.py` (new)

**Interfaces:**
- Write fields added: `checklist_period` (PK, scoped to the firm's live periods), `template_loaded_at` (`DateTimeField`, write-only, required with `checklist_period`), `started_at`, `finished_at`, `risk_notes`, `drive_type`, `serial_number`, `technician_signature_status`; `items` accepts `{template_item, result, note}` when `checklist_period` is sent and `{item, result, note}` (legacy) only when it is not and the visit is not being created.
- On create, `item` (the enum) is refused with `serializers.ValidationError({"items": ErrorDetail("Use template_item.", code="legacy_item")})`.
- `services.record_form_answers(*, visit: MaintenanceVisit, period: ChecklistPeriod, answers: list[FormAnswer], loaded_at: datetime, completed: bool) -> None`:
  - allowed = items of `cumulative_items(period)` **plus** items of those periods archived after `loaded_at`; an answer outside it → `field_error("items", ErrorCode.CHECKLIST_ITEM_NOT_IN_PERIOD)`.
  - required (when `completed`) = live items of the cumulative set with `created_at ≤ loaded_at`; any unanswered → `field_error("items", ErrorCode.CHECKLIST_INCOMPLETE)`.
  - creates rows copying `label`, `section = item.period.name`, `order` = position in the cumulative list (1-based); sets `visit.period_name = period.name`.
- Technician signature rule (decision 1): when `status == completed`, `checklist_period` is set and the request user is the named technician, `technician_signature_status` must be `"signed"` (`required`); otherwise optional.
- Lift write-back (decision 5): in `perform_create`, after save: for `drive_type` and `serial_number`, if the elevator's field is blank and the visit's is not, set it on the elevator (`update_fields`).
- `checklist_period` optional for `incomplete` / `access_denied` (decision 7).

- [ ] **Step 1: Write failing tests:**
  - `test_six_monthly_visit_needs_monthly_and_six_monthly_answers` (52 answers → 201; 51 → 400 `CHECKLIST_INCOMPLETE`).
  - `test_twelve_monthly_answer_on_a_six_monthly_visit_is_refused` (`CHECKLIST_ITEM_NOT_IN_PERIOD`).
  - `test_item_added_after_loaded_at_is_not_required` (Review Focus 1).
  - `test_answer_to_item_archived_after_loaded_at_is_accepted`.
  - `test_another_firms_template_item_is_not_found` (400 `does_not_exist` on the item, never 201).
  - `test_answers_copy_label_section_and_order`.
  - `test_technician_must_sign_own_completed_form_visit`; `test_office_entry_needs_no_technician_signature`.
  - `test_incomplete_visit_needs_no_period`.
  - `test_blank_lift_serial_is_filled_from_the_visit`; `test_lift_serial_is_not_overwritten`.
  - `test_legacy_item_is_refused_on_create`.
- [ ] **Step 2–4:** run → FAIL, implement, run → PASS (`make test`; the existing `tests/test_maintenance_visit_create.py` cases that post the enum are moved to `template_item` answers).
- [ ] **Step 5:** `make spec`; `CHANGELOG-API.md` (breaking: creating a visit with `item` is refused) in the same commit; commit `GH-169-feat: record a visit on the firm's form`.

### Task 7: Correcting a recorded visit

**Files:**
- Modify: `apps/maintenance/services.py` (`set_checklist` split), `apps/maintenance/api/v1/serializers.py` (`update`, `SetChecklistSerializer`), `apps/maintenance/api/v1/views.py:206-225`
- Test: `tests/test_visit_form_edit.py` (new)

**Interfaces:**
- `services.update_form_answers(*, visit: MaintenanceVisit, answers: list[FormAnswer]) -> None` — for a visit with `checklist_period`: each answer must match an existing row by `template_item` (else `CHECKLIST_ITEM_NOT_IN_PERIOD`); updates `result` and `note` in place; never touches `label`/`section`/`order`; when `visit.status == completed`, every existing row must still have a result (it always does — rows are not removed).
- `services.set_checklist` keeps today's delete-and-recreate, now only for visits without a period; called with a period visit it delegates to `update_form_answers`.
- `checklist_period` and `template_loaded_at` in a PATCH → 400 `read_only`, like the signature fields.

- [ ] **Step 1: Write failing tests:**
  - `test_correcting_a_note_keeps_the_old_label_after_a_rename` (Review Focus 2; also asserts `amended_after_signature` on a signed visit).
  - `test_answer_to_an_item_archived_since_can_be_corrected`.
  - `test_period_cannot_change`.
  - `test_legacy_visit_can_still_be_corrected_with_item_codes`.
- [ ] **Step 2–4:** FAIL → implement → PASS (`make test`).
- [ ] **Step 5: Commit** `GH-169-feat: correcting a recorded form keeps what it said`.

### Task 8: The technician's signature image

**Files:**
- Modify: `apps/attachments/models.py` (`AttachmentCategory.TECHNICIAN_SIGNATURE = "technician_signature", "Technician signature"`; migration generated)
- Modify: `apps/maintenance/signatures.py` (generalise `check_signature_upload` / `check_signature_confirm` to take the category and read the matching status field), `apps/attachments/services.py:127,240`, `apps/attachments/api/v1/views.py:63` (cannot be deleted either), `apps/portal/api/v1/views.py:251,374` (portal sees it)
- Test: `tests/test_visit_signature.py` (extend)

**Interfaces:**
- `check_signature_upload(company_id, object_type, visit_id, mime_type, size_bytes, *, category: str)`; same for confirm. For `TECHNICIAN_SIGNATURE` the visit must have `technician_signature_status == "signed"`; one image per visit per category (`SIGNATURE_EXISTS`).

- [ ] **Step 1: Write failing tests:** `test_technician_signature_upload_needs_a_signed_status`; `test_second_technician_signature_is_refused`; `test_technician_signature_cannot_be_deleted`; `test_building_and_technician_signatures_coexist`; `test_technician_signature_state_pending_then_signed`.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** `make spec`; commit `GH-169-feat: the technician signs the form too`.

### Task 9: The A4 form

**Files:**
- Create: `apps/maintenance/documents.py`, `templates/maintenance/visit_form.html`
- Modify: `apps/maintenance/api/v1/views.py` (`@action(detail=True, methods=["get"], url_path="form.pdf")`), `apps/portal/api/v1/views.py` (same for the portal user's own visits), `core/permissions.py` if needed (office roles read through `maintenance_visit`)
- Test: `tests/test_visit_form_pdf.py` (new)

**Interfaces:**
- `apps.maintenance.documents.build_form_html(visit: MaintenanceVisit) -> str` and `render_form_pdf(visit) -> bytes` (raises `apps.reports.documents.PdfRenderingUnavailable` when WeasyPrint is missing, mapped to 503 `SERVICE_UNAVAILABLE` like the report); signature images fetched with the helper `apps.reports.documents.fetch_images` uses.
- Layout (spec "The A4 form"): header with company `display_name`, `legal_name`, phone and address from the company record; date, start, end, `drive_type` label (Elektrikli / Hidrolik), visit `serial_number`; customer and building; sections in two columns, each row with three boxes Evet / Hayır / İlg. yok and the mark; risk notes, parts, notes; two signature boxes ("Bakım yapan yetkili" with technician name, "Tesis sahibi/yetkili" with signer name and role). A legacy visit prints its rows under one "Bakım" section.
- Response: `application/pdf`, `Content-Disposition: inline; filename="bakim-foyu-<registration_number or id>-<visit_date>.pdf"`.

- [ ] **Step 1: Write failing tests** (HTML-level, so they run without WeasyPrint; one PDF smoke test marked like the report's):
  - `test_form_html_lists_every_answer_with_its_mark`; `test_form_html_prints_both_signers`; `test_legacy_visit_renders_under_one_section`.
  - `test_twelve_monthly_visit_with_long_notes_renders_pdf` (Review Focus 5; skipped when WeasyPrint is unavailable, as the report tests do).
  - `test_another_firms_visit_pdf_is_404`; `test_technician_reads_own_visit_pdf`; `test_portal_user_reads_only_own_customers_pdf`.
  - `test_pdf_unchanged_after_template_edit` — compare `build_form_html` before and after renaming an item.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** `make spec`; commit `GH-169-feat: every visit has its A4 form`.

### Task 10: Template editing endpoints and demo data

**Files:**
- Modify: `apps/maintenance/api/v1/template_views.py`, `urls.py`, serializers
- Modify: `core/demo_activity.py:85,317` (new demo visits after this date use the template: pick `Aylık`, every 6th month per lift `6 Aylık`, answers mostly `ok`, a few `attention_needed` with notes; legacy history stays)
- Test: `tests/test_checklist_template_api.py`, `tests/test_demo_activity.py`, `tests/test_n_plus_one.py`

**Interfaces:**
- `POST /maintenance/checklist-template/periods/` `{name, months}`; `PATCH …/periods/{id}/` `{name}` (months immutable once a visit uses the period); `POST …/periods/{id}/archive/` (409 `RECORD_IN_USE` while it has live items).
- `POST /maintenance/checklist-template/items/` `{period, label}` (appended: `order = max+1`); `PATCH …/items/{id}/` `{label}`; `POST …/items/{id}/archive/`; `POST …/periods/{id}/reorder/` `{item_ids: [...]}` (must be exactly the live items of that period, else 400).
- WRITE: `checklist_template` resource (owner, admin).

- [ ] **Step 1: Write failing tests:** add, rename, archive, reorder (happy path and wrong set → 400); `test_operations_cannot_edit_the_template` (403); `test_archived_item_disappears_from_the_template_read`; `test_period_with_live_items_cannot_be_archived`; `test_demo_activity_records_form_visits`; `test_visit_list_query_count_is_flat` with template answers.
- [ ] **Step 2–4:** FAIL → implement → PASS (`make test`, `make test-pg`).
- [ ] **Step 5:** `make spec`, changelog; commit `GH-169-feat: a firm edits its maintenance form`.
- [ ] **Step 6:** Final verification in a throwaway `git worktree add --detach` at the branch head: `make lint && make mypy && make test && make test-pg`. Check `git show --name-only` of every commit for foreign files. `gh pr create` (Closes #169), wait for CI, report to the user, merge per their go-ahead. After deploy, read-only: `showmigrations maintenance`, count templates per firm (expect one each, 66 items).
