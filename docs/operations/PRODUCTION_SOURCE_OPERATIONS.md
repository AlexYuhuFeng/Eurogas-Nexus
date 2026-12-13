# Production Source Operations Runbook

Chinese companion: [PRODUCTION_SOURCE_OPERATIONS-CN.md](PRODUCTION_SOURCE_OPERATIONS-CN.md)

## Scope

R33 adds production-shaped controls around public-source ingestion. Providers
are still called only by backend scripts/connectors; clients never call a
provider directly.

## Public-source approval

**Why a fresh installation read no ENTSOG or GIE data.** `scripts/ops/ingest_public_sources.py`
checks a fail-closed gate before every live read (`_gate_blockers`): the source family must
be in the entitlement baseline, its runtime operation must not be disabled, and for the
families in `CERTIFICATION_REQUIRED_SOURCES` (ENTSOG, GIE and the licensed EEX route) a
certification record must be at `live_validated` with both required checks
(`simulated_shape_match`, `live_sample_validation`). ECB passes the first two checks and
needs no certification; EIA, ENTSO-E, Elexon, National Gas, the rate fixings and the
REMIT collectors are separate scripts that never consult this gate. Nothing in the product
produced the ENTSOG/GIE record: the live bring-up (2026-11-12) certified by hand with an
engineering command that the customer image did not even contain, so every fresh install,
the demo included, read `source_gate_blocked`. Two configuration defects sat behind it:
the customer worker ran ENTSOG without a window (refused) and with the ingestor's sample
page size of 100 (a read that stopped after 200 placeholder rows,
`entsog_empty_normalization`); both now use the scheduler's bounds.

