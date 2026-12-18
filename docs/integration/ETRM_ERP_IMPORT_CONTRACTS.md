# ETRM and ERP import contracts

The files an ETRM, a scheduling system or an ERP sends to Eurogas Nexus, version by version:
which columns each file has, which are required, what makes a row the same row when the file
is sent again, and where the rows land. The contracts are defined in code
(`src/eurogas_nexus/application/import_contracts.py`). This page describes them, and
`GET /api/imports/contracts` lists them.

Two of the contracts are written by another repository, the Eurogas ETRM: `etrm.bookings.v1`
and `etrm.market_access.v1`. Each has a machine-readable file and an invented sample in
`contracts/` (`contracts/etrm.bookings.v1.json`, `contracts/etrm.market_access.v1.json` and
`contracts/<id>.sample.csv`). They are generated from the code with
`python scripts/ci/generate_contract_files.py`, and the Eurogas ETRM pins a copy and tests its
producer against it; `tests/contract/test_shared_file_contracts.py` fails when either side
drifts.

Eurogas Nexus is a decision-support layer. Importing a deal or a booking records a trade the
ETRM already booked. Importing a nomination status records what the scheduler or the TSO already
confirmed. Importing an invoice records a reference the ERP already holds. Nothing is booked,
nominated, posted or paid from here, and the ETRM and the ERP stay the books of record. One file
goes the other way: the pre-filled ETRM ticket for a phone trade (`etrm.ticket.v1`, see
[the export contract](#export-contract-etrmticketv1-a-pre-filled-etrm-ticket-for-phone-trades)
below), which the ETRM's own controls book or not.

## How a file is checked and stored

| Step | What happens |
|---|---|
| Format | CSV, UTF-8 (a byte-order mark is accepted), one header row, comma-separated. Column names are case-insensitive. Extra columns are ignored, and blank lines are skipped. |
| Whole-file checks | The file is refused as a whole (`column_missing`, `column_forbidden`, `file_empty`, `file_too_large`) when a required column is missing, when it carries bank details or tax or government identifiers (`iban`, `bic`, `swift`, `bank_account`, `account_number`, `routing_number`, `sort_code`, `vat_id`, `vat_number`, `tax_id`, `tax_number`, `ein`, `national_id`, `passport`), or when it holds more than 200,000 rows. |
| Row checks | Every row is checked on its own. A refused row is reported with its line number (the header is line 1), a reason code and a message. A row whose key repeats an earlier row in the same file is refused as `duplicate_key`. |
| Refused rows | By default (`reject_file`), one refused row refuses the file and nothing is stored. With `skip_rows` the accepted rows are stored and the refused ones reported. |
| Re-import | Rows are keyed by the source's own id. A row equal to what is stored is counted `unchanged` and not written, so sending the same file twice changes nothing and publishes no event. |
| Report | `rows`, `accepted`, `refused` (line, reason code, message, key), `created`, `updated`, `unchanged`, `removed`, the file's SHA-256, `file_refused` and `committed`. |

How to send a file:

- **Check it (no write).** Send it with
  `POST /api/imports/{contract_id}/validate?system=<system>[&on_error=skip_rows]` and a
  `text/csv` body of up to 8 MB. This needs an analyst role or above. The answer is the
  report: what storing the file would create, update, leave unchanged or remove.
- **Store it (operator).** Run
  `python scripts/ops/import_contract_file.py --contract <id> --system <system> --file <path>`.
  Without `--commit` this is a dry run. With `--commit` the rows are stored and the import is
  audited (`data.import`). Add `--skip-bad-rows` to store the accepted rows when some are
  refused, and `--list` to print the contracts.
- **The sending system** (`--system`, `system=`) names where the file came from, for example
  `Endur` or `SAP`. It becomes part of the key of deals and ERP references, so two systems
  never overwrite each other's rows.

Integration middleware (MuleSoft, Boomi, an in-house job) checks a file with the validate
call and drops it where the operator's scheduled job runs the script. Use a service identity
key with the least role it needs (see [ERP_ETRM_INTEGRATION.md](ERP_ETRM_INTEGRATION.md)).

## Contracts

A contract's id ends in its version (`.v1`). A change that would make an accepted file mean
something else, or refuse a file that was accepted, becomes a new version, and the old version
stays accepted for a deprecation period announced in the release notes. Optional columns may be
added within a version.

### `etrm.deals.v1`: gas trades

Lands in the books, as the trades that positions, P&L and risk read. The key is
(system, `trade_id`). A re-sent deal replaces its earlier version, and a deal whose `status` is
`CANCELLED`, `CANCELED`, `DELETED` or `VOID` is removed. The checks are those of the existing
importer (`ingestion/etrm_trades.py`).

| Column | Required | Content |
|---|---|---|
| `trade_id` | yes | The ETRM's deal number |
| `book_id` | yes | Book the deal is in. It must exist here (`book_unknown`) |
| `hub` | yes | Delivery hub (TTF, THE, NBP, PEG, PSV, ZTP...) (`market_unknown`) |
| `side` | yes | `BUY` or `SELL` (`B`, `S`) (`side_invalid`) |
| `delivery_start`, `delivery_end` | yes | First and last gas day, `YYYY-MM-DD`, inclusive (`date_invalid`, `period_reversed`) |
| `quantity` | yes | Positive. The sign is the side (`quantity_not_positive`) |
| `quantity_unit` | yes | `MWh` (total), `MWh/d`, `MW`, `th/d` |
| `price`, `price_unit` | yes | The price and its quote (`EUR/MWh`, `GBp/th`), in the hub's currency |
| `trade_time` | no | ISO 8601. Defaults to the start of delivery |
| `status` | no | See above |
| `counterparty` | no | The counterparty's short name |

### `etrm.bookings.v1`: the ETRM's bookings of the desk's trades

The ETRM is the sole record of the desk's trades (D44 in [DECISIONS.md](../DECISIONS.md)).
Nexus keeps a provisional copy of each trade (from the venues' files and from a trade entered
once by hand) so it can work during the day; this file is how the ETRM's bookings come back.
It is the one input for them: the desk drops the export on **Close the business day** (step
"ETRM bookings", `POST /api/desk/deals/etrm-bookings`, which reads the file with `skip_rows`:
rows in books the person does not hold are refused per row, the others stored), or the operator
stores it with the script. Every booking is stored in `etrm_bookings`, not only the file's name.
The key is (system, `booking_id`). A re-sent booking replaces its earlier values (the time it was
last read and the file are noted even when nothing changed). A booking whose `status` is
`CANCELLED`, `CANCELED`, `DELETED` or `VOID` is kept and marked cancelled. Values are read with
the deal-capture rules: exact decimals, the hub's own units, the product label from the dates.

After each read, and after every trade captured, the trades of the days concerned are matched
one to one with the bookings:

1. a trade taken from a booking earlier stays with that booking;
2. the booking's `external_reference` is the Nexus trade id (the deal key shown on Trades,
   for example `ICE:9100001` or `BROKER:B-2611-01`), compared without regard to case;
