# Python SDK Documentation Index

| Field | Value |
|---|---|
| **Status** | `Current` |
| **Audience** | Analysts, Quantitative Researchers, System Integrators |
| **Owner** | SDK & API Engineering |
| **Last verified** | `1.0.0-beta` (2026-12-02) |

Documentation for `eurogas_nexus_sdk` (packaged inside `eurogas-nexus` under `packages/python-sdk`). The SDK is a typed, read/decision-support HTTP client targeting `/api` and never connects directly to PostgreSQL or external data vendors. It exposes both a pooled, ETag-caching, retry-capable unified client (`NexusClient` / `AsyncNexusClient`) and backwards-compatible per-module functions.

## Documents

| Document | Quadrant | Status | Audience | Purpose |
|---|---|---|---|---|
| [Python SDK Quickstart](QUICKSTART.md) | Tutorial | `Current` | All SDK Users | Five-minute local demo server setup and first Python call |
| [Authentication](AUTHENTICATION.md) | How-to | `Normative` | Analysts, Integrators | Configuring `EUROGAS_NEXUS_PUBLIC_API_TOKEN` and `EUROGAS_NEXUS_IDENTITY_BEARER` (or per-instance `NexusClient` credentials) |
| [Task Examples](EXAMPLES.md) | How-to | `Current` | Analysts, Quants, Risk | Runnable recipes backed by `examples/sdk/*.py` |
| [Excel Power Query](POWER_QUERY.md) | How-to | `Current` | Analysts, Traders | Refreshing prices, settlements, and FX in Excel desktop |
| [Python SDK Reference](REFERENCE.md) | Reference | `Current` (Generated) | Developers, Quants | Complete generated reference (32 modules, 122 functions, 128 models) |
| [Troubleshooting](TROUBLESHOOTING.md) | How-to / Reference | `Current` | All SDK Users | `NexusAPIError` fields, retry rules (`recoverability`, `RetryPolicy`), and error code catalogue |

## Related References

- [SDK Package README](../../packages/python-sdk/README.md)
- [SDK and CLI Integration Contract](../clients/SDK_CLI_CONTRACT.md) ([中文](../clients/SDK_CLI_CONTRACT-CN.md))
- API Conventions
