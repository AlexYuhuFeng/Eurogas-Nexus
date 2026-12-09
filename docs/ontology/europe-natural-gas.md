# European Natural Gas Trading — Subject Architecture

[简体中文](europe-natural-gas-CN.md)

- **Role**: Instantiation of the ontology methodology for the **European natural gas trading domain**, serving as a domain reference baseline for Eurogas Nexus gap analysis and architecture alignment. See [Ontology authority](ONTOLOGY_AUTHORITY.md) for how the three executable/exchange ontologies relate.
- **Nature**: A **domain architecture / ontology skeleton** document; it contains no code or implementation details.
- **Discipline**: The methodology (metamodel, L1–L5 layers, seeds vs. bindings) is shared; the commodity entities, controlled vocabularies, institutional rules, and computable constraints here belong to the European natural gas domain.

---

## 0. Value Chain Overview

The end-to-end European natural gas trading value chain — from resource origination through physical/financial fulfillment to risk governance — comprises **12 stages**. These 12 stages form the architectural backbone, within which concepts, relations, actions, and constraints are defined.

```text
① Upstream Resources & Contracts → ② Hubs & Virtual Trading Points → ③ Transmission Network & IPs
                                                                               │
④ Capacity (Entry/Exit)          ←── ⑤ TSO Access & Tariffs          ←───────┘
                                                                               │
⑥ Venues & Products              → ⑦ LNG Regasification              → ⑧ Storage
                                                                               │
⑨ Balancing & Nomination         → ⑩ Settlement & Margin
                                                                               │
⑪ Compliance & Export Governance → ⑫ Risk & Strategy (backtest / research)
```

These 12 stages form a **mutually constrained graph**, not a linear pipeline: capacity, tariffs, and access (④⑤) determine whether a route is feasible; venue prices (⑥) minus resource cost (①) determine economics; balancing and nomination (⑨) determine fulfillment uncertainty; compliance (⑪) enforces fail-closed boundaries across every action.

### 0.1 Cross-Cutting Concepts

Three supporting dimensions cut horizontally across all 12 stages:

- **FX Rates (`FxObservation`)**: Must distinguish `pair` / `base_currency` / `quote_currency` / `rate_type` / `source` / `value_date`. `ECB` provides public reference rates (via explicit operator ingestion). All cross-currency spreads (e.g., EUR ↔ GBP), netbacks, and PnL depend on explicit FX conversion.
- **Weather & Demand (`HDD` / `CDD`)**: Heating/cooling degree days drive demand nowcasts, storage seasonality, and spread context; they are signal inputs, never trading actions.
- **Source Governance**: Every observation carries `source_system`, `source_reference`, `freshness`, `quality`, and `entitlement_scope`. Commercial sources require entitlement (fail-closed); simulated sources (`*_Sim`) must be explicitly labelled and never presented as live market prices.

---

## 1. Stage-by-Stage Specification

> Each section follows four facets: **Concepts** (entities), **Relations** (how entities link), **Actions** (decision-support actions requiring human review), and **Constraints** (enforced rules).

### ① Upstream Resources & Contracts

**Concepts**
- `UpstreamResourceContract`: Contractual representation of physical supply, virtual hub positions, LNG upstream offtake, or imported screen purchases.
- `ResourcePool`: Portfolio of available resources serving as input to optimization.
- Resource attributes: `available_quantity_mwh_per_day`, `all_in_cost_gbp_mwh`, `delivery_tolerance_pct`, `nomination_tolerance_pct`, `booked_entry_capacity`.
- Contract terms: `EFET` framework, `delivery_point`, `gas_year`, `settlement_frequency`, `eligible_sale_modes`.

**Relations**
- `resource_contract feeds resource_pool`
- `resource_contract has delivery_point / gas_year / settlement terms`
- `resource_pool allocates_to route_candidate`

**Actions (First-Class)**
- `CAPTURE_RESOURCE_TERM`: Capture resource contract terms (human review required).
- `REVIEW_RESOURCE_ASSUMPTION`: Review resource assumptions.
- `IMPORT_SCREEN_OBSERVATION`: Import external screen execution observations (read-only; see ⑫).

**Constraints**
- Resource costs and quantities must be **contractual facts**; clients must never fabricate them.
- Resource terms must preserve full **lineage** across upstream contract → resource pool → sales route → PnL.

---

### ② Hubs & Virtual Trading Points

