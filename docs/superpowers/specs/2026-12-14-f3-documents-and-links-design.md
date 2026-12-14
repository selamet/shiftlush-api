# F3 — Signed documents and public links

Roadmap issue #143. Decided without a round of questions, per the standing
instruction to finish the roadmap in order; each call below is marked as ours.

## Intent

A building manager should be able to see what the firm did — the visit's form,
the fault's service report — without an account, from a link the technician or
the office sends. The building should also be able to say how the visit went.

## What already existed

- The visit's A4 form PDF (`/maintenance-visits/{id}/form.pdf`) with both
  signatures (building and technician).
- Fault labour and parts amounts (#185); they stay on the invoice, not here.

## Built

1. **Fault service report.** `GET /faults/{id}/report.pdf`, A4, WeasyPrint,
   `templates/faults/service_report.html`. What was reported, who went, the
   timestamps, what was done and the parts. *Our call:* no prices — the invoice
   shows them, and a report forwarded to residents should not.
2. **Document links.** `DocumentLink` (firm-owned): kind `visit|fault`, the
   record, the customer (for scoping), a 32-character `secrets.token_urlsafe`
   token, `expires_at`, `revoked_at`.
   - `POST /document-links/ {visit|fault}` returns the record's live link or
     makes one (one live link per record). Answers 201 either way.
   - `POST /document-links/{id}/revoke/` — immediate; 409
     `LINK_ALREADY_REVOKED` the second time. Sharing again after a revoke makes
     a new token; the old one never opens again.
   - `GET /document-links/?visit=&fault=` — scoped to a technician's customers.
   - Public, no authentication, throttled per address (`public_document`,
     60/hour): `GET /public/documents/{token}/` (summary JSON) and
     `GET /public/documents/{token}/document.pdf`. Unknown, revoked, expired,
     or a deleted record: all the same 404.
   - The web page is `/d/{token}` (`FRONTEND_URL`).
   - *Our calls:* 90-day lifetime; technicians may share and revoke (they are
     the ones standing next to the manager); the accountant reads only.
   - Permission resource `document_link` (read: all staff; write: owner, admin,
     operations, technician; scopable), granted to existing firms' seeded
     roles by `sharing/0002`.
3. **Rating.** `MaintenanceVisit.rating` (1–5, DB-checked) and
   `rating_comment`, written with the visit like the signature fields; shown on
   the form PDF and in the public summary.

## Non-goals

- The building writing the rating through the public link (would need a
  public write; the rating is captured on the technician's phone).
- E-mailing the link: the office copies it into whatever it uses.

## Web

Share / copy / revoke on the visit and fault screens, the fault report
download, the rating input next to the building's signature, and the public
`/d/$token` page outside the app shell.
