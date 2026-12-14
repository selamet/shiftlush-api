# F5 — Configurable checklists by lift type

Roadmap issue #145. Decided without a round of questions, per the standing
instruction to finish the roadmap in order; each call below is ours.

## What already existed

The firm's own form (spec 2026-12-03-maintenance-form-templates-design): a
template with periods (monthly, 6-monthly, 12-monthly) of ordered items, edited
in settings, seeded from the 66-item default; a visit copies each item's label,
section and order, so editing the form never rewrites past visits
(versioning); completed visits answer every item on the form as loaded.

## Gaps closed

1. **Areas.** `ChecklistTemplateItem.category` (machine room, car, shaft,
   doors, safety circuits, ropes and sheaves, fixings). The form groups by it,
   and a visit's answer copies it as its `section` (falling back to the period
   name), so the visit and its PDF read by area as in the video.
2. **A note on a fault.** `requires_note`: an "attention needed" answer on such
   an item without a note is refused, `400 CHECKLIST_NOTE_REQUIRED`, on create
   and on correction.
3. **By lift type.** `drive_types` (empty = every lift). A completed visit is
   required to answer only the items that apply to its drive type (the visit's
   own, else the lift's; unknown = all). *Our call:* one form per firm with
   per-item applicability instead of a template per lift type — the existing
   single-template API and settings screen stay, and the drive type the
   technician already records on the form picks the items.
4. **The default set's rules.** Each of the 66 default items gets an area, a
   note rule (safety items) and, for motor/sheave/brake items, the electric
   drive types. New firms are seeded with them; migration 0011 applies them
   once to existing firms' items that still carry a default label and have no
   area (a firm's own grouping is kept).
5. **Web:** the settings screen edits area, note rule and drive types per
   item; the visit form groups by area, hides items for other drive types,
   asks for a note where required, and offers "Mark section all OK".

## Non-goals

- A photo requirement per item (photos arrive after the visit from the
  outbox; enforcing it needs its own design).
- Hydraulic-only default items: the default set comes from an electric
  traction form; firms add hydraulic items and mark them hydraulic.
- Review of the default rules by a person in the trade (the user's decision
  in the roadmap); the rules are editable per firm.
