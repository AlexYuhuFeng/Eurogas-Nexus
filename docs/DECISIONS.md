# Decisions

Owner and architecture decisions code cannot express; "D<n>" is the number code comments cite.
`AGENTS.md` wins over a line here. A changed decision is replaced with its date, never silently.

## Product boundary

- Decision support for European gas desks: not an ETRM, execution venue, order router, nomination
  or settlement system, and no legal advice (D11; AGENTS rule 8, 2026-11-27).
- The product keeps a copy of the desk's deals, hedges and nominations it is told about (a deal
  stays provisional until the ETRM books it, D44) and may pre-fill an order in the firm's own
  execution tool; a trader confirms every order there and the product never sends an order,
  nomination, tender or settlement itself (D29, AGENTS rule 8).
- The ETRM is the sole record of trades: the product keeps provisional copies from the venues'
  trade feeds and from a phone trade recorded once, and books a trader-confirmed, already-executed
  trade in the ETRM through the ETRM's own import interface as a new booking pending the ETRM's
  validation (front office captures, middle office validates there), idempotent and audited; the
  ETRM's bookings replace the provisional trades at the close and win on any difference, and it
  never amends, cancels or deletes an ETRM booking (D44, owner, 2026-12-18; replaces the
  pre-fill-only rule of 2026-12-04: booking an executed trade is not execution).
- Material decisions stay with a person; no screen implies a submission.
- AI never produces a number a decision rests on, explains only figures it was given, and never
  sits in the flow when a person commits a trade, nomination, limit, approval or access grant.
- Calculations, constraints and event responses are deterministic; agent planning is allowed only
  for novel investigations on a frozen snapshot (2026-11-25).
- Every result lists its inputs and sources; a missing input is named, never filled; unknown is
  not zero; margin, cash, NPV, collateral and realised P&L stay separate.
- Optimisation lists ranked complete options with their consequences and full cost, never a single
  answer; a terminal's berth access rule is a hard constraint (D36, D37, 2026-11-25).
- The whole book is planned as one network; the options are the complete plan at each level of
  new commitment (what the book holds, plus hub trades, plus new capacity, plus both), ranked. A
  firm delivery with no recorded penalty is served first and never priced (2026-12-10).
- Every changed input of the book (a price, an outage, a contract, a cargo, capacity, a tariff, a
  line of the gas days) re-plans the whole book, once per batch of changes, with no model call. A
  new plan is kept and the trader told once; nothing is traded or booked (2026-12-10).
- Storage the firm holds is a choice of every whole-book plan, not a new commitment: the run sets
  its injections and withdrawals from the recorded stock level. Stock left at the end is worth the
  hub's price for the first gas day after the plan; with no such price the stock is left as it is.
  A facility with no stock level recorded is named and not planned (2026-12-10).
- A tender's daily swing is a choice of every whole-book plan: the take moves between the least
  and the most the contract allows, never below the share it obliges the firm to lift, and only
  when moving it pays. Its cost is the contract's own formula plus entry cost; a day-ahead index
  not published yet is read as the middle of that hub's bid and ask for the gas day, said so.
  Other contracts' tolerances are operational and are not a choice (2026-12-10).
- The whole book is planned over the two weeks of gas days ahead, the window the desk reads
  outages over. Today and tomorrow have a schedule and a price of their own; a later gas day is
  planned from what is recorded for it, at a wider product's price where it has none (next
  line), said so, and its hub trades are the ones the desk has still to make (2026-12-10).
