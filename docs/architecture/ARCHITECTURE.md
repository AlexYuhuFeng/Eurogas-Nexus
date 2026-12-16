# Architecture

One backend, one database, several clients. Every client and integration goes through the
backend API (`/api`); nothing but the backend reads or writes PostgreSQL. Decisions behind
this shape are listed in [DECISIONS.md](../DECISIONS.md); the ETRM / Eurogas Quant /
Eurogas Nexus separation is documented in [THREE_PILLAR_BOUNDARY.md](THREE_PILLAR_BOUNDARY.md);
the multi-office topology is in [GLOBAL_DEPLOYMENT.md](GLOBAL_DEPLOYMENT.md).

```
 Web (React, installable PWA)   Excel add-in   Python SDK / CLI   MCP tools
        \                          |               |              /
         └──────────────┴────────── HTTPS /api ────────┴─────────────┘
                                     │
                       FastAPI application (apps/api)
      security · routes · projections · application services · domain · LLM adapter
                                     │
          PostgreSQL (Alembic migrations)        workers: data-ops scheduler,
          runtime truth, audit, research          ingestion scripts, monitoring,
          artefacts metadata
                                     │
      External sources: ENTSOG, GIE, ECB, BoE, NY Fed, ECMWF, National Gas, ENTSO-E,
      EEX public file; licensed feeds through the customer's own entitlement
```

## Backend packages

`src/eurogas_nexus` holds the backend: `domain` (pure business logic; `domain/ontology` is the
reference-data backbone), `ingestion` (parsers and transports, no analysis), `db`,
`application` (services that compose domain logic with storage), `security`, `api`, and the
`mcp` and `cli` consumers. The layering rules are checked by the contract tests.

## Data flow

1. **Ingest:** a source adapter fetches and parses into typed observations with source
   reference, units and availability time. Licensed families are stored under the
   customer's entitlement; simulated sources are marked and never shown as market prices.
2. **Store:** observations, contracts, positions, research artefacts and audit events in
   PostgreSQL, indexed by entity and time.
3. **Read:** projections batch what a workspace needs in one request; every row passes the
   caller's data scopes.
4. **Analyse:** spread lab, backtests, position ladder, route economics, weather-demand and
   gas-for-power calculations, and point-in-time datasets for model training run in the
   backend and return provenance and warnings with the numbers.
5. **Decide:** decision cases collect evidence for human review (four-eyes). Nothing places
   orders, nominates or settles.

## Clients (`clients/`)

- `web`: React and TypeScript. `app/model` holds pure, tested logic; `components` render it;
  `api/client.ts` is the only HTTP entry point; `i18n` holds the locale registry and
  translations.
- `excel`: the Excel add-in, a thin client of the same `/api`.
- `packages/python-sdk`: typed client for analysts and quants.

## Quality gates

`scripts/ci/pre_push_check.sh` runs the fast gates locally. CI adds PostgreSQL migrations
and integration tests, whole-product browser acceptance in English and Chinese with
accessibility checks, SDK wheel acceptance, numerical acceptance
for the weather model, and licence and vulnerability audits. See
[CI_AND_BRANCH_PROTECTION.md](../engineering/CI_AND_BRANCH_PROTECTION.md).