**Concepts**
- `VirtualHub`: Book-entry trading point within a market area representing its balancing price.
- Major hubs: `TTF` (Netherlands, continental European benchmark), `NBP` (UK), `THE` (Germany, merged from NCG and Gaspool in 2021), `PEG` (France), `CEGH` (Austria, Baumgarten), `PSV` (Italy), `ZTP` (Belgium, Zeebrugge), `ETF` (Denmark; OTC alias `GTF`).
- `MarketArea` / `BalancingZone`: Balancing zone paired with a hub, acting as the geographic and settlement unit of the entry-exit model.

**Relations**
- `hub is_price_anchor_of market_area`
- `market_area contains entry_points / exit_points`
- `hub links_to adjacent hub via interconnection_point`

**Actions**
- `MARK_AT_HUB`: Mark positions at hub price.
- `TRANSFER_BETWEEN_ZONES`: Evaluate cross-zone transfer (requires capacity and access; see ③④⑤).

**Constraints**
- Hub prices are **virtual**: any entry/exit combination within the same zone nets at the hub price.
- Cross-hub = cross-zone; transfers must traverse interconnection-point capacity, never unbacked direct links.

---

### ③ Transmission Network & Interconnection Points

**Concepts**
- `ReferenceNode`: Geometric/topological anchor for hubs, interconnection points, LNG terminals, storage facilities, and balancing zones.
- `ReferenceEdge`: Physical/topological corridor between nodes.
- `InterconnectionPoint (IP)`: Point linking adjacent market areas; the accounting unit for cross-border capacity.
- `ReferenceFacility`: Physical infrastructure such as LNG terminals and storage sites.
- `FlowObservation`: Must carry point/direction/TSO/country/period/source/freshness and distinguish flow nature: **actual / nomination / allocation / forecast**.
- `OutageEvent`: Maintenance or unplanned outage event (see ④).
- `ENTSOG`: EU TSO network and transparency platform (public data source).

**Relations**
- `node connects_via edge`
- `interconnection_point links market_area_a ↔ market_area_b`
- `facility located_at node`

**Actions**
- `MATERIALIZE_TOPOLOGY`: Materialize reference network topology (data operation, not a trading action).
- `QUERY_ROUTE`: Query candidate corridors.

**Constraints**
- Topology comes from **authoritative sources** (ENTSOG / customer-loaded bundles); clients do not supply authoritative geometry.
- Unverified coordinates or edges must be labelled `source_derived_corridor` or `display_approximation`.

---

### ④ Capacity (Entry/Exit Capacity)

**Concepts**
- `CapacityProduct`: Standardized duration products — **yearly / quarterly / monthly / day-ahead / within-day**.
- `EntryCapacity` / `ExitCapacity`: Directional zone entry and exit capacity.
- `FirmCapacity` / `InterruptibleCapacity`: Firm vs. interruptible capacity rights.
- `BundledCapacity` (paired IP exit+entry) / `UnbundledCapacity`.
- **Capacity bases must remain distinct**: `technical` / `booked` / `available`.
- `CapacityProfile`: Validity interval and volume of a capacity holding.
- `CapacityObservation`: Point/direction/TSO/country/period/source/freshness/booking_platform (e.g., PRISMA).
- `OutageEvent`: Point/facility/operator/direction/start/end/status/capacity_impact.
- `CAM NC` (EU 2017/459): Capacity Allocation Mechanisms network code (PRISMA auction platform).
- `CompanyTsoAccess`: Firm-level access rights at a given TSO or point.

**Relations**
- `capacity_profile valid_for [valid_from, valid_to] at point`
- `route_candidate requires capacity_profile + company_tso_access`
- `capacity_auction allocates capacity_product`

**Actions**
- `BOOK_CAPACITY` (modelled **on paper only**; never submitted): Capacity reservation assessment.
- `ALLOCATE_CAPACITY`: Allocate capacity across routes inside optimization (analytical only).

**Constraints**
- Capacity is **directional** (entry separate from exit) and scoped by gas day / product.
- Shared capacity is **globally constrained across the portfolio**: multiple sales routes cannot double-count the same capacity.
- Clients must never treat tariffs or capacities not persisted in PostgreSQL as available.

---

### ⑤ TSO Access & Tariffs

