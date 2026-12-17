#!/usr/bin/env bash
# Fast gates to run before every push (install: ln -s ../../scripts/ci/pre_push_check.sh .git/hooks/pre-push).
#
# Main once broke because a commit imported a module that existed only in the author's
# working tree: every local test passed, the clean CI checkout could not import it. This
# hook refuses untracked source files and runs the quick checks a clean checkout would.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
# Git exports repository-local variables (GIT_DIR, GIT_INDEX_FILE, ...) to the hooks it runs. A
# check below that starts git in a scratch directory would act on this repository instead: run
# from a linked worktree, a scratch `git init` rewrote the shared config as bare. Every git
# command here finds the repository from the working directory, so clear them all.
for name in $(git rev-parse --local-env-vars); do unset "$name"; done

untracked=$(git ls-files --others --exclude-standard -- src scripts tests apps packages clients/web/src clients/web/tests alembic | grep -E '\.(py|ts|tsx|mjs|css|json)$' || true)
if [ -n "$untracked" ]; then
  echo "Refusing push: untracked source files would be missing from the pushed commit:" >&2
  echo "$untracked" >&2
  echo "Commit them, delete them, or add them to .gitignore." >&2
  exit 1
fi

# No secret in the tree or in the commits being pushed (AGENTS rule 12). git passes the pushed
# refs on stdin as "<local ref> <local sha> <remote ref> <remote sha>"; a new branch is scanned
# from where it leaves origin/main.
python scripts/ci/check_no_secrets.py
zero=0000000000000000000000000000000000000000
if [ ! -t 0 ]; then
  while read -r _local_ref local_sha _remote_ref remote_sha; do
    [ -z "${local_sha:-}" ] || [ "$local_sha" = "$zero" ] && continue
    if [ "$remote_sha" = "$zero" ]; then
      base=$(git merge-base "$local_sha" origin/main 2>/dev/null || true)
    else
      base=$remote_sha
    fi
    if [ -n "$base" ]; then
      python scripts/ci/check_no_secrets.py --range "$base..$local_sha"
    else
      python scripts/ci/check_no_secrets.py --range "$local_sha"
    fi
  done
fi

# The lint must be the pinned one. A newer ruff sorted an import differently and passed here
# while hosted CI, which installs from the lock, failed on 2026-11-27.
pinned_ruff=$(sed -n 's/^ruff==\([0-9.]*\).*/\1/p' requirements.lock | head -1)
local_ruff=$(python -m ruff --version | awk '{print $2}')
if [ -n "$pinned_ruff" ] && [ "$pinned_ruff" != "$local_ruff" ]; then
  echo "Refusing push: ruff $local_ruff is installed but requirements.lock pins $pinned_ruff." >&2
  echo "Run: python -m pip install ruff==$pinned_ruff" >&2
  exit 1
fi
python -m ruff check .
python -c "from apps.api.main import app; assert app.openapi()['paths']"
# Hosted CI installs only from the hash-pinned locks into a clean canonical Python: a dependency
# declared but not locked for that interpreter fails there and nowhere else (2026-11-26).
python scripts/ci/check_lock_completeness.py
# The one markdown link check (ci.yml runs the same command on every change, docs-only included).
python scripts/ci/check_markdown_links.py
python scripts/uat/check_i18n_parity.py >/dev/null
python scripts/ci/check_dead_references.py --gate code,markdown --quiet
# The fast test directories, in parallel worker processes (pytest-xdist, `-n auto`: one per CPU),
# the same invocation the hosted validate shards use. The hosted validate job runs all of tests/;
# the directories left out here (api, domain, ingestion, integration, db, uat) stay hosted-only,
# as do the PostgreSQL, browser, licence-evidence and native jobs; see
# docs/engineering/CI_AND_BRANCH_PROTECTION.md. tests/sdk was missing and let a server field
# the SDK model lacked reach main on 2026-11-26.
if ! python -c "import xdist" 2>/dev/null; then
  echo "pytest-xdist is missing from this environment (a dev dependency since 2026-11-27):" >&2
  echo "  python -m pip install --require-hashes -r requirements.lock" >&2
  exit 1
fi
python -m pytest -q -x -n auto -p no:cacheprovider tests/contract tests/unit tests/security tests/release \
  tests/evals tests/sdk tests/cli tests/docs tests/optimization tests/streaming tests/workflow
if [ -d clients/web/node_modules ]; then
  (cd clients/web && npx tsc --noEmit -p . && npm test --silent >/dev/null)
fi
echo "pre-push checks passed"
