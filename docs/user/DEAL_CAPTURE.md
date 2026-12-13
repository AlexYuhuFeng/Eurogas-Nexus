# Deal capture and the end of the day

Two tasks of the Book area. **Book → Trades** shows every trade the moment it is done, so
Position, Limits and the board work on the live book: screen trades from the venues' trade feeds
and export files, and phone trades recorded once, each with its trader, book, the decision behind
it and its state in the ETRM. **Book → Close the business day** takes the ETRM's bookings, settles
what differs and closes the day; it links to Trades rather than listing the trades again (one
home for each piece of information). The day's trades reach managers and the remote risk function
as the daily pack (PDF and XLSX, English and Chinese). The ETRM stays the official record:
everything here is the desk's own copy, provisional until the ETRM books it and labelled *desk
estimate, before ETRM close* until the day is closed. Nothing here places, sends or pre-fills an
order (AGENTS.md rule 8).

An old link to the blotter (`?mode=book&task=blotter`) opens Trades; Close keeps its address
(`?workspace=contracts&task=deals`), and Trades is `?workspace=contracts&task=trades`.

## 1. Bring the day's trades in

- **Trade feeds**: screen trades are to arrive from the exchanges' and brokers' own trade feeds,
  through the desk's own entitlement. No feed connector is connected in this release: the header
  of Trades says *No trade feed connected*, with when the last export file was read and whether
  the watched folder is on. When a feed is connected the header says *Trade feeds live*, or *Trade
  feed delayed* with the feed's name; until then screen trades come in by file.
- **Upload**: choose the book, leave *File layout* on *Recognise from the headers* (or name the
  layout), and pick the file. The result says how many deals were new, corrected, cancelled,
  already held, and how many rows could not be read.
- **Watched folder**: with `EUROGAS_NEXUS_DEAL_DROP_DIR` set, drop the file in
  `<folder>/<book id>/` (or `<folder>/<book id>/<layout name>/`). The monitoring worker imports
  it and moves it to `imported/` or `refused/` beside a `.result.txt` note.
- **A phone trade** (bilateral and voice-broker deals): *Record a phone trade*, once, in the
  ETRM's own fields: counterparty, buy or sell, hub, period, volume and its unit, price and its
  unit, physical or financial, when it was traded (empty: now), the trader (empty: you) and the
  call's reference (a recorder id, a line and time), the book, and the **decision** behind it (an
  opportunity or a contract's hedge band, if there is one). The trade is provisional until the
  ETRM books it, and is marked *Phone* on Trades, in the ETRM sheet's *Source* column and in the
  packs, with the fields that were typed. If a live trade of the same day has the same
  counterparty, side, hub, period, volume and price, the form flags *Same trade twice*: *Keep
  both* records it beside the other (written in the audit trail, and the two are not flagged
  again), *Don't record it* leaves it out. See section 4 for its ETRM ticket.

Exporting the same day again is safe: a deal is recognised by its venue and venue trade id, so a
repeat adds nothing; a changed deal becomes a new version (the earlier one is kept, see
*N versions* on the row) and a cancelled deal stays on Trades marked *cancelled*.

## 2. The deals in the position, during the day

A captured deal is in the desk's position the moment it is stored: the position ladder, Today,
credit exposure, mandate usage, the limit alerts, the reports and the daily pack all read one
position source, so no two of them can disagree. A screen that is open changes within a second
of a new, corrected or cancelled deal (it re-reads on the deal at once, whatever the price tape
is doing). While a deal's day is not closed every figure built from it says *desk estimate,
before ETRM close*; a deal with no price is listed as not valued, never counted as zero.

**One deal is counted once.** When the ETRM extract is loaded into the book
(`scripts/ops/import_etrm_trades.py`) before the day is closed, each ETRM trade is matched with
the captured deal it is, by the same rule as the end-of-day check:

1. a pair recorded when a day was closed;
2. else the exchange's trade id: the ETRM column the layout file names (`reference_column` in
   `etrm_entry_sheet.toml`) equals the deal's trade id;
3. else, for an ETRM trade without that column, the same hub, buy or sell, and delivery period
   (the closest volume and price among several).