3. else the booking's `venue_reference` is the trade's venue trade id (and the `venue`, when the
   booking names one).

There is no pairing by terms. A matched trade is **booked**, with the ETRM's deal number and when
it was booked; every other trade stays **provisional**. Only what does not match is an open
difference: a matched pair whose status, book, side, hub, delivery period, volume (MWh) or price
(per MWh) differs; a live trade the ETRM has not booked; a live booking with no trade here. A
person takes the ETRM's booking for a difference, and the ETRM's values win. Nothing is written
to the ETRM.

| Column | Required | Content |
|---|---|---|
| `booking_id` | yes | The ETRM's deal number (at most 64 characters) |
| `book_id` | yes | Book the trade is booked in. It must exist here and be one of the sender's books (`book_unknown`) |
| `hub` | yes | Delivery hub (TTF, THE, NBP, PEG, PSV, ZTP...) (`hub_unknown`) |
| `side` | yes | `BUY` or `SELL` (`B`, `S`) (`side_invalid`) |
| `delivery_start`, `delivery_end` | yes | First and last gas day, `YYYY-MM-DD`, inclusive (`date_invalid`, `period_reversed`) |
| `quantity`, `quantity_unit` | yes | Positive quantity in `MWh` (total), `MWh/d`, `MW` or `th/d` (`unit_unknown`, `volume_not_positive`) |
| `price`, `price_unit` | yes | The price and its quote (`EUR/MWh`, `GBp/th`), in the hub's currency (`price_unit_invalid`) |
| `trade_date` | no | `YYYY-MM-DD`. One of `trade_date` and `trade_time` is needed (`value_missing`) |
| `trade_time` | no | When the trade was struck, ISO 8601 (UTC unless an offset is given) |
| `external_reference` | no | The Nexus trade id the ETRM carries in its external reference field. The firm's ETRM owner decides which field carries it; until one does, the venue's reference matches |
| `venue`, `venue_reference` | no | The venue (ICE, EEX, BROKER...) and its own trade id |
| `trader`, `counterparty` | no | As the ETRM names them |
| `status` | no | See above |
| `booked_at` | no | When the ETRM booked it, ISO 8601. Default: when Nexus first read the booking |

