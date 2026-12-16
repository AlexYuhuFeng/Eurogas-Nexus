# Three-Pillar Architecture Boundary (ETRM / Eurogas Quant / Eurogas Nexus)

Eurogas Nexus separates commercial gas trading responsibilities across three explicit pillars
with machine-checked boundaries (`AGENTS.md` Rules 2 and 8).

```
+---------------------------+        etrm.bookings.v1 (read-only)        +---------------------------+
|       External ETRM       | -----------------------------------------> |       Eurogas Nexus       |
|  Authoritative system of  |                                            |  Desk workstation, feeds, |
|  record: booked trades,   | <----------------------------------------- |  PostgreSQL truth, API,   |
|  nominations, settlement  |     etrm.ticket.v1 (human-reviewed draft)  |  four-eyes review         |
+---------------------------+                                            +-------------+-------------+
                                                                                       |
                                                       market.valuation_snapshot.v1    |   quant.plan_bundle.v1
                                                       (frozen, SHA-256 digested)      |   (advisory, immutable)
                                                                                       v
                                                                         +---------------------------+
                                                                         |       Eurogas Quant       |
                                                                         |  Pure deterministic LP /  |
                                                                         |  MILP / LSMC / VaR core   |
                                                                         |  (zero DB / ORM / HTTP)   |
                                                                         +---------------------------+
```

## Pillar Responsibilities

| Pillar | Authoritative scope | Hard guardrails |
| --- | --- | --- |
| **ETRM** (external) | Authoritative booked trades, confirmations, physical nominations, settlements | Owned outside this repository. ETRM bookings replace provisional Nexus copies and win on any difference. Nexus never places orders, submits nominations, or edits/deletes ETRM bookings (`AGENTS.md` Rule 8). |
| **Eurogas Quant** (`PURE_QUANT_MODULES`, `eurogas_nexus.quant_sdk`) | Deterministic optimization (whole-book LP, LNG fleet MILP, storage LSMC extrinsic), curve VaR, stress testing, P&L explain, intraday balancing, calorific/FX conversions | Pure Python + NumPy/HiGHS (and optional Rust kernel). Zero imports of `eurogas_nexus.db`, `sqlalchemy`, `fastapi`, `starlette`, or `eurogas_nexus.api`, enforced on every commit by `tests/contract/test_pillar_boundary.py`. All outputs are advisory and require human review. |
| **Eurogas Nexus** (`api`, `application`, `db`, `ingestion`, `security`, `clients/web`) | Live public/licensed data ingestion, valuation snapshot assembly, PostgreSQL persistence, RBAC/book isolation, SSE streaming, web workstation, ETRM draft pre-fills, and four-eyes decision cases | Composes Quant modules behind `QuantBulkheadExecutor` (bounded worker/queue isolation with HTTP 503 backpressure) and `WholeBookSolveCache` (inputs-digest LRU). Never silently presents simulated prices as market prices (`AGENTS.md` Rule 17). |

## Canonical Versioned Boundary Contracts

Defined in `src/eurogas_nexus/domain/contracts/pillar_boundary.py` (`CANONICAL_BOUNDARY_CONTRACTS`):

| Contract ID | Flow | Authoritative owner | Human review required | Purpose |
| --- | --- | --- | --- | --- |
| `etrm.bookings.v1` | `ETRM -> NEXUS/QUANT` | `ETRM` | No (authoritative sync) | Read-only booked trades synced from the firm's ETRM; overrides provisional Nexus copies. |
| `etrm.ticket.v1` | `NEXUS -> ETRM` | `ETRM` | Yes | Pre-filled draft trade ticket handed off to the trader for manual confirmation in the ETRM. |
| `market.valuation_snapshot.v1` | `NEXUS -> QUANT` | `NEXUS` | Yes | Frozen curve, FX, mark, provenance, and manual-override snapshot (`MarketValuationSnapshotV1`) with deterministic canonical SHA-256 `content_digest()`. |
| `quant.plan_bundle.v1` | `QUANT -> NEXUS` | `QUANT` | Yes | Immutable optimization summary, advisory actions, plan-to-plan diff, and replay bundle (`QuantPlanBundleV1`) content-addressed by SHA-256. |

## Standalone Quant SDK Surface

Analysts, external quant jobs, and offline research notebooks can import the pure Quant layer
directly without initialising FastAPI or PostgreSQL:

- Entry module: `src/eurogas_nexus/quant_sdk.py` (`import eurogas_nexus.quant_sdk as quant`).
- Pure module registry: `PURE_QUANT_MODULES` in `src/eurogas_nexus/domain/contracts/pillar_boundary.py`.
- Runtime pillar classifier: `classify_module_pillar(module_path)` separates `"QUANT"` from
  `"NEXUS"` and explicitly rejects paths outside `src/eurogas_nexus/` because ETRM lives
  outside the repository.

## Operational Isolation & Observability

When Nexus invokes heavy Eurogas Quant workloads over HTTP:

- **Bulkhead admission control:** `src/eurogas_nexus/application/quant_bulkhead.py`
  (`QuantBulkheadExecutor`) bounds concurrent workers and queue depth without external broker
  infrastructure (`AGENTS.md` Rule 5), returning HTTP 503 under saturation so interactive quotes
  and SSE streams remain responsive.
- **Deterministic solve caching:** `src/eurogas_nexus/application/whole_book_cache.py`
  (`WholeBookSolveCache`) caches complete whole-book solves by `whole_book_run.inputs_digest`
  while refusing to cache partial/budget-truncated results.
- **Telemetry:** Both components export multi-process-safe Prometheus metrics via
  `src/eurogas_nexus/application/process_metrics.py` (`eurogas_quant_bulkhead_*`,
  `eurogas_whole_book_cache_events_total`) and emit optional OpenTelemetry child spans via
  `src/eurogas_nexus/core/tracing.py` (`start_span`). See
  [MONITORING.md](../operations/MONITORING.md).