**The product step.** The gate stays. An administrator approves ENTSOG and GIE for the
firm: Admin → Data sources ("Public sources that need your approval"),
`POST /api/sources/{source_id}/approve` (ADMIN; body `reason`, `accept_terms`), or
`scripts/ops/approve_public_source.py` (`--list`, `--source`, `--all-open`, idempotent).
The approval shows the provider's terms summary first
(`domain/ingestion/source_approval.py`, from docs/legal/DATA_SOURCE_TERMS.md), records who,
when, why and which summary was accepted, writes the audit event `source.approval`, and
runs the bounded live validation (`application/public_source_approval.py`: a small live
sample, a normaliser dry run, field shape; nothing stored). An approval is withdrawn
with `DELETE /api/sources/{source_id}/approve` (ADMIN, body `reason`, `confirm: true`), the
panel's **Revoke approval** or `approve_public_source.py --revoke`: the record drops to
`configured` (the withdrawn approval and the revocation stay in its evidence), the next read
is refused with `source_not_approved`, stored data is kept, and it is audited
(`revoke_public_source_approval`). GIE approved before its key
exists is "approved, waiting for key"; the first read after the key arrives runs the
validation under the approver's record. Until approved, the run is refused with the
stable reason `source_not_approved` (run row `error_code`, the report's `reason`), and
`/api/sources` (`approval`, freshness-contract `blocked_reason`), the desk screens and
`/api/health/ready` (`attention`) say so.

| Class | Sources | What a fresh installation needs |
|---|---|---|
| Needs no approval | ECB FX, ECB €STR, Bank of England SONIA, NY Fed SOFR, Elexon, National Gas (supply, demand), ENTSOG UMMs, ECMWF Open Data | nothing |
| Needs only a key | EIA (`EIA_API_KEY`), ENTSO-E (`ENTSOE_SECURITY_TOKEN`), GIE IIP REMIT (the GIE key) | the key |
| Needs approval | ENTSOG flows, capacity, reference | an administrator's approval |
| Needs approval and a key | GIE AGSI/ALSI | approval and the GIE key |
| Licensed only | EEX (incl. NGP), ICE Endex, ICE OCM, CME, NGX, Trayport, Platts, ICIS, Argus, Kpler, weather vendor, WM/Reuters, BFIX | the customer's licence, credentials and data scopes (G16) |
| Not a feed | TSO tariff registers (operator-kept), `*_Sim` demo sources, the model service | — |

## Customer runtime: one scheduler for every public source

The customer image ships every script the scheduler starts (`_SOURCE_ARGS` and
`_SCRIPT_COMMANDS` in `scripts/ops/run_dataops_scheduler.py`), and the customer compose
`public-ingestion-worker` runs that scheduler (`--interval-seconds 60
--entsog-lookback-gas-days 7`); the earlier ECB/ENTSOG/GIE-only worker and the separate
reference worker are gone from the customer stack. `tests/release/test_customer_scheduled_sources.py`
holds the registry's schedulable sources, the scheduler's runners, the image's scripts and
the key-gated set equal, so a scheduled source the image cannot run fails the release.

Keys (`application/scheduled_source_keys.py`): EIA, ENTSO-E, GIE and GIE IIP read with the
firm's own key (environment, key file or the Credentials screen). Without it the scheduled
attempt starts no script and is recorded `CONFIGURATION credential_missing` (not retried).
When the key is stored, an off-by-default keyed source (GIE, GIE IIP, ENTSO-E) is switched on
at the next scan, unless an operator switched it off (circuit `DISABLED`). ENTSOG and GIE
also need the administrator's approval (above). Measured on 2026-11-17 with the customer
image against a fresh store: all 13 scheduled sources ran through one scheduler pass each
(ENTSOG and GIE refused with `source_not_approved` until approved, then stored).

## Retry policy

`src/eurogas_nexus/application/source_operations.py` owns bounded exponential
retry policies:

| Source | Retry max | First backoff | Freshness SLA |
|---|---|---|---|
| ENTSOG | 3 | 30s | 60 min |
| GIE | 3 | 60s | 360 min |
| ECB | 3 | 300s | 1440 min |
| NationalGasNTS / BBL / IUK | 2 | 60s | 43200 min |
| Weather | 3 | 60s | 360 min |

Unknown sources use a safe default (3 retries, 30s backoff, 24h SLA).

## CR-09 scheduler

```bash
python scripts/ops/run_dataops_scheduler.py --interval-seconds 60 --scan-limit 10 --run-limit 10 \
  --entsog-lookback-gas-days 7
```

`src-entsog` needs an ENTSOG window (`--entsog-lookback-gas-days`, or `--entsog-from/--to`);
without one it is blocked as a configuration error and the other sources still run.

**Read bounds.** Each public-source run is given bounds that make a complete read, in one
table (`_SOURCE_BOUNDS` in `scripts/ops/run_dataops_scheduler.py`); the ingestor's own
default of 20 records is a sample size, never a scheduled read.

| Source | Bounds | Why |
|---|---|---|
| `src-entsog` | `--limit 50000 --entsog-page-size 1000 --entsog-max-pages 50` | a 7-day unscoped flow read is about 6,800 records (7 pages), capacity about 12,200 (15 pages, 4 indicators); 50 x 1,000 is the transport's hard cap |
| `src-entsog` reference | re-read at most every 24 h (`--entsog-reference-max-age-hours 24`) | 789 points and 1,283 operator directions change rarely; `operatorpointdirections` pages at 400 rows (3 KB a row; 1,000 rows exceed the 2 MB response limit) |
| `src-gie` | `--limit 30 --gie-country nwe` | newest 30 gas days of the Europe total and the north-west Europe countries GIE publishes (revisions seen up to 4 days back); history is a separate back-fill |
| `src-national-gas-demand` | `ingest_national_gas_demand.py --json --days 8` | GB NTS demand D+1 (PUBOB637) and D+6 (PUBOB652) for the 8 gas days ending yesterday, so each day's D+6 amendment is read; every publication is appended (`_SCRIPT_COMMANDS`) |
| `src-remit-umm` | `ingest_remit_iip.py --commit --json --days 2` (`--max-pages 40`) | GIE IIP storage and LNG UMMs submitted in the last 2 days (about 2 pages of 50); a read that reaches the page bound fails `iip_read_bound_reached`. Needs `GIE_API_KEY`; off by default |
| `src-entsog-umm` | `ingest_remit_entsog.py --commit --json --days 7` (`--max-pages 10`, 100 a page) | ENTSOG transmission UMMs: the whole dataset (about 100 versions) is read; versions published in 7 days and events still running are kept. A read that does not exhaust within the bound fails `entsog_umm_read_bound_reached`. No key; on by default |
| `src-gassco-umm` | `ingest_remit_web_feed.py --platform GASSCO_UMM --commit --json` | Gassco UMMs (Norwegian fields, plants and export pipelines) from its web feed in ACER's format, one request a run every 15 minutes; the feed lists recent publications only, so an empty feed is a normal run. An entry the reader does not recognise fails `umm_feed_entries_unread`. No key; on by default |
| `src-gassco-nominations` | `ingest_gassco_nominations.py --commit --json` | Gassco's aggregated exit nominations for the current gas day, per exit point of the Norwegian shelf and in total (MSm3), from its web feed, one request a run every 15 minutes; a row is stored only when a figure changes (`gassco_exit_nominations`), read at `GET /api/physical/exit-nominations`. The feed does not state the gas day: it is taken from the publication time (06:00 Norwegian time). An entry that does not read as a nomination fails `nominations_feed_entries_unread`, a feed with no entry `nominations_feed_empty`. No key; on by default |

An ENTSOG query that stops at its bound before the provider's data is exhausted fails the
attempt as `QUALITY_REJECTED entsog_read_bound_reached` (not retried: the same bound would
be hit again); it is never reported complete. A skipped reference refresh is reported as
`status: skipped_fresh`, not as a read.

The ENTSOG reference network is updated in place: rows are upserted under their stable
ids, and a point the provider no longer publishes is retired (`data_quality =
'retired_by_provider'`, `retired_at_utc` in its metadata), never deleted, because flows,
access points, edges and mappings reference it. Listings of the current network leave
retired rows out; reading one by id still returns it.

The scheduler reconciles the typed backend-owned source registry into
`source_runtime_states`, claims due sources with PostgreSQL SKIP LOCKED and a
partial unique `(source_id, scheduled_for_utc) WHERE trigger_type='SCHEDULED'`
index, then executes QUEUED `ingestion_runs` with failure-category-aware retry
and circuit breaking. It is restart-safe and multi-process safe.

## Legacy worker

```bash
python scripts/ops/run_public_ingestion_worker.py \
  --source entsog --source gie \
  --limit 10000 \
  --interval-seconds 3600 \
  --retry-max 3 \
  --retry-backoff-seconds 30
```

Each interval runs `ingest_public_sources.py` under the retry policy. A failed
iteration is logged and supervision continues; `ingestion_runs` remains the
source of truth for per-run evidence.

## Freshness SLA

The freshness thresholds that decide Source Center's `freshness_status` and the
data-quality report's age findings come from the connector manifests (FRESH-01, see
[DATA_FRESHNESS.md](DATA_FRESHNESS.md#freshness-contract-fresh-01)); `/api/sources` carries
the per-dataset `freshness_contract`. TSO tariff sources are manual registers and are never
late or stale. `evaluate_source_sla(source_system, last_success_at_utc)` and the
"Freshness SLA" column above are an older table in `application/source_operations.py` with
no caller in the product; they are not the thresholds the product applies.

## Remaining production work

- Deployment scheduler ownership (systemd/Kubernetes/Windows task) is not in
  this repository.
- Licensed commercial providers remain gated on credentials, entitlement, and
  live certification evidence; CR-09 never fabricates connectivity.
