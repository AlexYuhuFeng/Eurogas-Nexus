# Contributing

Eurogas Nexus is a public, source-visible repository for a proprietary European
gas decision-support platform. Contributions must preserve the product boundary,
API boundary, and data-governance rules in this document.

This guide is for human contributors and repository maintainers. Owner and
architecture decisions are listed in [docs/DECISIONS.md](docs/DECISIONS.md); a change to
one of them is proposed first and recorded there when accepted.

## Repository Boundary

This repository is not an open-source project unless a separate written license
says otherwise. See `LICENSE` for the proprietary all-rights-reserved notice.

Do not submit changes that add or imply:

- trade execution;
- sending or routing an order (the product may pre-fill an order in the firm's own
  execution tool; a trader confirms every order there and the product never sends one);
- order amendment or cancellation;
- nomination submission;
- official approval workflows;
- settlement/accounting behavior;
- legal advice;
- official trading recommendations;
- auto-trading;
- ETRM replacement behavior.

All route, strategy, resource-pool, market-positioning, analysis, and report
outputs must remain decision-support candidates requiring human review.

## Public Repository Data Rules

Do not commit confidential credentials, raw licensed market data, real vendor
payloads, internal commercial data, confidential contracts, counterparty terms,
customer deployment details, real business strategy parameters, or secret-bearing
runtime configuration.

Use synthetic, public, or explicitly provenance-labelled preview data only.

## Local Setup

Pinned toolchains (verified by `python scripts/ci/check_toolchain_versions.py`):

- **Python**: `3.13.18` (`.python-version`)
- **Node.js**: `24.13.1` (`.nvmrc`)
- **Rust**: `1.94.0` (`rust_toolchain` in `deploy/runtime/compute-kernel-source.json`, required only to build the optional compute kernel from the pinned Eurogas Quant sdist)

### Windows PowerShell

```powershell
python -m venv .venv
# Recommended CI-identical hash-locked install:
.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-build.lock -r requirements.lock
.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
# Or editable dev install without hash pinning:
# .venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix clients/web ci
```

### macOS / Linux shell

```bash
python3.13 -m venv .venv
. .venv/bin/activate
# Recommended CI-identical hash-locked install:
python -m pip install --require-hashes -r requirements-build.lock -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
# Or editable dev install without hash pinning:
# python -m pip install -e ".[dev]"
npm --prefix clients/web ci
```

Install the fast pre-push verification hook (refuses untracked source files and runs fast
CI gates locally):

```bash
ln -sf ../../scripts/ci/pre_push_check.sh .git/hooks/pre-push
```

PostgreSQL is required for runtime workflows. Importing the API must remain
DB-free and network-free.

## Required Checks

Before pushing, run the gate the pre-push hook runs, then the full suite and the web build:

```bash
bash scripts/ci/pre_push_check.sh
pytest -q tests
npm --prefix clients/web run build
```

Dependency changes are followed by `python scripts/ci/freeze_lock.py`, committing
`requirements.lock`, `requirements-runtime.lock` and `requirements-build.lock` with the change.
The architecture rules are enforced by the contract tests under `tests/contract`.

## Pull Request Expectations

Each PR should state:

- the milestone or issue it implements;
- changed product boundary or API contract, if any;
- validation commands run;
- whether data, credentials, or source entitlements are affected;
- whether screenshots or UI evidence are needed.

For UI changes, use decision-support language. Do not use labels such as
"send order", "submit nomination", "route order", "approve trade", or
"official recommendation" unless a future approved milestone changes the product
boundary.
