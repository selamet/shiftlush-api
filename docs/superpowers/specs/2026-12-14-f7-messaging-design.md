# F7 — Messages: SMS on events, bulk SMS, WhatsApp click-to-chat

Issue #147. Roadmap: `2026-10-23-competitive-gap-roadmap.md`, F7.

## Why

The firms we compete for text their customers: the visit is done, here is the
form; your fault is received, a technician is on the way, it is fixed. Today
the office does it by hand from a phone, if at all.

## Decisions made without asking (per the instruction not to stop for questions)

- **Who pays: the firm, with its own provider account.** No credit resale.
  The firm enters its Netgsm user code, password and approved sender name
  (başlık). Messages carry its name, and it pays Netgsm directly.
- **The provider is Netgsm first.** It sits behind a small provider interface
  (`send`, `balance`), so İleti Merkezi or Mutlucell is one class later.
- **WhatsApp is click-to-chat only (phase 1),** done entirely in the web app:
  a `wa.me` link with the prepared text and the document link. The Business
  API is phase 2 and is not built.
- **Every event is off by default.** The firm turns each one on and may
  reword it. Unknown placeholders stay as written.
- **İYS:** service messages (about the customer's own lifts) need no consent.
  Commercial bulk messages go only to contacts with `commercial_sms_consent`,
  and carry the firm's own opt-out line (`opt_out_text`, the İYS "RET" line its
  provider gave it). A commercial send without that line is refused. Consent
  is recorded by the firm in İYS; we store only the flag.
- **Payment reminders and renewal notices** are sent as bulk messages to
  picked customers for now, not as automatic events.

## Approaches

1. **Queue a row, send from the worker (chosen).** The message is a `queued`
   row written in the caller's transaction and sent by a `django.tasks` task
   on commit. A rolled-back fault texts nobody, a slow provider never holds a
   request, and the log shows every send and failure.
2. Send inline in the request. Simpler, but a provider timeout would fail the
   visit or fault save.
3. A per-event outbox with retries and backoff. More robust, but more than a
   first version needs. A failed message is visible in the log and can be
   resent by hand.

## Design

- `MessagingSettings` (one per firm): provider, username, encrypted password,
  sender, opt-out line, `enabled` and `templates` by event.
- `SmsMessage`: phone (`905…`), text, event, status (queued, sent, failed),
  provider reference, error, subject.
- **Events:**
  - `visit_done` goes to the customer's primary contact, or else the
    customer's phone, with the visit's F3 document link.
  - `fault_received`, `fault_assigned` and `fault_resolved` go to the fault's
    reporter phone. The resolved message carries the document link.
  - Each event is sent once per subject per phone.
- Only Turkish mobiles (`5XXXXXXXXX`) are texted. Landlines are skipped.
- **Endpoints:**
  - `GET` and `PATCH /messaging/settings/`. The password is write-only;
    `has_password` says whether one is stored.
  - `GET /messaging/balance/`.
  - `POST /messaging/test/`.
  - `POST /messaging/bulk/`, with `dry_run` for counting.
  - `GET /messaging/messages/`, the log.
- **Permission resource `messaging`:** the owner and admin read and write;
  operations reads.
- **Tests and development:** `SMS_PROVIDER_OVERRIDE = "fake"` swaps the
  provider for an in-memory outbox.

## Left to the builder

- Default wording is ASCII. Turkish letters would push most messages over one
  SMS.
- No automatic retry of a failed message.
