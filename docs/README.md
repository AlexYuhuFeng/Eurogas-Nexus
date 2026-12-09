# Documentation

English is canonical. A Chinese edition is a companion file with the same name and a `-CN`
suffix, never interleaved; every `-CN` file has an English source and every other document is
in English (`tests/contract/test_documentation_language.py`).

| Folder | Holds | Audience |
|---|---|---|
| [`guides/`](guides/README.md) | Role guides: the client entry point | every client role |
| `user/` | How to do a task in the product | traders, analysts, risk |
| `product/` | What the product does and why; UX rules | product, buyers |
| `architecture/` | How it is built | engineers, architects |
| [`DECISIONS.md`](DECISIONS.md) | Owner and architecture decisions, one line each | everyone |
| `operations/`, [`deployment/`](deployment/README.md) | How to run, deploy, ingest, recover | operators |
| [`security/`](security/README.md), `compliance/` | Controls and their evidence | security, compliance |
| [`sdk/`](sdk/README.md) | Python SDK and CLI | integrators, quants |
| `research/` | Datasets and research methods | quants, data scientists |
| `legal/` | Licence and data-source terms | legal, procurement |
| `release/` | Release notes and release procedures | release owners, auditors |
| `engineering/` | CI and working method | contributors |

Plans, logs and status reports are not kept as documents: git history is the archive.