### `etrm.physical_positions.v1`: the physical schedule per gas day

Lands in `gas_day_schedule_lines`, which the gas-day view and the hub balance read. These are
the lines that no trade or contract row carries: storage injections and withdrawals, customer
offtake, imports and exports on held capacity. The key is `line_id`, which must be unique
across the systems that send it. Financial positions are not imported. They are derived from
the deals, so the platform holds one truth for them.

| Column | Required | Content |
|---|---|---|
| `line_id` | yes | The scheduling system's line id |
| `gas_day` | yes | `YYYY-MM-DD` |
| `hub` | yes | The hub the line balances at |
| `direction` | yes | `in` (gas the firm takes at the hub) or `out` (gas it delivers) |
| `kind` | yes | `in`: `supply`, `upstream`, `lng_send_out`, `storage_withdrawal`, `import`, `purchase`. `out`: `sale`, `customer_offtake`, `storage_injection`, `export` (`kind_unknown`, `kind_direction_mismatch`) |
| `label` | yes | Facility, customer, point or capacity, as the desk names it |
| `quantity_mwh` | yes | MWh for the gas day, zero or more (`quantity_negative`) |
| `book_id`, `point`, `counterparty`, `contract_id` | no | As named in the ETRM |

### `etrm.nominations.v1`: nomination statuses

Lands in `gas_day_nomination_events`, which is append-only. The gas-day checklist reads the
newest status of each step, and a row is labelled `origin` `import` and recorded by
`import:<system>`. The key is a digest of (system, gas day, line, step, status, recorded time,
quantity), so the same status sent again is recorded once. Recording a status sends nothing to
a TSO.

| Column | Required | Content |
|---|---|---|
| `gas_day` | yes | `YYYY-MM-DD` |
| `line_ref` | yes | `contract:<id>`, `schedule:<line_id>`, `lng:<slot_id>`, `trade:<id>` (the ETRM deal number) or `counterparty:<name>` (a nomination netted per counterparty) (`line_ref_invalid`) |
| `hub` | yes | The line's hub |
| `step` | yes | `nomination`, `renomination`, `lng_unloading`, `lng_send_out`, `lng_inventory`, or `trade_confirmation` (the counterparty's confirmation of a deal, on its `trade:` line) (`step_unknown`) |
| `status` | yes | `to_send`, `sent`, `confirmed`, `renominated`, `mismatch_queried`, `done` (`status_unknown`) |
| `recorded_at` | yes | When it was recorded, ISO 8601, not later than now (`time_in_future`) |
| `quantity_mwh`, `book_id`, `agent`, `note` | no | The note holds at most 500 characters |
| `counterparty`, `direction`, `point`, `shipper_code`, `counterparty_shipper_code`, `counterparty_quantity_mwh` | no | SCHED-1's matching fields: whom the line is nominated against, `in` or `out` (`direction_invalid`), the interconnection point (blank for the hub's virtual trading point), the firm's and the counterparty's shipper codes, and the counterparty's own nominated MWh as the TSO's matching reports it (zero or more, `quantity_negative`) |

The SCHED-1 columns are optional within v1 (added 2026-11-25): a file without them is read as
before and keeps its event ids, because they enter the key only when given. With them, the
gas day's reconciliation (`GET /api/desk/gas-day/{gas_day}/reconciliation`) can tell a
counterparty, direction or shipper-code break from a quantity gap, and a lesser-rule cut from
a TSO's mismatch. The TSO's answer is a `confirmed` (matched; `quantity_mwh` is the matched
quantity) or `mismatch_queried` row for the same line and gas day.

### `etrm.cargo_schedule.v1`: the firm's LNG cargoes

Lands in `lng_cargoes`. A new or changed cargo of a book publishes `cargo.changed`, so the
cargo plan and each role's prompts follow (LNG-2). The key is `cargo_id`. A blank cell keeps
the stored value, so a file never takes a cargo out of its book by leaving `book_id` empty. The
checks are those of the existing importer (`ingestion/lng_positions.py`). Positions and tracks
come from the vessel feed, not from this contract.

