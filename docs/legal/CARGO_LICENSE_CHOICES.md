# Reviewed Cargo licence choices

Two crates in the desktop client's dependency graph offer a choice of licences, one of which is
restricted. For these two exact crate archives the product elects the MIT licence. This page
records that election, why it was made, and what it does not cover. The machine-readable record
is `docs/policies/reviewed-cargo-license-choices.json`; the dependency gate and the SBOM and
notice generator read it through `scripts/release/reviewed_cargo_license_choices.py`. The general
policy is in [DEPENDENCY_LICENSE_POLICY.md](DEPENDENCY_LICENSE_POLICY.md).

## The crates and the election

| Record | Crate | Version | Cargo.lock checksum (SHA-256 of the archive) | Declared | Elected | Retained AUTHORS text (SHA-256) |
| --- | --- | --- | --- | --- | --- | --- |
| RCLC-0001 | `r-efi` | 5.3.0 | `69cdb34c158ceb288df11e18b4bd39de994f6657d83847bdffdbd7f346754b0f` | `MIT OR Apache-2.0 OR LGPL-2.1-or-later` | MIT | `ff92bed461f50338dd703a9ba9aee496a425957873df1d91192776e4bdf5dda7` |
| RCLC-0002 | `r-efi` | 6.0.0 | `f8dcc9c7d52a811697d2151c701e0d08956f92b0e24136cf4cf27b57a6a0d9bf` | `MIT OR Apache-2.0 OR LGPL-2.1-or-later` | MIT | `d027e91dbc9cdbb2f1190068e498bd6b61cff022b6a032b191021ba658d96111` |

Both come from the canonical crates.io registry
(`registry+https://github.com/rust-lang/crates.io-index`). `getrandom` 0.3.4 depends on
`r-efi` 5.3.0 and `getrandom` 0.4.2 on `r-efi` 6.0.0; the crate serves UEFI targets.

The archives were downloaded from static.crates.io
(<https://static.crates.io/crates/r-efi/r-efi-5.3.0.crate>,
<https://static.crates.io/crates/r-efi/r-efi-6.0.0.crate>) and their SHA-256 checked against
Cargo.lock. Each crate's AUTHORS file offers the MIT alternative and carries its permission text
and copyright notices. The complete original AUTHORS bytes are retained, not a generic MIT
template: `docs/policies/licenses/r-efi-5.3.0-AUTHORS.txt` and
`docs/policies/licenses/r-efi-6.0.0-AUTHORS.txt`. Accepted 2026-10-28 (`docs/DECISIONS.md` D16).

## Why an election rather than another fix

The dependency gate refuses a restricted term anywhere in a declared expression, including in one
branch of an `OR`; it does not interpret the legal effect of `OR`. The crate cannot simply be
removed: deleting it from Cargo.lock breaks locked resolution, auditing only the host target
would let other target-specific licences escape the full-graph audit, and forking or patching
`getrandom` adds an unreviewed supply-chain surface. Upstream could narrow its declaration, but
that is outside the product's control. Recording an exact, reviewed election of the MIT branch
for these two archives is the narrowest change that keeps the gate strict for everything else.
Whether the crate is linked into the shipped Windows or Linux binary is not used as a basis for
the election.

## What a record binds, and when it applies

A record binds one exact crate identity (name, version, source) to the Cargo.lock checksum, the
exact declared expression (no normalisation or reordering), an ordered flat list of its terms
whose `" OR "` join reproduces it, the elected licence `MIT`, and the SHA-256 of the retained
AUTHORS text. It applies only when:

- its state is `approved` and every field matches the locked and resolved crate exactly;
- the retained text file is a regular file under `docs/policies/licenses/` (no absolute path,
  traversal, backslash, symlink or junction) whose SHA-256 equals the record, and the
  Cargo-resolved crate's own AUTHORS file has the same SHA-256;
- it matches exactly once in the audited graph.

Anything else fails closed: malformed or unknown fields, duplicate ids or identities, a git, path
or alternate-registry source, a changed checksum or expression, a missing or altered text, and a
record that no longer matches. The record file is at a fixed path; no environment variable or
command-line option adds or substitutes an approval. The mechanism is Cargo-only; the npm and
Python audits never read it. A new version, source or expression needs a new reviewed record.

## Notices and SBOM

The SPDX document keeps the original upstream expression in `licenseDeclared`, sets
`licenseConcluded` to `MIT` only for an applied record, names the record id, expression, elected
licence and text hash in `licenseComments`, and keeps the Cargo.lock checksum as the package
checksum. `THIRD_PARTY_NOTICES.md` lists both the declared expression and the elected licence and
includes the complete retained AUTHORS text, so the MIT copyright and permission notices travel
with the desktop artifact. The release manifest records the text's hash and size. Naming "MIT" in
a record or an SBOM does not satisfy the notice obligation on its own; the text must ship.

## What the election does not do

- It does not accept Apache-2.0 or LGPL-2.1-or-later for this crate or any other; those branches
  stay visible in the declared expression only.
- It does not cover any other version of `r-efi`, any other crate, registry or expression.
- It does not allow `AND`, `WITH`, nested expressions, `LicenseRef-`, placeholders or file-only
  references; every crate without an exact approved record still fails on any restricted term.
- It does not skip or soften the gate, edit Cargo.lock or Cargo.toml, or patch or vendor a crate.
- By electing MIT the product does not take the Apache-2.0 patent grant; whether that matters for
  a distribution is a question for legal review.
- It is technical review evidence for one elected branch. It is not legal advice, legal clearance,
  a patent, trademark or export analysis, a conclusion about combined works or LGPL relinking, or
  a certification that redistribution obligations are met.

## Changing a record

A change to a record or its retained text is a policy change, not a routine dependency bump. It
needs the owner's approval, a security reviewer's check of the exact-match and fail-closed
behaviour, the release engineer's confirmation that the text and notice ship, and, where the
distribution raises a question, legal review. Continuous integration can verify exact matching
and hashes; it cannot verify that a record was legitimately reviewed.