**Concepts**
- `TSO` (Transmission System Operator): National Gas NTS, GTS, NaTran, German TSOs, Fluxys, etc.
- `TsoTariff`: Regulated tariff comprising **capacity charge** and **commodity charge**.
- `TAR NC` (EU 2017/460): Harmonised Transmission Tariff Structures network code.
- Reference corridors: `BBL`, `IUK`, `NTS`, etc.
- `CompanyTsoAccess`: Firm TSO access entitlement (see ④).

**Relations**
- `route_candidate requires tso_tariff + company_tso_access`
- `tso_tariff charged_at point, direction`

**Actions**
- `VALIDATE_ACCESS`: Verify TSO access rights.
- `ESTIMATE_ROUTE_COST`: Compute explicit-leg route cost.

**Constraints**
- Tariff rows absent from the runtime database are **unavailable** and must be explicitly loaded.
- Access validation is **fail-closed**: unknown commercial sources are refused by default.

---

### ⑥ Venues & Products

**Concepts**
- `Venue`: `EEX`, `ICE` (including `ICE OCM` UK within-day), `Trayport` (broker screen aggregator), OTC brokers.
- `Product`: By tenor — `day-ahead`, `within-day/intraday`, `weekend`, `month`, `quarter`, `season`, `year`; by instrument — `spot`, `forward`, `futures`, `options`.
- Price types: `bid` / `ask` / `last` / `mid` / `settlement`.
- Price Reporting Agencies (PRA): `ICIS Heren`, `Platts`, `Argus` (licensed).
- **Two distinct price families must never be conflated**:
  - `MarketObservation` = assessments, indices, settlements, and derived series (`assessment` / `index` / `settlement` / `derived`).
  - `LiveMarketMark` = executable/tradable screen marks from `ICE OCM`, `EEX`, `Trayport`, or brokers (`live_market_marks` table).
  - `MarketQuote` = normalized L1 order book (`bid` / `ask` / size) driving intraday opportunity scans.

**Relations**
- `observation has source_system, venue, hub, product, tenor`
- `live_market_mark marks position at bid/ask/last`
- `quote triggers opportunity scan`

**Actions**
- `OBSERVE_PRICE`: Ingest/normalize price observations (data action).
- `MARK_TO_MARKET`: Value positions against executable marks.
- `EVALUATE_SPREAD`: Assess locational or time spreads.

**Constraints**
- **Sell-side valuation uses tradable/indicative `bid`; buy-side uses `ask`** — never substitute `mid` as an executable price.
- Every mark must carry `venue`, `hub`, `product`, `delivery_window`, `unit`, `currency`, `source`, `freshness`, `quality`, and `entitlement_scope`.
- Every price carries `source_system` and `source_reference` for lineage.
- Simulated sources (`*_Sim`) must be explicitly marked and never masquerade as market prices.
- Commercial feeds require customer entitlement; missing entitlement fails closed.

---

### ⑦ LNG Regasification

**Concepts**
- `LNGTerminal`: LNG receiving and regasification terminal.
- `Regasification` / `Send-out`: Regasification and grid injection into the downstream market area.
- `Slot`: Terminal berthing/unloading window.
- `ALSI`: GIE LNG transparency platform.
- Explicit inputs: `terminal_access`, `cargo_arrival_window`, `regas_slot`, `cargo_size`, `send_out_capacity`, `storage/holding_constraints`, `pricing_basis`, `delivery_mode`.

**Relations**
- `lng_regas_scenario requires terminal_access + slot_window`
- `send_out feeds market_area`

**Delivery Modes (Must Not Force a Single Mode)**
- `terminal_title_transfer`, `virtual_hub_sale`, `physical_entry_delivery`, `downstream_physical_delivery`.

**Actions**
- `ASSESS_REGAS_READINESS`: Assess regasification feasibility and netback.

**Constraints**
- LNG economics = cargo cost + regasification tariff + grid entry, evaluated on a consistent boundary with pipeline gas.
- **Cross-month regasification windows must split by month** for PnL and settlement review.
- Terminal capacity provenance and freshness must be displayed explicitly.

---

### ⑧ Storage

**Concepts**
- `StorageFacility`: Underground gas storage (UGS).
- `Injection` / `Withdrawal`: Physical storage injection and withdrawal flows.
- `AGSI`: GIE storage transparency platform.
- `StorageObservation`: Inventory, injection, and withdrawal observations.

**Relations**
- `storage_facility located_at node`
- `withdrawal feeds market_area`