Until the day is closed the captured deal counts (a correction or a cancellation shows at once);
once it is closed the ETRM trade counts (the official record). The order in which deals are
captured, the extract is loaded and the day is closed does not matter.

**Physical or financial.** The position shows physical, financial and net. Each captured deal is
classified, in order, by a choice made by hand on Trades (*In position as*; recorded as
entered by hand, with who and when, audited), by the deal itself when it says physical, then by
the rule file `reference_data/desk/position_kinds.toml`: options and swaps financial; exchange
spot and prompt products (delivering within three gas days) physical; exchange futures financial
until their first delivery day, physical from then on; bilateral and broker forwards physical
(title transfer at the hub); anything else financial. To change the rule, copy the file into the
folder named by `EUROGAS_NEXUS_DEAL_FORMATS_DIR` and edit it. The ETRM entry sheet's physical
column follows the same classification.

**Units.** The ladder's *Captured deals in it* rows give each hub and month in the desk's unit,
therms per day at NBP and MW at the continental hubs, with the MWh on hover, in exact decimals
from the deal to the row.

## 3. Trades: read, assign and link the day's trades

One row per trade: time, hub, period, buy/sell, volume as traded (MW, th/d, MWh/d), **trader and
book**, counterparty (or *Cleared* with the exchange), the exchange reference, the **ETRM** column,
the **decision**, and **where it came from** (file and line, by phone, or by hand and by whom).
Filter by trader, hub and venue. Rows a file could not read are listed above the trades with the
reason; mark one as dealt with (for example after recording it). Trades shows no price total,
average or position: Position and Limits own those figures.

- **ETRM**: *Provisional* (not booked yet), *Ticket in file* (an ETRM ticket was made, with the
  time), *Booked* with the ETRM's deal number once a booking replaces the provisional trade, or
  *Differs* when the ETRM booked it with other fields. *Differs* opens Close the business day,
  where the difference is settled; Trades does not list the differences.
- **Assign**: on a trade the ETRM has not booked, *Assign* sets its trader and book (a book of
  yours). It is a new version of the trade (*assigned by* you, in the audit trail); a later export
  of the same screen trade keeps the assignment. A booked trade's trader and book are changed in
  the ETRM. If the trade's ETRM ticket was made before, the page says to make it again.
- **Decision**: link the trade to the opportunity or the contract's hedge band behind it, or
  clear it. The ETRM does not hold this; Nexus keeps it on every later version of the trade, also
  once booked, and records each change in the audit trail.
- **Same trade twice.** A live trade that looks the same as another of the day (same
  counterparty, side, hub, period, volume and price: for example on the feed and recorded by
  phone) is flagged. *Different trades* records that they are two trades; *Cancel this record*
  cancels the phone or hand record and keeps the other.
- **No trades yet**: the page says so and points to the export files and the phone form.

## 4. The ETRM ticket and the ETRM entry sheet

**ETRM ticket (phone trades).** A phone trade needs no second typing in the ETRM: *Make ETRM
ticket* on its row (or *Make ETRM ticket (N phone trades)* for every phone trade of the day that
has none yet) saves a file in the ETRM's import layout (`etrm.ticket.v1`, see
`docs/integration/ETRM_ERP_IMPORT_CONTRACTS.md`) with our trade id in the external reference
column. Give it to the ETRM's import. The row's *Provisional* then reads *Ticket in file* with
the time (who made it and the file's name on hover), and once the ETRM's bookings are read and
one carries our id, the trade reads *Booked* with the ETRM's deal number. A ticket is made once per trade:
*Make again* is only for a ticket the ETRM did not receive; the new file says the trade is sent
again, and both tickets are in the audit trail. A trade from an exchange file, a cancelled one or
one already booked gets no ticket. Nexus does not book the trade: the ETRM's own controls do.

**ETRM entry sheet.** *ETRM entry sheet (XLSX)* or *(CSV)*: the day's live deals the ETRM has not
booked yet, in the column order, headers and formats of the ETRM's entry template, ready to paste
or load. It is the desk's check that nothing was missed. A phone trade whose ticket was made stays
on the sheet, and says so in the *Source* column so it is not keyed twice: a ticket made is not a
trade booked. A trade leaves the sheet only once the ETRM's own booking replaces it.

## 5. Close the business day: the ETRM's bookings and the close

A captured trade is **provisional** until the ETRM books it (*Provisional* or *Ticket in file* in
the ETRM column on Trades). Book → **Close the business day** has three steps, and a link to
Trades for the trades themselves:

1. **ETRM bookings**: drop the ETRM's bookings export (`etrm.bookings.v1`, see
   `docs/integration/ETRM_ERP_IMPORT_CONTRACTS.md`). Each booking is stored by its id; a later
   read replaces it. The step shows the last read's file, time and count, and how many trades are
   booked. A booking pairs with one trade: our trade id in the ETRM's external reference, else the
   venue's reference. A paired trade is booked.
