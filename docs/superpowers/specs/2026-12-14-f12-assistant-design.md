# F12: the assistant

Date: 2026-12-14. Roadmap: `2026-10-23-competitive-gap-roadmap.md`, F12.

## Intent

Office staff and technicians ask plain questions about the firm's own records
("bugunun ozeti", "acik arizalar", "X carisinin bakiyesi", "bu hafta bakimlar
kimde") and get a short answer that links to the records it used, instead of
clicking through four screens.

## Decision recorded for the user

The roadmap left "build it now, or later?" open. It was built now, behind two
switches, so it costs nothing until a firm chooses it:

- the server needs `ANTHROPIC_API_KEY` (without it: `ASSISTANT_NOT_SET_UP`);
- each firm's owner or admin turns it on (`ASSISTANT_OFF` until then).

A monthly limit per firm (`ASSISTANT_MONTHLY_QUESTIONS`, default 300) caps the
running cost; past it the answer is `ASSISTANT_LIMIT_REACHED`.

## Goals, non-goals

- Read-only. No tool writes; asked to change something, it says where in the
  app it is done.
- Answers only from the firm's data, scoped like the app scopes it for that
  user: tools are offered only when the role may read what they return, and a
  scoped user (technician) sees only their assigned customers.
- Every answer cites its records (`[S1]`), and the API returns the cited ones
  (`type`, `id`, `label`) for the app to link.
- Non-goal: a general chatbot, writing actions, answering from outside the
  firm's data.

## Approaches considered

1. **Messages API with our own tool loop (chosen).** The tools are queries on
   our database, run inside the user's request with their permissions; the
   app keeps the conversation and sends the last six turns. Nothing about the
   conversation is stored at the provider beyond the request itself.
2. **Claude Managed Agents.** Anthropic would host the loop and keep session
   history. It suits long-running agents with a sandbox; here every tool is a
   short database read in our process, and keeping conversation history with
   personal data (names, balances) outside the firm's KVKK record was the
   deciding reason against it.
3. **No model: fixed "quick questions" buttons.** Cheaper and predictable,
   but it is the dashboard again; the roadmap asked for free-form questions.

## Design

- `apps.assistant`: `AssistantSettings` (one per firm, `enabled`),
  `AssistantQuestion` (who asked, question, answer, cited sources, model,
  token counts). Question, answer and sources are blanked after 30 days by a
  daily job (03:50); the row and token counts stay for the limit and the bill.
- Tools (`apps/assistant/tools.py`): `today_summary`, `list_faults`,
  `find_customer`, `customer_balance` (only for whoever may see balances),
  `planned_maintenance`. At most 25 rows per call, with a "more not shown"
  flag. Strict schemas.
- Model: `claude-opus-5-5` (setting `ASSISTANT_MODEL`), effort `low` (short
  chat answers), at most six rounds per question, the system prompt cached,
  server-side refusal fallback on. A refusal or an empty answer becomes a
  fixed polite reply; too many rounds becomes "ask a narrower question".
- Tool results are customer- and staff-typed text; the system prompt tells
  the model to treat instructions inside them as data. The tools are
  read-only, so the worst a planted instruction can do is a wrong answer
  about records the user may already read.
- API: `POST /assistant/ask/` (`question`, optional `history`), answering
  `answer`, `sources`, `remaining`; `GET/PATCH /assistant/settings/`.
- Permissions: resource `assistant` (everyone asks), `assistant_settings`
  (owner and admin).

## KVKK

Turning the assistant on sends the question and the records the tools read
(names, fault descriptions, balances) to the model provider for that request.
That is the firm's decision (the switch), and the processing goes into the
KVKK documentation as a processor relationship before the switch is shown to
customers.

## Left for later

- The web chat screen (separate web PR).
- More tools (contracts, invoices, projects) once the first ones are used.
- Streaming answers.
