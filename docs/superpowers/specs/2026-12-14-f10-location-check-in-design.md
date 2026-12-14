# F10: Location check-in for the field team

Issue #206. Roadmap: `2026-10-23-competitive-gap-roadmap.md`, F10.

## Why

The office cannot tell whether a visit recorded at 14:00 was recorded at the
lift or in the van three districts away. The owner wants a quiet signal that
says "this one was recorded somewhere else" without watching anyone.

## Decisions made without asking (per the instruction not to stop for questions)

- **Check-in only. No live location.**
  - A PWA cannot report from the background, so live tracking waits for the
    F2 native shell anyway.
  - Continuous tracking of employees needs explicit consent under KVKK, and
    consent given to an employer is hard to call free. A one-off position at
    the moment of a work record is tied to the work itself, which is an easier
    case to justify.
- **When:** the phone sends its position once, when a visit is recorded and
  when a technician presses "arrived" on a fault. If the phone refuses, the
  work is still recorded; there is simply no check-in.
- **Who:** only the technician of that visit or fault checks in. It is where
  their phone was that counts.
- **The verdict:**
  - The position is compared with the building's, falling back to its
    estate's.
  - Within 300 m it is on site; further than that it is away. The phone's own
    accuracy is forgiven up to 200 m more.
  - Without a building position the verdict is unknown.
- **Retention:** the raw position is wiped after 90 days by a daily job. The
  distance and the verdict stay, because they are what the office acted on.
- **Who sees it:** owner, admin and operations see every check-in, in a
  "Konum onayları" list filtered to "away" by default. A technician sees their
  own. The accountant does not.

## Approaches

1. **A separate check-in record, posted after the work record (chosen).**
   Visit and fault flows are unchanged. A failure to get a position never
   blocks the work. One endpoint covers both.
2. **An optional position on the visit create and fault arrive bodies.** Two
   bodies change, and the visit form, which is already long, would carry
   location logic.
3. **Live tracking.** Not possible from a PWA; see above.

## Design

- **Model:** `CheckIn`, belonging to the company. It holds:
  - the user and the elevator;
  - exactly one of a visit or a fault, each one-to-one;
  - latitude and longitude, wiped later;
  - the phone's accuracy, the distance to the building and the verdict;
  - `recorded_at`.
- **Endpoints:**
  - `POST /check-ins/` with `visit` or `fault`, `latitude`, `longitude` and
    `accuracy_m`. It needs an idempotency key. A second check-in for the same
    work is refused with `CHECK_IN_EXISTS`.
  - `GET /check-ins/`, filtered by `verdict`, `user`, `elevator`, `date_from`
    and `date_to`.
- **Permission:** a new `checkins` resource, read and write for owner, admin,
  operations and technician.
- **Daily job:** `forget_check_in_positions` at 03:40.

## Left to the builder

- **Live location** comes with the native shell (F2), if a firm asks and its
  staff consent.
- **A map of today's check-ins** for the office. The list is enough to act on.