2. **Open differences**: only the mismatches are listed, of three kinds: *fields differ* (status,
   book, buy/sell, hub, period, volume, price or counterparty), *not booked in the ETRM*, and *in
   the ETRM only*. *Take the ETRM's booking* replaces our trade with the ETRM's (or adds the trade
   the ETRM booked alone); it is recorded with your name in the audit trail. A matching pair
   needs nothing.
3. **Close**: with no open difference the day closes as it is. With open differences it closes
   with a note, and the daily pack names each difference with that note. After the close the
   day's book is the ETRM's bookings; trades the ETRM has not booked stay provisional and are
   named. A day can be closed again (for example after a late correction); the earlier close is
   kept.

## 6. The daily pack

- **Management summary**: P&L for the day, month and year to date; volume traded by hub and
  period; open position by hub and month; limit usage; prices held for the next month.
- **Risk pack**: P&L by trader and hub; exposure per counterparty against its limit and its
  guarantee with the guarantee's expiry; mandate checks (options, tenor, volume); each open
  difference against the ETRM's bookings with the close's note; rows not read; deals not valued.

Download either in English or Chinese, PDF or XLSX, to send by hand. *Send* queues them for
e-mail to the recipient lists an administrator keeps under Settings → Notifications (*Daily
management summary*, *Daily risk pack*; recipients must be registered people allowed to read
every book's limits). *Send on a schedule* sends them by itself on weekdays at the chosen time.
A pack that fails a check (no deals on a trading day, rows not read, the day not closed, prices
simulated, deals not valued) says so in a box at the top. A trading day is a weekday on which at
least one of the desk's exchanges is open, from `reference_data/desk/trading_calendars.toml`:
the exchange holidays, **maintained by hand** from each exchange's published calendar (its source
is named in the file; `checked = false` until someone has compared it). Add the next year before
it starts; for a year the file does not cover, the pack says so.

P&L here is the desk's estimate: each captured deal at the position ladder's price for its hub
and month, (price − deal price) × MWh, the day being the change since the previous close.
Currencies are never added together. The ETRM's P&L is the official figure.

## 7. Changing a file layout (no programming)

The layouts are text files with notes in them:

| File | What it describes |
|---|---|
| `eex_trades.toml` | the EEX trade export |
| `ice_deal_report.toml` | the ICE deal report export |
| `desk_csv.toml` | a generic one-deal-per-row CSV: copy it for a new layout |
| `etrm_entry_sheet.toml` | the ETRM entry sheet's columns, and the ETRM export's reference column |
| `position_kinds.toml` | which deals count as physical or financial (folder `reference_data/desk`) |
| `trading_calendars.toml` | the exchanges' non-trading weekdays (folder `reference_data/desk`) |

The built-in copies ship in `src/eurogas_nexus/reference_data/deal_formats/`. To change one,
copy it into the folder named by `EUROGAS_NEXUS_DEAL_FORMATS_DIR`, keep its file name (for the
sheet) or its `name = "..."` line (for a layout), and edit the copy in a text editor: on the left
the field, on the right the column header(s) in the export. Then check it against a real file:

    python scripts/ops/check_deal_format.py --format ice_deal_report --file export.csv

It lists every row it cannot read and why, and stores nothing. The EEX and ICE layouts are from
public documentation and are **not yet checked against the desk's own files**.