**Actions**
- `ASSESS_STORAGE_DISPATCH`: Assess storage dispatch economics (analytical only).

**Constraints**
- Storage is a **flexibility** and **seasonal** instrument bounded by working gas volume and injection/withdrawal curves.

---

### ⑨ Balancing & Nomination

**Concepts**
- `Nomination`: Flow schedule submitted to a TSO (**assessed only, never submitted by this platform**).
- `Re-nomination`: Within-day or day-ahead schedule revision.
- `Imbalance`: Deviation between allocated/actual flow and nominated quantity.
- `Tolerance`: Permitted imbalance band before cash-out.
- `Cash-out`: Marginal imbalance settlement price (within-day / day-ahead).
- `BAL NC` (EU 312/2014): Gas Balancing Network Code.
- `BalancingNeutralGas`: Neutrality gas accounting.

**Relations**
- `nomination has tolerance`
- `imbalance settled_at cash_out_price`

**Actions**
- `ASSESS_NOMINATION_WINDOW`: Assess nomination readiness and cut-off windows (analytical only).
- `MONITOR_IMBALANCE`: Monitor imbalance exposure.

**Constraints**
- **Never submits nominations** (hard product boundary).
- Nomination and imbalance risks are sources of **fulfillment uncertainty** that must remain visible in risk buffers.

---

### ⑩ Settlement & Margin

**Concepts**
- `EFET`: European Federation of Energy Traders standard master agreement framework.
- `Settlement` / `Clearing`: Clearing and settlement houses (`ICE Clear`, `EEX` / ECC).
- `Variation Margin` / `Initial Margin`: Mark-to-market and initial margin requirements.
- `SettlementPrice`: Official exchange settlement price.
- `Invoice`: Commercial settlement invoice.

**Relations**
- `contract settled_at settlement_price`
- `position margined_via clearing_house`

**Actions**
- `RECONCILE_PNL`: Reconcile indicative PnL against imported snapshots.
- `COMPUTE_CASH_FLOW`: Compute dated cash-flow and early-cash timing value.

**Constraints**
- **Does not replace ETRM or settlement systems**: provides decision-support cash-flow and PnL estimates only.
- Mark-to-market uses executable `bid`/`ask`, not synthetic `mid`.

---

### ⑪ Compliance & Export Governance

**Concepts**
- `REMIT` (EU 1227/2011): Wholesale Energy Market Integrity and Transparency (inside information, market manipulation, transaction reporting).
- `MiFID II`: Markets in Financial Instruments Directive (venues, position limits, reporting).
- `EMIR`: Clearing and derivatives trade reporting.
- `EntitlementDecision`: Data/service authorization verdict.
- `ExportPolicy`: Redistribution and file export governance (`ExportDecision`).

**Relations**
- `commercial_data requires entitlement`
- `output governed_by export_policy`

**Actions**
- `ENFORCE_ENTITLEMENT`: Enforce fail-closed data-scope checks.
- `AUDIT_ACTION`: Record tamper-evident audit events (actor, timestamp, scope, record).

**Constraints**
- Unknown commercial data access is **fail-closed**.
- Sensitive actions are audited with full actor and scope attribution.
- Outputs are decision support and **never** constitute legal advice or official trading recommendations.

---

### ⑫ Risk & Strategy

> Implementation note (2026-11-27): The Strategy Laboratory (strategy registry, decision-time backtest, tracks, and shadow runtime) and its tables were removed with owner approval (migration `0099_remove_strategy_laboratory`). This section retains "strategy" as a domain concept; runnable spread rules are expressed via `StrategySpec` in Research → Spreads, and historical backtests remain research evidence only.

**Concepts**
- `StrategyDefinition` / `StrategyRun`: Spread-rule definitions and research evaluations.
- **Example strategy families**: `SAP/ICIS Heren Day-Ahead vs ICE OCM`, `mean_reversion`, `scoring`, `best_buckets`, `weighted_combination`.
- `RiskControl`: `stop_loss` (on cumulative paper PnL), `max_single_market_volume`, `require_tso_access`, `stale_data_blocking`, `min_expected_margin`.
- Strategy parameters: `time_window` (e.g., 15:00–17:00), `bar_minutes` (e.g., 5 min), `positive/negative_spread_threshold`.
- `PaperPnl` / `CumulativePnl` / `Drawdown` / `HitRate`: Research paper-performance metrics.
- `RouteCost` / `Netback`: Explicit route cost and netback valuation.
- `ScreenOrderObservation` / `PortfolioPnlSnapshot`: Read-only imported external screen executions and portfolio PnL snapshots.

