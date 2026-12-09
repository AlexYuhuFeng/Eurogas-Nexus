#!/usr/bin/env bash
# Is main green? Prints the check runs of origin/main's head commit and exits non-zero unless
# every one finished successfully (AGENTS rule 16: a red main is fixed before new feature work).
#
#   scripts/ci/main_is_green.sh [branch]      # default: main
#
# Exit status: 0 all green, 1 a check failed (red), 2 checks still running or none reported,
# 3 the head or the check runs could not be read. Needs `gh` with API access; not run in CI.
set -euo pipefail

branch="${1:-main}"
cd "$(git rev-parse --show-toplevel)"

remote_url="$(git remote get-url origin)"
repo="$(printf '%s\n' "$remote_url" | sed -E 's#^(https?://[^/]+/|git@[^:]+:|.*/git/)##; s#\.git$##' | awk -F/ '{print $(NF-1)"/"$NF}')"
[ -n "$repo" ] || { echo "cannot tell the GitHub repository from origin ($remote_url)" >&2; exit 3; }

git fetch -q origin "$branch" || { echo "cannot fetch origin/$branch" >&2; exit 3; }
sha="$(git rev-parse "origin/$branch")"

runs="$(gh api "repos/$repo/commits/$sha/check-runs?per_page=100" \
  --jq '.check_runs[] | [.name, .status, (.conclusion // "-")] | @tsv')" \
  || { echo "cannot read the check runs of $sha" >&2; exit 3; }

echo "origin/$branch at ${sha:0:12} ($repo):"
if [ -z "$runs" ]; then
  echo "  no check runs reported yet"
  exit 2
fi
printf '%s\n' "$runs" | awk -F'\t' '{printf "  %-60s %-12s %s\n", $1, $2, $3}'

if printf '%s\n' "$runs" | awk -F'\t' '$2=="completed" && $3!~/^(success|skipped|neutral)$/ {bad=1} END {exit !bad}'; then
  echo "RED: fix main before any new feature work (AGENTS rule 16)." >&2
  exit 1
fi
if printf '%s\n' "$runs" | awk -F'\t' '$2!="completed" {pending=1} END {exit !pending}'; then
  echo "PENDING: checks are still running on origin/$branch." >&2
  exit 2
fi
echo "GREEN"
