# Dependency licence policy

The product is sold commercially and closed-source, so every dependency must permit proprietary
commercial use and redistribution. This page states the rule, what the automated audits check,
and what they cannot clear. The latest review of the dependency set is in
[DEPENDENCY_LICENSE_REVIEW.md](DEPENDENCY_LICENSE_REVIEW.md); the two reviewed Cargo licence
elections are in [CARGO_LICENSE_CHOICES.md](CARGO_LICENSE_CHOICES.md).

## Restricted licences

No dependency under GPL, LGPL, AGPL, SSPL, BUSL, Elastic, Redis-RSAL, Commons Clause or PolyForm
terms is added without explicit review. A dataset, tile service or API whose terms exclude
commercial use is not used at all (`docs/legal/DATA_SOURCE_TERMS.md`).

## What a new dependency must document

- its purpose;
- its licence;
- runtime or development scope;
- why the standard library or an existing dependency is not enough;
- whether it brings network, process, data or deployment risk.

## The audits

`scripts/ci/audit_dependencies.py` runs three gates in CI and in the release workflow. Each is a
detector that requires review, not a legal determination; a clean result means no restricted
term was found in what was scanned, not that the product is cleared.

**Python (installed metadata).** Reads every installed distribution's `METADATA`
(`License-Expression`, which takes precedence over the legacy `License` header, and every
`License ::` classifier). A target with no distribution metadata, a `dist-info` without
`METADATA`, and unreadable or malformed metadata fail the audit. A distribution with no licence
evidence at all is listed for review.

**npm (lock files).** Reads the exact `package-lock.json` files named (the web client) through the same lock reader that builds the SBOM. It fails on a missing, blank or
non-string licence, `UNLICENSED`, placeholders (`UNKNOWN`, `NONE`, `NOASSERTION`, `N/A`),
`LicenseRef-` references, file-only references (`SEE LICENSE IN …`, a bare `LICENSE` file name),
and any restricted term anywhere in an expression: a permissive branch of an `OR`, `AND` or
`WITH` never approves an expression that also names a restricted licence. The whole lock is
covered, dev and optional entries included, which over-covers what ships.

**Rust (crate graph).** Matches every third-party `Cargo.lock` entry by exact name,
version and source to `cargo metadata --locked --all-features` over the full graph, and applies
the same licence checks as npm. A stale lock, a crate missing from either side, and a git, path or
alternate-registry crate (which is listed for provenance review) fail the gate. Failures report
only a status and an instruction, never raw `cargo` output, which can carry private registry URLs
or credentials. A lock that holds only the kernel's own crate (today the one in the pinned Eurogas Quant sdist,
unpacked by `scripts/ci/fetch_compute_kernel_source.py`, which has no dependencies) has nothing third-party to match: the gate passes it and says so
(`no third-party crates: nothing to audit`) without running `cargo`, but only after checking that the
lock is valid, its single package is the sibling `Cargo.toml` root with no `source`, and that manifest
declares no dependencies. An unreadable or malformed lock, an empty one, any other local package and a
manifest that declares crates the lock lacks still fail closed. The only exceptions are the reviewed elections in
[CARGO_LICENSE_CHOICES.md](CARGO_LICENSE_CHOICES.md), bound to exact archives.

## Licence texts shipped with the product

The runtime API image (`deploy/runtime/Dockerfile.api`) collects the licence and notice texts of
every package in `requirements-runtime.lock` from its own installed site-packages, with
`scripts/release/collect_python_license_texts.py`, and ships them at
`/usr/share/licenses/eurogas-nexus/python-license-texts`: `manifest.json` (the lock's SHA-256 and
each text's source, size and SHA-256) and the original bytes under `texts/`. A package with no
text fails the image build rather than shipping partial notices. The release workflow re-checks
the delivered evidence inside the immutable image with
`scripts/release/verify_python_license_texts.py` (offline, as the image's non-root user) and
fails on missing, extra, altered or incomplete texts. Ordinary CI also collects the texts from a
clean environment holding only the runtime lock, as review evidence.

The release's `THIRD_PARTY_NOTICES.md` (`scripts/release/generate_sboms.py`) lists the locked
packages of the Python, web, desktop npm and Rust locks with their declared licence expressions,
and the retained texts of the reviewed Cargo elections.

## What the audits do not cover

- the full licence texts and vendored code of Rust crates, and the artifact-level redistribution
  review for them;
- bundled `LICENSE`/`NOTICE` files beyond the Python runtime texts above, and container base
  images;
- operating-system packages inside the runtime container and native or installer binaries
  bundled by the clients;
- the legal effect of `OR` and `WITH` expressions or licence exceptions.

Until the Rust licence texts and the artifact-level redistribution review are complete, a clean
audit, including the npm and Cargo gates and the Python text collection, must not be described as
full licence compliance of a delivery.