**Relations**
- `strategy_run evaluates resource_pool + market_observation + risk_control`
- `route_cost derives_from tariff + capacity + access + fx`

**Actions**
- `BACKTEST` / `SHADOW_RUN` / `LIVE_MONITOR`: Analytical evaluation modes (non-executing).
- `REVIEW_STRATEGY_OUTPUT`: Review analytical output (`human_review_required=True`).

**Constraints**
- Analytical outputs **always require human review** and are **never executable** (no automatic order submission).
- Stop-loss checks evaluate **cumulative** paper PnL.
- Route netback = destination market value − route, tariff, conversion, financing, and handling costs.

---

## 2. Five Metamodel Primitives Summary

### 2.1 Concepts — 42 Core Entities
> Aligned with and extending `business_logic_ontology().entities` (16 core entities).

```text
UpstreamResourceContract, ResourcePool, VirtualHub, MarketArea, ReferenceNode,
ReferenceEdge, InterconnectionPoint, ReferenceFacility, FlowObservation,
OutageEvent, CapacityProfile, CapacityProduct, CapacityObservation,
CompanyTsoAccess, TSO, TsoTariff, Venue, Product, PriceType, MarketObservation,
LiveMarketMark, MarketQuote, FxObservation, WeatherObservation, LNGTerminal,
RegasScenario, StorageFacility, StorageObservation, Nomination, Imbalance,
SettlementPrice, EFETContract, EntitlementDecision, ExportPolicy,
StrategyDefinition, StrategyRun, RiskControl, PaperPnl, RouteCost, Netback,
ScreenOrderObservation, PortfolioPnlSnapshot
```

### 2.2 Relations — Core Links

```text
resource_contract feeds resource_pool
resource_pool allocates_to route_candidate
route_candidate requires tso_tariff + capacity_profile + company_tso_access
route_candidate consumes market_observation + live_market_mark
route_cost/netback converts via fx_observation
hub is_price_anchor_of market_area
market_area contains entry_points / exit_points
interconnection_point links market_area_a ↔ market_area_b
flow_observation measures flow at point (actual/nomination/allocation/forecast)
outage_event reduces capacity_availability at point/facility
lng_regas_scenario requires terminal_access + slot_window
storage_facility withdraws/injects into market_area
demand_nowcast driven_by weather_observation (hdd/cdd)
nomination has tolerance → imbalance → cash_out
strategy_run evaluates resource_pool + market_observation + risk_control
generated_report cites source_snapshots + strategy_runs
```

### 2.3 Actions (First-Class) — All Require Human Review

```text
CAPTURE_RESOURCE_TERM, REVIEW_RESOURCE_ASSUMPTION, IMPORT_SCREEN_OBSERVATION,
MARK_AT_HUB, TRANSFER_BETWEEN_ZONES, MATERIALIZE_TOPOLOGY, QUERY_ROUTE,
BOOK_CAPACITY(paper), ALLOCATE_CAPACITY(paper), VALIDATE_ACCESS, ESTIMATE_ROUTE_COST,
OBSERVE_PRICE, MARK_TO_MARKET, EVALUATE_SPREAD, ASSESS_REGAS_READINESS,
ASSESS_STORAGE_DISPATCH, ASSESS_NOMINATION_WINDOW, MONITOR_IMBALANCE,
RECONCILE_PNL, COMPUTE_CASH_FLOW, ENFORCE_ENTITLEMENT, AUDIT_ACTION,
BACKTEST, SHADOW_RUN, LIVE_MONITOR, REVIEW_STRATEGY_OUTPUT
```

> **Forbidden actions** (hard product boundary): `PLACE_ORDER`, `ROUTE_ORDER`,
> `AMEND/CANCEL_ORDER`, `TRADE_CAPTURE`, `SUBMIT_NOMINATION`, `OFFICIAL_APPROVAL`,
> `AUTO_TRADE`, `LEGAL_ADVICE`, `ETRM_REPLACEMENT`.

> **Language discipline**: Product/API/UI copy may use `decision support`, `review`,
> `candidate`, `signal`, and `option`; never use execution wording such as `execute`,
> `book`, `nominate`, or `official recommendation`.

### 2.4 Controlled Vocabulary (Bilingual Reference)