| Column | Required | Content |
|---|---|---|
| `cargo_id`, `vessel_name`, `status`, `load_port` | yes | `status`: `loading`, `laden`, `discharging`, `delivered`, `ballast` (`status_invalid`) |
| `eta`, `eta_basis`, `eta_confidence` | no | ISO 8601. The basis is one of `master_notice`, `ais_declared`, `feed_estimate`, `schedule`, `manual`. The confidence is `high`, `medium` or `low` |
| `vessel_imo`, `load_country`, `departed_at`, `destination_terminal`, `destination_country`, `volume_m3`, `energy_gwh`, `book_id` | no | `book_id` must exist here |
| `laytime_hours`, `demurrage_rate_per_day`, `demurrage_currency`, `demurrage_terms` | no | LNG-4, optional within v1. The laytime and demurrage as the charter or Confirmation Notice states them, into `lng_voyage_terms`. The rate stays in its own currency (ISO 4217, `currency_invalid`; required with a rate, `value_required`) and is converted when read, at the reader's FX choice (ECB by default). `laytime_hours` 0 to 720, the rate 0 to 10m (`number_invalid`), the terms at most 256 characters (`value_too_long`) |

### `etrm.capacity_bookings.v1`: capacity the firm holds (TAR-2)

Lands in `capacity_bookings` (migration 0088, ADR Decision 38). The key is the sending system
and `booking_id`. A booking's contracted cost prices what it covers before any public tariff:
in route pricing, contract costs, the capacity optimiser, LNG-3 and `GET /api/capacity/cost`.
A row with `status` `RELEASED`, `CANCELLED`, `CANCELED` or `VOID` ends the booking: it is
stamped released and stays readable as of the instants it was held. A booking without a price
is held, and the cost it covers is then not given (never zero). Nothing is booked, bid or
released at a TSO or terminal from here.

| Column | Required | Content |
|---|---|---|
| `booking_id`, `kind`, `facility`, `first_gas_day`, `last_gas_day`, `quantity`, `quantity_unit`, `acquired_via` | yes | `kind`: `entry`, `exit`, `lng_slot`, `regas`, `send_out`, `storage` (`kind_unknown`). `facility`: the ENTSOG point key, terminal id or storage id as the registers name it. `quantity_unit`: `MWh/d`, `kWh/h`, `kWh/d`, `MWh` or `slot` (only, and always, for `lng_slot`: `unit_unknown`). `acquired_via`: `auction`, `long_term`, `allocation`, `secondary`, `fcfs`, `bilateral` (`acquired_via_unknown`). The last day is inclusive (`period_reversed`); the quantity is positive (`quantity_not_positive`) |
| `price`, `price_unit`, `currency` | no | The contracted price in a tariff unit (`EUR/(kWh/h)/y`, `p/kWh/d`, `EUR/MWh`, ...) or `<CCY>/slot` for slots; the currency defaults to the unit's |
| `operator`, `facility_name`, `product`, `firmness`, `book_id`, `counterparty`, `status` | no | `firmness` `FIRM` (default) or `INTERRUPTIBLE` (`firmness_invalid`); a blank `book_id` holds the capacity at firm level |

### `etrm.credit_lines.v1` and `etrm.trader_mandates.v1`: credit lines and mandates

Risk keeps credit lines and trader mandates in the ETRM. These two imports are the only way
either changes in Eurogas Nexus: nobody edits a line or a mandate in the product, the
administrator included (owner decision of 4 Dec 2026). They land in
`credit_lines` and `trader_mandates`, which credit exposure, mandate use and their breach
alerts read. The key is `counterparty_id` or `mandate_id` alone, the same id on every import,
so a line keeps its history whichever system sends it.

Each row that changes something is a governed write: it is audited as
`risk.credit_line.import` or `risk.mandate.import` with each changed field before and after,
it is set by `import:<system>`, and it makes an opportunity evaluation due. If its audit row
cannot be written, nothing in the file is stored. A column the file leaves out keeps what is
stored, so an extract without `contract_ids` does not unlink a line's contracts. A blank cell
clears the field, or sets its default (`collateral_amount` 0, `receivable_days` 50,
`physical_allowed` and `financial_allowed` true). A row with `status` `CLOSED`, `ENDED` or
`VOID` removes the line or the mandate, audited with every field it held. Lists are separated
by `;`. The limits pages show when the last import changed one
(`data.last_import_at_utc` on `GET /api/portfolio/credit-exposure` and
`GET /api/portfolio/mandate-usage`).

`etrm.credit_lines.v1`:

| Column | Required | Content |
|---|---|---|
| `counterparty_id`, `name`, `limit_amount`, `currency` | yes | The counterparty's id (the ERP mapping's `counterparty_id` where there is one), its name, the approved line (zero or more, `number_invalid`) and its ISO 4217 currency |
| `aliases`, `contract_ids` | no | Other spellings of the name the ETRM's trades carry (at most 20); the supply contracts facing the counterparty, as Eurogas Nexus names them (at most 500) |
| `legal_entity`, `collateral_amount`, `guarantee_amount`, `guarantee_expiry`, `rating`, `receivable_days`, `valid_until`, `status` | no | `guarantee_amount` is kept exact, in the line's currency; `receivable_days` is a whole number from 0 to 120 |

`etrm.trader_mandates.v1`:

| Column | Required | Content |
|---|---|---|
| `mandate_id`, `trader`, `display_name` | yes | `trader` is the trader's sign-in name or the account label their trades carry |
| `book_ids`, `hubs`, `instruments` | no | Books must exist here (`book_unknown`); hubs are checked as gas hubs; instruments are `physical`, `future`, `forward`, `swap`, `option` (`instrument_unknown`). Blank means every book, any hub, any instrument |
| `max_net_mwh_per_month`, `max_tenor_months`, `physical_allowed`, `financial_allowed`, `min_hedge_ratio_pct`, `max_hedge_ratio_pct`, `valid_until`, `status` | no | The volume is more than zero; the tenor is a whole number of months from 0 to 120; the hedge band is a percentage from 0 to 200, floor not above ceiling (`hedge_band_inverted`) |

### `etrm.market_access.v1`: where the organisation may act (WB-12)

Lands in `erp_references` under the kind `access` (no table of its own). The key is the sending
system and `access_id`. The ETRM is the record of the list: where the organisation is registered
as a shipper, a terminal user, a storage customer, a hub trader or a platform member, and which
counterparties it has onboarded. Until the organisation's ETRM holds it, the list is kept, checked
and exported by the Eurogas ETRM project (`eurogas_etrm.access`), in these columns. Core keeps a
read copy only: `GET /api/settings/market-access` and Settings show it, and nothing edits it.

The whole-book plan (`application/whole_book_run.py`) trades only at the hubs, books new capacity
only with the TSOs (every operator of the crossing) and takes offers only at the terminals whose
access is in force on the gas day. A kind with no row at all is not limited, and the plan says
so. What the firm already holds (a booking, a slot, a contract) is planned whatever the list
says. `storage`, `platform` and `counterparty` rows are kept and shown; the plan does not draw on
them yet. A key never leaves the list: an access that is over is sent with `status` `ended`.

| Column | Required | Content |
|---|---|---|
| `access_id`, `kind`, `party`, `status` | yes | `access_id`: 3 to 64 of `A-Z`, `0-9`, `_`, `.`, `-` (`key_invalid`). `kind`: `tso`, `terminal`, `storage`, `hub`, `platform`, `counterparty` (`kind_invalid`). `party`: a hub's code for a hub (`party_invalid`), else the name the organisation uses. `status`: `active`, `pending`, `suspended`, `ended` (`status_invalid`) |
| `valid_from`, `valid_to` | no | First and last gas day in force, `YYYY-MM-DD`; blank is open (`date_invalid`, `dates_reversed`) |
| `party_name`, `reference` | no | `party_name`: the operator or terminal as this platform names it, where `party` differs. The plan looks a TSO up by either name, and Settings marks a name the shipped network does not use. `reference`: a shipper code or membership number, never a sign-in |

A file with a column that could carry a sign-in secret (a password, token, key or certificate) is
refused whole (`column_forbidden`), as for bank details.

### `bank.fx_rates.v1` and `bank.interest_rates.v1`: the firm's own bank (TAR-2)

The firm's clearing or account bank's FX and interest rates, from the bank's own export or typed
by hand. The sending system (`--system`) is the institution's key in the organisation setting
`financial_institutions` (administrators, audited; no credential is accepted there), and the
rows land in `fx_observations` and `interest_rate_observations` with source `BANK:<key>`. They
are the `contracted_bank` tier of the source-precedence resolver, used before a licensed
fixing (WM/Reuters, BFIX) and the ECB unless the firm sets another order; rows of a key that is
not configured are stored but not used. A re-sent rate replaces the earlier one. One bank can
also be read live, Société Générale (next section); every other bank comes in by file.

| Contract | Column | Required | Content |
|---|---|---|---|
| `bank.fx_rates.v1` | `base_currency`, `quote_currency`, `rate`, `value_date` | yes | ISO 4217 codes (`pair_invalid` when the same); `rate` positive, quote currency per unit of base; `value_date` YYYY-MM-DD |
| | `rate_type`, `published_at`, `rate_id` | no | `mid` (default), `buy` or `sell` (`rate_type_unknown`); when the bank published it (default: the end of the value date); the bank's own reference |
| `bank.interest_rates.v1` | `rate_id`, `currency`, `rate_pct`, `value_date` | yes | The bank's name for the rate, up to 9 characters (`EUR-ON`, `USD-1M`); percent a year, -5 to 50 |
| | `day_count` | no | `ACT/360` (default) or `ACT/365F` |

