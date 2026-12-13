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
  trade feeds and from a phone trade recorded once, pre-fills an ETRM ticket by file first and by
  the ETRM's own import interface later, and the ETRM's bookings replace the provisional trades at
  the close and win on any difference; it never edits or deletes an ETRM booking (D44, owner,
  2026-12-04).
- Material decisions stay with a person; no screen implies a submission.
- AI never produces a number a decision rests on, explains only figures it was given, and never
  sits in the flow when a person commits a trade, nomination, limit, approval or access grant.
- Calculations, constraints and event responses are deterministic; agent planning is allowed only
  for novel investigations on a frozen snapshot (2026-11-25).
- Every result lists its inputs and sources; a missing input is named, never filled; unknown is
  not zero; margin, cash, NPV, collateral and realised P&L stay separate.
- Optimisation lists ranked complete options with their consequences and full cost, never a single
  answer; a terminal's berth access rule is a hard constraint (D36, D37, 2026-11-25).
- Role grants permissions, data scopes grant licensed rows, job function and office only choose the
  home screen; nothing is self-granted (D30, 2026-11-24).
- Limits and reference data change by proposal and four-eyes approval in one table (D32); credit
  lines and mandates left that table on 2026-12-04 (next line).
- Risk keeps limits, credit lines and mandates in the ETRM; they reach the product by ETRM import only and nobody edits them here (owner, 2026-12-04).

## Architecture

- Modular monolith: FastAPI backend, PostgreSQL runtime truth, Alembic migrations, React web
  client, Tauri 2 desktop shell, typed Python SDK and CLI; every client goes through `/api`
  (D1-D4, D7). Electron rejected (D21).
- Tauri is a thin host: no database, credentials, provider calls or business logic.
- One React client serves phone, tablet, browser and desktop; a feature change updates backend,
  SDK and web client together, with no platform-only business code.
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

- The desktop auto-updater is not shipped; the firm installs updates.
- A change to a product boundary, a stable API or data contract, or an entitlement rule is
  proposed first; the accepted outcome becomes a line here.
- No placeholder packages or directories.