| Dimension | Controlled Values | Chinese Term (中文对照) |
|---|---|---|
| Hubs / VTPs | TTF, NBP, THE, NCG, Gaspool, PEG, CEGH, PSV, ZTP, ETF (GTF) | 枢纽 / 虚拟交易点 |
| Products / Tenors | day-ahead, within-day, intraday, weekend, month, quarter, season, year, spot, forward, futures, options | 合约期限与产品类型 |
| Price Types | bid, ask, last, mid, settlement, assessment, index | 价格类型（买/卖/成交/中间/结算/评估/指数） |
| Price Families | `MarketObservation` (assessment/index/settlement/derived) vs. `LiveMarketMark` (executable screen mark) | 市场观测 vs. 实时盯市 |
| Capacity Bases | entry, exit, firm, interruptible, bundled, unbundled, technical, booked, available | 容量方向与口径 |
| Flow Nature | actual, nomination, allocation, forecast | 流量性质（实际/提名/分配/预测） |
| LNG Delivery Modes | `terminal_title_transfer`, `virtual_hub_sale`, `physical_entry_delivery`, `downstream_physical_delivery` | LNG 交付模式 |
| FX | pair, base/quote currency, `rate_type`, `value_date` (ECB reference) | 汇率基准 |
| Weather | HDD, CDD | 采暖/制冷度日 |
| Platforms / Agencies | PRISMA, ENTSOG, ACER, GIE (AGSI, ALSI), EEX, ICE OCM, Trayport, ICIS Heren, Platts, Argus | 透明与交易平台 |
| Regulatory / Legal | REMIT, MiFID II, EMIR, CAM NC, TAR NC, BAL NC, EFET | 监管与标准合同框架 |
| Glossary Seed | 29 baseline terms in `src/eurogas_nexus/domain/glossary.py` | 术语基线 |

### 2.5 Constraints — Institutional & Computable

| Class | Constraint | Layer |
|---|---|---|
| Institutional | PostgreSQL is the single runtime source of truth | L4 |
| Institutional | Clients connect only via API/SDK, never directly to PostgreSQL | L4 |
| Institutional | LLMs are never a source of truth; they explain persisted evidence only | L4 |
| Institutional | Outputs require human review and are non-executing | L4 |
| Computable | Directional capacity + global portfolio-wide capacity conservation | L5 |
| Computable | Stop-loss evaluated on cumulative paper PnL | L5 |
| Computable | Netback = destination value − all-in route/tariff/FX/financing/handling cost | L5 |
| Computable | Fail-closed access and commercial entitlement enforcement | L5 |

---

## 3. Knowledge Layer Mapping (L1–L5)

| Layer | Content | Domain Instantiation |
|---|---|---|
| L1 Declarative Ontology | Concepts, relations, controlled vocabulary | §2.1 / §2.2 / §2.4 |
| L2 Process | End-to-end workflows | §0 12 stages; Network → Scenario → Review |
| L3 Heuristics | Desk rules of thumb | Spread thresholds, time windows (15:00–17:00), bucketing |
| L4 Institutional | Rules and boundaries | REMIT / EFET / access / audit; §2.5 institutional constraints |
| L5 Computable Constraints | Verifiable invariants | §2.5 computable constraints (capacity conservation, stop-loss, netback, fail-closed) |

**Correctness division**: Deterministic engines and validators enforce L1/L4/L5 correctness;
L3 heuristics may use advisory LLM assistance, bounded by L5 validators and L4 human-review gates.

---

## References

- `src/eurogas_nexus/domain/glossary.py` (29-term bilingual seed vocabulary)
- [ENTSOG Network Codes and Guidelines](https://www.entsog.eu/network-codes-and-guidelines) (CAM NC / TAR NC / BAL NC)
- [EEX Natural Gas Markets](https://www.eex.com/en/markets/natural-gas) (`eex.com`)
- [Introduction to the TTF Gas Hub — Clever Markets](https://clevermarkets.com/blog/introduction-to-the-ttf-gas-hub/)
- [GIE — Gas Infrastructure Europe (AGSI / ALSI)](https://www.gie.eu/)
- [ICE Endex OCM Transition (`theice.com`)](https://ir.theice.com/press/news-details/2015/ICE-Endex-Transitions-the-UKs-On-the-Day-Commodity-Market-to-the-ICE-Trading-Platform/default.aspx)