#### Société Générale over its API (`src-bank-socgen`, TAR-2)

For the institution key `SOCGEN` the rates can be fetched from the bank's API instead of a
file (`ingestion/connectors/socgen.py`, written by `application/bank_feeds.py`). The fetched
records are mapped to the columns above and stored through these same two contracts with the
system `SOCGEN`, so they are the same `BANK:SOCGEN` rows a file makes: the same keys, row checks
and refusal codes, `source_reference` (`import:bank.fx_rates.v1:socgen:api-...`) and audit
event, and the resolver's order is unchanged (the contracted bank, then a published reference,
then the ECB). With `reject_file` (the default) one refused row stores nothing of that feed.

It fetches only when all three of these hold; otherwise it makes no network call and reports
"not connected" with the reason (`institution_not_configured`, `access_not_api`,
`agreement_not_recorded`, `endpoint_not_configured`, `endpoint_config_invalid`,
`credential_missing`):

| What | Where |
|---|---|
| `SOCGEN` with `"access": "api"` and `"agreement_recorded": true` (the firm's own agreement with the bank) | organisation setting `financial_institutions` |
| The endpoint configuration: base URL, auth scheme (`oauth2_client_credentials` with token URL and client id, or `api_key` with its header), the FX and interest-rate paths and query parameters, and the field mapping | a JSON file outside the repository named by `EUROGAS_NEXUS_SOCGEN_API_CONFIG_FILE` (a secret in it is refused) |
| The firm's own secret (the OAuth client secret or the API key) | `EUROGAS_NEXUS_SOCGEN_API_SECRET`, the file named by `EUROGAS_NEXUS_SOCGEN_API_SECRET_FILE`, or the encrypted credential store (provider `SOCGEN`) |

The mapping names, for each contract column, the response field that holds it (a dotted path),
the list of records in the response, bank values to translate (`{"rate_type": {"MID":
"mid"}}`), a scale for a rate the bank sends as a fraction (`{"rate_pct": 100}`) and, for FX,
the local time and time zone the bank publishes its fixing at, used as `published_at` when a
record carries none. Only `https` addresses are taken, redirects are not followed, and an error
names the HTTP status, never the response text or the secret. A feed whose newest value date is
older than the institution's `max_age_days` is reported `stale` (the resolver then skips the
bank tier, as for a stale file).

`python scripts/ops/fetch_bank_rates.py --institution SOCGEN --status` shows the connection
state without a network call; without `--commit` a run is a dry run. The data-ops scheduler
runs it once a business day (18:30 Paris) only after an administrator enables `src-bank-socgen`;
it is off by default, and a run that is not connected is recorded as a `CONFIGURATION` refusal,
not retried.

Nothing in this build is known about Société Générale's real API. The base URL, token URL, auth
scheme, client authentication (basic or in the body), scope, paths, query parameters, field
names, rate-type values, whether interest rates come as a percent or a fraction, the day-count
names, the publication time and whether a client certificate (mutual TLS) is required are all
to be confirmed with the bank and set in the configuration file.

### `erp.counterparties.v1`: counterparties

Lands in `erp_references` (kind `counterparty`). It is a reference that lets a trade, a credit
line or an invoice be matched to the ERP's own number. The key is (system, `erp_id`).

| Column | Required | Content |
|---|---|---|
| `erp_id` | yes | The ERP's business partner, customer or vendor number |
| `name` | yes | Legal name |
| `counterparty_id` | no | This platform's counterparty id (credit lines), when mapped |
| `legal_entity` | no | The firm's company code facing it |
| `country` | no | ISO 3166 alpha-2 (`country_invalid`) |
| `currency` | no | ISO 4217 (`currency_invalid`) |
| `payment_terms_days` | no | A whole number of days |
| `blocked` | no | `true`/`false` (`x` reads as true) |

### `erp.invoices.v1`: invoice references

Lands in `erp_references` (kind `invoice`). The key is (system, `invoice_id`). The
counterparty must already be known from the same system's counterparty file
(`counterparty_unknown`), so send counterparties first.

