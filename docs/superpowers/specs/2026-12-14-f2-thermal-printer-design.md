# F2 — Thermal printer: slips, receipts, QR labels

Roadmap issue #142. Decided without a round of questions, per the standing
instruction to finish the roadmap in order; each call below is ours.

## Intent

A paper slip in the customer's hand at the lift: the visit slip, the fault
service slip, the collection receipt, and the lift's QR label, from the
technician's phone, without a laptop or a label printer.

## Approach (our call: roadmap option 1)

- **Android Chrome:** straight to a Bluetooth ESC/POS pocket printer (58 or
  80 mm) through Web Bluetooth. The bytes are built on the phone.
- **iPhone, and any browser without Web Bluetooth:** the same slip opens as a
  page the width of the roll, for the print dialog or the printer vendor's app
  (share sheet). A native shell (option 2) waits until iPhone technicians are
  shown to be common.
- Cloud printing (option 3) is not done.

## How

All in the web app except two small API pieces.

- **ESC/POS writer** (`src/lib/escpos.ts`): initialise, PC857 code page
  (`ESC t 13`, Turkish letters mapped by hand; unknown characters print "?"),
  bold, double size, alignment, word wrap to 32 / 48 columns, label/value
  lines, a native model-2 QR (`GS ( k`), feed and cut.
- **Slip** (`src/lib/slip.ts`): one list of blocks, drawn as ESC/POS bytes or
  as the roll-sized page.
- **Printer** (`src/lib/printer.ts`): pick the printer once (Chrome remembers
  the grant), write in 180-byte chunks to the first writable characteristic
  of the common printer services. The paper width and the printer's name are a
  per-device setting in this browser.
- **Settings screen** `/settings/printer`: paper width, choose the printer,
  print a test page (Turkish letters and a QR, to check the code page).
- **Documents:**
  - *Bakım fişi:* firm, lift, date, technician, checklist count and the
    answers that need attention, notes, parts, signature state, collected on
    the visit, and a QR to its F3 public link.
  - *Arıza servis fişi:* reference, reported / on site / resolved times, work
    done, parts, labour and parts amounts, collected on the fault, QR to its
    F3 link.
  - *Tahsilat makbuzu:* number, customer, amount, method, date, collector.
  - *QR etiket:* firm, lift, registration number and the QR to the public
    fault page (`/q/<token>`).
- **API:** `POST /print/qr/ {text}` draws a QR as SVG for the page fallback
  (the web has no QR encoder and the API already has one); and field
  collections filter by `visit` and `fault`, for the slip's "collected" line.

## Non-goals

- Raster printing of images or logos.
- Printer models with a code page other than PC857 at 13; the test page shows
  whether a model fits.
- A link on the receipt: collections have no public document (yet).