- A gas day the plan trades is priced as a desk trades it: its own quote, else the narrowest
  weekend or balance-of-month strip held that delivers it at the strip's one price, else its
  calendar month (a month in delivery at its last close); each step names which. Marks, P&L and
  risk still read the period they value (owner, 2026-12-13; was the month's price).
- Ending a contract early is valued beside the whole-book plan and never made a step of it: it
  cannot be taken back and rests on prices beyond the plan. A contract states its notice and its
  fee (a lump sum, an amount per MWh not taken); the run plans the book without it from the gas
  day the notice runs out, adds the rest of the term at the hub's month prices and takes off the
  fee. A contract with no such terms recorded, or with no end date to value to, is named and not
  valued (2026-12-10).
- A cargo at an LNG terminal is planned in the whole book only where its slot's terms are
  recorded: it lands in the slot's tank on the gas day the cargo plan berths it, and when it is
  sent out is the run's choice within the slot's daily send-out right and its storage right day
  by day. Firm extra send-out and storage on offer there are steps of the plans that book
  capacity; gas to borrow and interruptible capacity stay with the cargo's own options. Gas the
  rights cannot take has no place at the terminal, said so. A slot with no terms recorded is
  named and its send-out stays as the cargo plan has it (2026-12-10).
- What the desk is told of a whole-book plan is the steps to take now: the plan's differences
  from what the book holds or has scheduled on the gas days that have a schedule, and what it
  books ahead. Each step says what leaving it out costs (the book planned once more without it)
  and the limit of its own it stands at. A notice lists only the steps new or changed since the
  last one and names those the plan dropped; later gas days are counted, and the whole plan
  stays one step away on the screen (2026-12-10).
- The whole-book plan is shown on Gas days, above the flows it changes, at every width: Gas
  days replaced the Today page the plan was built on, and the plan's steps are what the desk
  instructs from there (2026-12-13).
- A what-if on the whole book is the live book planned twice by the same engine, without and
  with what the desk names: a line cancelled or delayed, an outage on a line or a route, and
  limits on what the plan may use (the hubs to trade at, the books planned, no new trade, no
  new capacity, takes as nominated). With a change, both plans keep the limits; limits alone are
  costed against the plan without them. The answer is the difference and the steps it adds,
  changes or drops; a line with no price held is named, a cancellation's own fee is not counted,
  and nothing is stored, told or sent. The caller must see every book in the plan (2026-12-10).
- Capacity the whole-book plan holds between two market areas is what the imported bookings
  cover on every leg of the crossing (exit, the pipeline's own capacity, entry): the least of
  them each gas day, firm bookings only. A route record over the same crossing is the same
  capacity and is not counted beside them; a crossing booked on part only is named. A booking
  imported, changed or released runs the book again like a changed line (2026-12-10).
- Where the organisation may act (TSOs, terminals, storage, hubs, platforms, onboarded
  counterparties) is the ETRM's list; core holds a read copy by import and edits nothing. The
  whole-book plan trades, books new capacity and takes terminal offers only where an access is
  in force on the gas day. A kind with no row is not limited and the plan says so; what is
  already held is never asked. A changed list runs the book again (2026-12-10).
- A hub trade that delivers gas is a line of the whole-book plan; a paper hedge (a cash-settled
  swap, a hedge recorded against a cargo) is set against it per hub and month over the plan's
  gas days: what the plan trades at the hub plus its gas priced on a hub index not published
  yet. The plan says what stays open and tells the desk only when a hedge loses the gas behind
  it; it never trades a hedge or hedges to a target, which is the mandate's band and the desk's
  decision. A paper hedge recorded or retired runs the book again (2026-12-10).
- Gas the whole-book plan leaves out of balance is settled at cash-out, priced as Gas days
  prices it: the operator's published cash-out where held, else the approved assumption set,
  over the hub's price of the gas day. Only gas the book must take and firm gas with no recorded
  penalty can be left to it; it is never better than the hub's quote, never made by taking or
  selling gas the book need not, and is told with its price beside the plan, never as a step.
  A recorded contract penalty stands. With no premium held the gas stays unvalued (2026-12-10).
- The whole-book plan keeps three of its own rules the owner's size sweep found broken,
  decided in the owner's absence for the owner to review or revert. Gas the book had to take
  is left long at a hub's cash-out price wherever it stands on its way from where it was
  forced (out of a cargo's tank, over a route, a floor's take), not only on gas days with a
  forced arrival; it was left unplaced at no value with a long price held (an unpriced 100
  MWh cargo sent out at 50 a day, long price 10: 1,000, was 500). Gas kept in storage on a
  gas day it could have been left long is the book's to keep and is not left long later.
  Unplaced gas is the least a level cannot place at any price, found before the value; it
  had absorbed gas the plan chose (paid 5 a MWh to take 100 MWh at a hub and left it: 100,
  was 600; bought 100 MWh to free a mandate's net room and left 100 MWh of a cargo: 2,000,
  was 2,900). A heavier level never ranks below a lighter one it contains and keeps the
  lighter plan, since the short cash-out price is planned above the day's dearest bid so
  that no plan goes short as a trade (firm 100 MWh, short price 40, cover at 45, a bid of 50
  elsewhere: trade -4,500 under held -4,000, now held alone). With 1 TWh added at Rotterdam
  the demo leaves nothing unplaced (was 289,186 MWh) and 727,255 MWh long; best plan EUR
  40,240,752 (was 29,659,611) (2026-12-14).
- A hub trade in the whole-book plan counts the fee to trade (exchange, clearing, broker), per
  MWh on the purchase and on the sale, from the approved assumption set (`trading.fee`): the
  set of the hub's own books first, then the organisation's. A trade that does not pay its fees
  is not planned. A step still shows the hub's quote; the fee is its own part of the plan's
  money. A hub with no fee held is traded at its quote and named; no fee is estimated
  (2026-12-10).
- A cargo still to berth is costed in the whole-book plan where a cargo contract names it: the
  contract's price on the energy it is paid on (unloaded for DES, loaded for FOB) and the
  terminal's regas charge, so a what-if on the cargo counts the cost saved. The cost changes
  no choice of the plan. The contract's own daily line is the cargo's gas and is not counted
  beside its send-out. A cargo with no contract, no readable price or a berth behind it is
  named and not costed; an FOB voyage's own costs are not counted (2026-12-10).
- The whole-book plan reads the clock from the cut-offs Gas days shows: the windows the firm
  declares for a market area, else the network code's defaults, an assumption. A take
  nominated the day before stands once that deadline has passed; today's take moves only for
  the hours a re-nomination still changes (from two hours after the next full hour); no hub
  trade is planned for a gas day past its last re-nomination. A step carries the cut-off it is
  handed in by, and a cut-off that passes re-plans the book. Capacity auction times and
  storage and terminal operators' own times are not read (2026-12-10).
- Today's route flows, send-out and hub storage moves keep the part of their schedule that
  has already flowed (a schedule is taken as flat over the gas day) and move only for the
  hours a re-nomination still changes; capacity and send-out on offer today are planned for
  those hours. What has flowed is kept unless an outage's cap for the gas day is below it; an
  outage assumed in a what-if takes today's hours left only. A plan that differs from the one
  last told only because hours have gone, with no step asking for more, is kept and not told
  again: the book planned for the hours left then must give that plan (2026-12-10).
- The whole-book plan keeps to the traders' mandates the system of record sent: a hub trade is
  planned on a gas day only where a mandate in force allows physical gas there, and what every
  plan buys and sells at a hub over a delivery month stays inside the room the mandates'
  monthly size leaves, on the Limits screen's own measure and counted as if the whole plan
  were dealt now. Mandates over separate books add up; mandates that share a book count once.
  A mandate's hedge band is not held: the plan deals no paper, and a gas day's hub sale is how
  a hedge settled on that day's price is meant to end. A mandate speaks for its own books: a
  hub where a book under no mandate has lines is not held, and the book is named; with no
  mandate on record nothing is held, and the plan says so. Credit lines do not cap the plan:
  the entry on a sale dealt bilaterally says why (2026-12-10).
- The share of its daily quantity a tender obliges the firm to lift is held over the plan's
  gas days together, not as each gas day's least: a take may dip where that pays and be made
  up on another gas day. The plan keeps the firm on a straight line to what the period
  obliges: each gas day owes the share, and what the period's gas days before the plan lifted
  less or more than it (the delivery record, allocated else nominated) is spread evenly over
  the rest of the period. Leaving more for later, or catching up sooner, would be a bet on
  prices the plan does not hold. A record with a gas day missing is not guessed at: the share
  is then counted from the plan's first gas day, and said. An outage at the source relieves
  the share where the terms excuse a field outage. No charge for a shortfall is recorded, so
  none is priced: the share is kept as far as the gas days can carry it, and the rest is said.
  Where a move is worth the same on several gas days the later ones move. A storage's
  ratchets are not planned: no record holds a facility's ratchet table (2026-12-10).
- A credit line does not cap the whole-book plan. A sell step names a hub, a gas day and a
  quantity, never a buyer; over an exchange the sale uses no line, and no record says
  beforehand whether a sale will be dealt bilaterally. So the step names no counterparty, and
  one press away from a sell step the desk reads who it could deal with bilaterally: the
  counterparties on the access list in force today that hold a credit line not expired, each
  with the Limits screen's own room and the room left once the sale's worth (its quantity at
  the plan's price, owed from delivery until paid) is taken off it. While the access list
  names no counterparty every line is given, and the answer says so. A sale that cannot be
  put in a line's currency is not judged. Read on request, outside the run; nothing deals or
  picks a counterparty (2026-12-10).
- The whole-book plan counts what money costs over the wait for a payment. What a gas day
  settles is taken as paid on the 20th of the month after it, the payment date the valuation
  discounts to; no payment terms are recorded per contract. Where the plan's gas days, or the
  stock it leaves at the end, fall in two delivery months, the later month's money counts for
  less by the organisation's approved financing rate (`financing.rate`), simple interest over
  the days between the two payment dates, so gas bought for one month and kept for the next
  has to earn the wait. A step still shows the quote; the wait is its own part of the plan's
  money. With no rate approved the money counts in full and the plan says so; a benchmark is
  never put in its place. A plan inside one delivery month is not touched (2026-12-10).
- The whole-book plan counts the CO2 cost a floating terminal passes on for a cargo. Where the
  terminal's published price sheet gives the factor (tonnes of CO2 per GJ of fuel), the fuel
  is the gas the terminal keeps in kind, as the cargo study takes it, priced at the
  organisation's approved carbon price (`carbon.eua_price`, EUR a tonne). The cost is part of
  the cargo's cost, so a what-if on the cargo counts it. With no carbon price approved it is
  not counted and the tonnes are named; no standard figure stands in. The price book holds
  energy prices only, so an allowance settlement the organisation holds is not read. The EU
  ETS cost of an FOB cargo's voyage stays with the voyage's other costs, not counted and said
  (2026-12-10).
- The whole-book plan uses a right the desk could keep for later only above a minimum gain.
  Held storage, a contract's swing and its take-or-pay room are moved only where a MWh earns
  more than the organisation's approved figure (`flexibility.minimum_gain`, per MWh), counted
  once on a MWh that goes into storage and comes out again, or moves from one gas day to
  another under a contract. What it comes to is counted against the plan, so the plan's value
  and a step's worth are what is left after it; no payment is recorded for it. Gas that has
  already flowed counts nothing. Storage on offer and a cargo's send-out from the terminal's
  tank are not held to it. With no figure approved nothing is counted and the plan says so; no
  standard figure stands in. The plan holds no view of what flexibility is worth from price
  swings (2026-12-13).
- Role grants permissions, data scopes grant licensed rows, job function and office only choose the
  home screen; nothing is self-granted (D30, 2026-11-24).
- Limits and reference data change by proposal and four-eyes approval in one table (D32); credit
  lines and mandates left that table on 2026-12-04 (next line).
- Risk keeps limits, credit lines and mandates in the ETRM; they reach the product by ETRM import only and nobody edits them here (owner, 2026-12-04).

## Architecture

- Modular monolith: FastAPI backend, PostgreSQL runtime truth, Alembic migrations, React web
  client, Tauri 2 desktop shell, typed Python SDK and CLI; every client goes through `/api`
  (D1-D4, D7). Electron rejected (D21). The Tauri shell is superseded 2026-12-09: see Delivery.
- Tauri is a thin host: no database, credentials, provider calls or business logic
  (superseded 2026-12-09: there is no Tauri host).
- One React client serves phone, tablet, browser and desktop; a feature change updates backend,
  SDK and web client together, with no platform-only business code (desktop superseded
  2026-12-09: the one client is the web client, installable as a PWA).
- Connectors fetch and parse; they do not analyse (D6). Historical projects are evidence, not source.
- Trial and release never fall back silently to local files or generated data (D2).
- Time series stay in PostgreSQL; TimescaleDB Community is an optional extension, off by default
  (D24 as amended by D39, 2026-11-26).
- Market events go through a PostgreSQL transactional outbox, not a broker; news is two tables,
  not a service (D28, D35). A broker needs one of D28's measured triggers:
  sustained outbox lag, ticks evaluated one by one, outside consumers needing replay, or 100
  times today's event volume.
- API processes with one poller each and Valkey as shared cache (D40); primary plus hot
  standby, continuous backup to object storage, retention by data class (D41, 2026-11-26).
- Licensed data use is counted per request (D31); ERP references (D33), a versioned public
  tariff book (D34) and held capacity, priced before public tariffs (D38), are one table each.
- ECMWF weather feeds regional gas demand (D17); settings have organisation and personal tiers (D23).
- HiGHS for LP/MILP (D42); DuckDB and the Rust kernel are optional extras with a NumPy fallback
  (D43, 2026-12-02).
- A computation too large for a request runs as a functional run (queue, idempotency key,
  deadline, worker recovery), never a new job service; storage extrinsic runs there above the
  live route's 4,096 solves, up to 15,104 (2026-12-04).
- Optimisation money is labelled, never renamed or converted: `*_gbp` fields mean money in the
  run's currency, which each result states as `currency` (stated, else the registry currency of
  the hubs it names, else none, with a note) (2026-12-04).
- One UK-hosted installation for the UK, Canada and Singapore offices and a separate one in
  mainland China, sharing no database (D22); region labels are not a residency claim.
- The ontology is the typed reference-data backbone, not a runtime graph (D25); several
  commodities, regions and books live in one installation (D26); one foundation for currencies,
  units, time (D27).
- MCP and the monitoring worker act as named least-privilege service identities; the MCP server
  holds no business logic or SQL. Authentication is installed in every profile; dual control
  applies to privilege elevation (2026-09-19).
- Nothing is written back to the firm's data platform; licensed data from it grants no data scope
  until risk or an administrator grants one.
- Every model call goes through one function, `application/ai_call.ask_model`, in a fixed order:
  the AI register, the installation's and the administrator's switches, a licence check per
  provider, aliases for counterparty names, a daily limit per use, the same input answered
  before for the same caller, then the configured providers under one deadline (a bounded retry
  on a transient error, then the next provider with the same payload; never after a refusal),
  the feature's checks of the text, and one record per call (use, provider, model, tokens, cost
  from declared prices, outcome). A test fails when anything else reaches a model. Licensed
  market data goes only to a model on the firm's own network, or to a hosted one while its
  licence allows derived figures to leave the firm (owner, 2026-12-15).
- Every model provider is an OpenAI-compatible chat-completions endpoint, served by one adapter:
  the primary (`EUROGAS_NEXUS_LLM_*`) and an optional fallback (`EUROGAS_NEXUS_LLM_FALLBACK_*`),
  each with its own base URL, model, provider name and key, under the same endpoint rules; there
  is no Anthropic or other vendor-specific adapter, and which model runs is configuration (the
  endpoint's model, a per-use model per provider, declared prices), never a default in code. The
  fallback is tried only on a timeout, a transient error or an open circuit, never after a
  refusal, and receives no data class until `EUROGAS_NEXUS_AI_PROVIDER_DATA` names it; a third
  endpoint is one more row of endpoint settings, not a new adapter (owner, 2026-12-15).
- Dictation into the search bar: the browser records a clip and the server turns it into text
  through the installation's own OpenAI-compatible audio transcription endpoint
  (`ai_call.transcribe_speech`, the same stages as `ask_model`; never the browser's own speech
  recognition); the text goes into the box for the person to check and send, never run by
  itself. The use is off until an administrator switches it on; a speech model is configured per
  endpoint or on a dedicated speech endpoint (`EUROGAS_NEXUS_LLM_SPEECH_*`), none means no
  microphone; and since a recording cannot have names replaced, it leaves the firm's network only
  when counterparty names may be sent (owner, 2026-12-15).

## Data and licences

- No dependency, dataset, tile service or API whose terms exclude commercial use; licensed market
  data only through the customer's entitlement (AGENTS rule 18). Every new runtime dependency gets
  a dated review in `docs/legal/DEPENDENCY_LICENSE_REVIEW.md`; a reviewed Cargo licence choice is
  pinned to crate and checksum (D16).
- The product ships no basemap; the operator brings one. ENTSOG and GIE are authoritative
  for topology, not pipeline geometry; an inferred corridor is never drawn as surveyed pipe.
- A trade over several gas days is spread by the hours of each gas day when its quantity is a
  rate per hour (MW, kWh/h, or a total at a hub that trades MW) and equally per day for a daily
  quantity (MWh/d, th/d, or a total at NBP); exact to 1 Wh, the parts summing to the total, in
  one module, `domain/market/delivery_split` (2026-12-04).
- ENTSOG rates stay in native units; no calorific value is assumed (D19). Energy and volume are
  never mixed without a stated calorific value.
- EEX publishes no zone for "Timestamp Let"; such rows stay pending and the machine zone is never
  assumed (D20). An undeclared nomination-window clock basis is UTC.
- Option settlements come only from a licensed end-of-day file and are evidence, never a quote.
- ETF and GTF are the same Danish point (code ETF, aliases GTF, GASPOINT); ETF is never TTF
  (2026-11-26).
- Data is kept for a supported business use, never for provider count.

## Presentation

- Screens follow the user's task, not backend capability; a new capability goes into an existing
  workspace and a new page needs a job and workflow no existing page serves (AGENTS rule 9, D44,
  2026-12-04).
- Each job has a default start page and workspace, and each person can change their own (owner, 2026-12-04).
- Counterparty guarantees are shown beside exposure, not subtracted, until risk says otherwise.
- The interface is complete in English and Chinese (`scripts/uat/check_i18n_parity.py`). For the
  first small desk, traders work in English and Chinese serves the managers' emailed reports
  (2026-11-27).
- Hub, product and contract codes stay in Latin script; one Chinese term per concept.
- Primitives are built in-house; React Aria was not adopted. Never copy a vendor's appearance.

## Delivery

- The desktop auto-updater is not shipped; the firm installs updates (superseded 2026-12-09: no
  desktop client ships, so no updater).
- The Tauri desktop shell is retired for good in favour of a pure Web / installable PWA client
  beside the backend, Excel add-in and Python SDK/CLI; its origins, loopback OIDC endpoints and
  `EUROGAS_NEXUS_DESKTOP_CLIENTS` are removed (owner, 2026-12-09).
- A change to a product boundary, a stable API or data contract, or an entitlement rule is
  proposed first; the accepted outcome becomes a line here.
- No placeholder packages or directories.
- The Opportunities screen's panels can be moved, resized, hidden and added back per person (arrange mode, desktop widths only); the arrangement is a versioned, server-validated preference that follows the person across devices, and the built-in arrangement stays the default (owner request, 2026-12-13).
- The Opportunities price board shows a live quote's bid and offer (real, else simulated and marked) beside a published daily price held as the dated Last, each under its own source, instead of the index hiding the live cell (owner, 2026-12-13).
- The demo's LNG desk handles full-size cargoes (standard carriers of 0.94-1.13 TWh about every ten days, a small-scale one in the mix, a mandate with room for a month's cargoes and one more) beside the two gas traders' two-person book; the desk's size is declared once, in `DESK_SCALE` (owner, 2026-12-14).
- Dictation speaks DeepSeek's recogniser (`POST /v1/tools/asr`: one `file` field, 16-bit PCM WAV or Ogg Opus, at most 8 MiB and 120 s) as a speech dialect chosen by configuration (`EUROGAS_NEXUS_LLM_TRANSCRIPTION_API`, `..._FALLBACK_TRANSCRIPTION_API`, `..._SPEECH_API`: `openai` by default, or `deepseek_asr`), never by the host name; an endpoint that cannot read a clip's format is skipped before any connection, and the browser uploads 16 kHz mono PCM16 WAV made from its recording (owner, 2026-12-15).
- Legacy Tauri desktop release leftovers—gates G5 (`desktop-packaging`), G6 (`windows-installer-smoke`), G7 (`upgrade-smoke`), `.exe`/`.deb` desktop artifact checks, `eurogas-nexus-desktop` version-check branches, and `tauri.conf.json` install-script lookups—are retired; Linux and Windows Python SDK installed-wheel acceptance and commercial license/CVE gates remain required (owner, 2026-12-15).
- The canonical Python is 3.13.18 (was 3.11.12): `.python-version`, `requires-python >=3.13` (the SDK wheel included), Ruff `py313`, every workflow, the Windows python-build-standalone `20261210` archive, `python:3.13-alpine` images and the locks resolved for 3.13 with every pin kept, runtime NumPy held at 2.4.6 because 2.5.5 changes the weather-model golden selection hash; the internal science lock pins the cp313 wheel of NumPy 2.3.5 (owner, 2026-12-16).
- Before general availability the Alembic revisions `0001_m2_baseline`..`0114_quote_ordering_and_brin` are squashed into one `0001_v1_0_baseline`, generated from `Base.metadata`; the models first declare everything the chain left on PostgreSQL 16 (31 indexes, 42 server defaults, three named and two missing constraints), so a new database equals a migrated one on PostgreSQL and SQLite, and a database at 0114 is moved with `alembic stamp 0001_v1_0_baseline`; the hub-code correction of 0091 stays as `eurogas_nexus.db.hub_identity` (owner, 2026-12-16).
- The API image ships the Rust compute kernel (D43): a `rust:1.94.0-alpine` build stage pinned by digest, `libgcc` from Alpine in the runtime stage, and a build that fails unless the package loads the kernel; on musl its results equal the NumPy path to the last bit or within one unit of it, inside every golden tolerance (owner, 2026-12-17).
- The compute kernel crate is built from the pinned Eurogas Quant release sdist (D43): `deploy/runtime/compute-kernel-source.json` holds its URL, version, SHA-256 and Rust toolchain; the API image fetches it with `ADD --checksum`, CI and the release workflow through `scripts/ci/fetch_compute_kernel_source.py`, and the cargo licence, advisory and `cargo audit` checks read the same unpacked crate; Nexus keeps no copy of the crate or `rust-toolchain.toml` (2026-12-18).
- The Cargo board's MILP arrival days and berth turnaround come from what the terminal itself publishes (owner, 2026-12-19): REMIT notices that say the terminal cannot take a ship, and the marine rules the firm keeps by hand from the terminal's access code (`lng_terminal_marine_rules`, migration 0002: slot length, berthing window, the terminal's own wind, wave and visibility limits, with the document, four-eyes review and a review-due date; the documents are never fetched). The ECMWF forecast at the approach point (nearest 0.25 degree cell; a land wave cell is recorded on the wind row, never as a value) closes a day only against a limit the terminal itself states and is information otherwise; the product sets no limit of its own, and tidal or daylight windows leave a day open with a label until tide predictions are held (2026-12-19).