| Column | Required | Content |
|---|---|---|
| `invoice_id` | yes | The ERP's document number |
| `counterparty_erp_id` | yes | The counterparty's `erp_id` |
| `direction` | yes | `receivable` or `payable` |
| `issue_date`, `due_date` | yes | `YYYY-MM-DD`. The due date is not before the issue date (`period_reversed`) |
| `amount`, `currency` | yes | Gross amount, positive (`amount_not_positive`), and its ISO 4217 code |
| `trade_ref` | no | The deal, contract or cargo invoiced, as the ETRM names it |
| `status` | no | `open` (default), `partially_paid`, `paid`, `cancelled` |
| `paid_amount` | no | Between 0 and the amount |
| `period_start`, `period_end`, `legal_entity` | no | Delivery period invoiced, and company code |

## Export contract `etrm.ticket.v1`: a pre-filled ETRM ticket for phone trades

A phone trade is recorded once in Nexus (Book → Trades, *Record a phone trade*;
`POST /api/desk/deals/manual` with `source` `phone`), with the fields the ETRM books a trade with
and the call's reference. It is provisional. *Make ETRM ticket* (`POST
/api/desk/deals/etrm-ticket`) writes it, with any other phone trades chosen, as one ticket in
this layout for the ETRM's trade import (D44 in [DECISIONS.md](../DECISIONS.md)).
The ETRM's own controls decide whether each row is booked. Nexus never edits, cancels or deletes
a booking in the ETRM.

- **Our trade id travels in `external_reference`.** Whoever runs the ETRM maps this column to
  the field the ETRM keeps as the external (third-party) reference. The ETRM's bookings export
  then carries it back in `etrm.bookings.v1` `external_reference`, and the booking replaces the
  provisional trade one to one (rule 2 above). Until a booking pairs, the trade shows *Ticket
  made* with the time; once it pairs, it is booked.
- **Which trades.** Only a live phone trade the ETRM has not booked
  (`409 ticket_trade_not_eligible` otherwise, with each trade's reason: `not_a_phone_trade`,
  `cancelled` or `booked`). Each trade is ticketed once: a second ticket needs `again`
  (`409 ticket_already_made` without it, naming when, by whom and the file of the first) and
  its rows say `resent` `YES`, so the ETRM's owner can avoid booking a trade twice.
- **What is recorded.** Each trade keeps its last ticket (id, when, by whom, the file's name)
  and how many were made, and the audit trail has one row per trade with the file's name and
  SHA-256 digest. The ticket's content is not stored: the trade and the audit say what it held.
  A correction of the trade after its ticket keeps that record; if the ETRM booked the earlier
  terms, the difference shows on Close the business day and the ETRM's booking wins.
- **File now, connection later.** The ticket is written by a writer behind one small interface
  (`TicketWriter` in `src/eurogas_nexus/application/etrm_ticket.py`). Today it is a file the
  desk downloads and the ETRM imports. Where the firm provides the ETRM's own import interface,
  a connection writer takes its place (`ticket_writer()` says where it plugs in); the contract,
  the checks, the record on each trade and the audit stay the same.
- **Format.** CSV, UTF-8 without a byte-order mark, one header row, comma-separated, CRLF line
  ends, decimals with a point and no grouping, dates `YYYY-MM-DD`, times ISO 8601 in UTC. A
  text cell that a spreadsheet would run as a formula starts with a single quote. The file is
  named `etrm-ticket-<UTC time>-<first 8 of the ticket id>.csv`. `GET /api/desk/deals/formats`
  lists the contract as `ticket_contract`.

| Column | Always filled | Content |
|---|---|---|
| `ticket_id` | yes | The ticket the row was made in: one file, one id |
| `external_reference` | yes | Our trade id, the deal key on Trades (for example `OTC:P-1A2B3C4D5E`), for the ETRM's external reference field |
| `resent` | yes | `YES` when a ticket for this trade was made before and this one was made again on purpose; else `NO` |
| `source` | yes | `PHONE` |
| `book_id` | yes | Book (portfolio) the trade belongs in |
| `trade_date` | yes | Trade date, `YYYY-MM-DD` |
| `trade_time` | yes | When the trade was struck, ISO 8601 in UTC (`2026-11-26T09:41:00Z`); when the trader typed none, the time it was recorded |
| `trader` | yes | The trader who did the trade (the person recording it when none is named) |
| `counterparty` | yes | Counterparty short name as typed |
| `side` | yes | `BUY` or `SELL`, from the desk's side |
| `hub` | yes | Delivery hub (TTF, THE, NBP, PEG, PSV, ZTP...) |
| `product` | yes | The delivery period as the desk names it (`Dec-26`, `Q1-27`, `Cal-27`, `WD`...) |
| `delivery_start`, `delivery_end` | yes | First and last gas day, `YYYY-MM-DD`, inclusive |
| `quantity`, `quantity_unit` | yes | Positive quantity as traded, in `MW`, `MWh/d`, `th/d` or `MWh` (total) |
| `total_mwh` | yes | The quantity over the whole period in MWh: a check figure |
| `price`, `price_unit`, `currency` | yes | The price as traded, its quote (`EUR/MWh`, `GBp/th`) and the ISO currency |
| `instrument` | yes | `forward`, `spot`, `future`, `swap` or `option` |
| `physical` | yes | `YES` for physical delivery, `NO` for financial |
| `venue` | no | `OTC` for a bilateral trade, or the broker |
| `call_reference` | no | The call's reference as the trader typed it (a recorder id, a line and time) |

## Mapping from common systems

These contracts are vendor-neutral, and no vendor-specific connector is supplied (the one bank
connector above, for Société Générale, writes through the bank contracts). An ETRM or
ERP extract is mapped to them in the system's own reporting layer or in the middleware. The
notes below describe the kind of fields such systems typically hold, as general industry
knowledge. Field names, tables and extract tools differ by product version and by each firm's
configuration, so confirm every mapping with the system's administrator.

| Contract | Typically supplied by | Fields such systems typically hold |
|---|---|---|
| `etrm.deals.v1` | Allegro, Endur (Openlink), RightAngle and other ETRMs (several of these are now ION products) | A deal or trade number, trade date and time, internal portfolio or book, counterparty, buy/sell, delivery location or pipeline point, start and end dates, volume with its unit and frequency, fixed price or price index with its currency and unit, and a deal status (validated, amended, cancelled). A position is often extracted per deal leg, and a firm with legs maps each leg to one row with its own `trade_id` |
| `etrm.bookings.v1` | the ETRM's own trade or deal report, run at the close or during the day | The same deal fields as above, with the field the firm uses for an external or third-party reference (where the Nexus trade id is keyed) and the exchange or broker trade id. A firm with deal legs maps each leg to one row with its own `booking_id` |
| `etrm.physical_positions.v1` | the ETRM's scheduling or logistics module, or a separate scheduling system | Daily scheduled quantities per location and path, storage injection and withdrawal by facility, and customer offtake. These are often held as nominations or schedules per gas day |
| `etrm.nominations.v1` | the ETRM's scheduling module or the nominations agent's confirmations | Nomination and renomination quantities per gas day and point, with a status that moves from submitted to confirmed or matched, and confirmation times. TSO confirmations follow the Edig@s message flow, which the scheduler typically records |
| `etrm.cargo_schedule.v1` | the ETRM's LNG or shipping module | A cargo or voyage id, vessel, load port, laycan or loading window, discharge terminal, ETA, and volume (m3) or energy |
| `etrm.capacity_bookings.v1` | the ETRM's transport or capacity module, or a download from the booking platform (PRISMA, a terminal's portal) | A capacity contract or booking number, point or terminal, direction, product, period, booked quantity (often kWh/h), auction premium or contracted price, and the platform it was bought on |
| `etrm.market_access.v1` | the ETRM's master data, or the export of the Eurogas ETRM project's access list | A shipper registration per TSO, a terminal or storage user agreement, hub and platform memberships, and onboarded counterparties, each with a status and dates |
| `bank.fx_rates.v1`, `bank.interest_rates.v1` | the bank's own rate export or the treasury system | A currency pair or rate name, value date, rate and its type (mid, buy, sell), and the bank's reference |
| `erp.counterparties.v1` | SAP S/4HANA or ECC, and other ERPs | A business partner or customer/vendor number, legal name, country, company code, payment terms and a posting or payment block flag. Bank details and tax numbers are also held there, and they are deliberately not taken |
| `erp.invoices.v1` | SAP S/4HANA or ECC (accounts receivable and payable), and other ERPs | Document number, company code, customer or vendor number, document and due dates, gross amount and currency, clearing status, and a reference or assignment field that often carries the ETRM's deal number |

## Errors

Whole-file refusals answer 422 on the validate call, and print `Refused: [code] message` from
the script with exit status 2. An unknown contract answers 404 `contract_unknown`. A file larger
than 8 MB answers 413 `file_too_large` over HTTP. Send larger extracts through the script, which
takes up to 64 MB. Row-level refusals are part of the report: the validate call answers 200,
and the script prints each refusal, exits 2 when the file is refused, and exits 0 when the
rows were skipped as asked.
