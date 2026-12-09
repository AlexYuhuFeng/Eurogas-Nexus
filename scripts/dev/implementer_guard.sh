# Guards shared by the implementer launchers (sourced, not run).
#
# AGENTS rule 13: never two autonomous agents against one working tree. AGENTS rule 14: no push
# or merge unless a human authorises it. A launcher calls implementer_take_lock before it starts
# the child, and starts the child with "${IMPLEMENTER_NO_PUSH_ENV[@]}" in its environment and
# "${IMPLEMENTER_DENIED_TOOLS[@]}" on its command line.

# Take an exclusive lock on the working tree for the life of this process and its exec'd child.
# The lock file is in the worktree's own git directory, so two worktrees of one repository do not
# block each other. Exits 3 when another implementer holds it.
implementer_take_lock() {
  local top="$1" git_dir lock
  command -v flock >/dev/null 2>&1 || {
    echo "refusing to start: flock (util-linux) is not installed, so the working tree cannot be locked." >&2
    exit 2
  }
  git_dir="$(cd "$top" && git rev-parse --absolute-git-dir)"
  lock="$git_dir/implementer.lock"
  exec 9>"$lock"
  if ! flock -n 9; then
    echo "refusing to start: another implementer is already working in $top (lock $lock held)." >&2
    echo "AGENTS rule 13: never run two autonomous agents against the same working tree." >&2
    exit 3
  fi
}

# The child gets no credentials of the caller's. HOME is a fresh scratch directory, so
# ~/.git-credentials, ~/.ssh, ~/.config/gh and the caller's global git configuration are out of
# reach; no askpass, no terminal prompt, no SSH agent and no ssh transport (GIT_SSH_COMMAND fails);
# gh gets an empty configuration. The launchers start the child with `env -i`, so SSH_AUTH_SOCK
# and every other caller variable is gone unless listed here or in the launcher.
#
# What the agent CLI needs to reach its model provider is passed by the launcher, not through
# HOME: the provider key (ANTHROPIC_API_KEY, read from the key file), the endpoint
# (ANTHROPIC_BASE_URL for DeepSeek), its own scratch configuration directory (CLAUDE_CONFIG_DIR),
# and the proxy and CA variables (HTTPS_PROXY, NO_PROXY, NODE_EXTRA_CA_CERTS, SSL_CERT_FILE).
# The commit identity is copied as GIT_AUTHOR_*/GIT_COMMITTER_* (a name, not a credential).
#
# On top of that every push URL is rewritten to a transport that does not exist, and GitHub is
# kept off the proxy (NO_PROXY), because a cloud session's proxy adds GitHub credentials itself.
#
# Limits: the child can set its own environment, so the rewrite and NO_PROXY are a default, not a
# wall; what holds is that it has no credential to give. A remote on the local filesystem needs
# no credential, so only the rewrite stands between the child and it. The deny rules below stop
# the agent CLI from running git push at all.
_implementer_scratch="$(mktemp -d "${TMPDIR:-/tmp}/implementer-XXXXXX")"
mkdir -p "$_implementer_scratch/home" "$_implementer_scratch/gh"
IMPLEMENTER_HOME="$_implementer_scratch/home"
_implementer_no_proxy="${NO_PROXY:-${no_proxy:-}}"
_implementer_no_proxy="${_implementer_no_proxy:+$_implementer_no_proxy,}github.com,api.github.com"
IMPLEMENTER_NO_PUSH_ENV=(
  "HOME=$IMPLEMENTER_HOME"
  "GH_CONFIG_DIR=$_implementer_scratch/gh"
  GIT_ASKPASS=/bin/false
  SSH_ASKPASS=/bin/false
  GIT_TERMINAL_PROMPT=0
  GIT_SSH_COMMAND=/bin/false
  GIT_CONFIG_NOSYSTEM=1
  "GIT_AUTHOR_NAME=$(git -C "${top:-.}" config user.name 2>/dev/null || echo implementer)"
  "GIT_AUTHOR_EMAIL=$(git -C "${top:-.}" config user.email 2>/dev/null || echo implementer@localhost)"
  "GIT_COMMITTER_NAME=$(git -C "${top:-.}" config user.name 2>/dev/null || echo implementer)"
  "GIT_COMMITTER_EMAIL=$(git -C "${top:-.}" config user.email 2>/dev/null || echo implementer@localhost)"
  GIT_CONFIG_COUNT=2
  "GIT_CONFIG_KEY_0=url.no-push-from-implementer:///.pushInsteadOf"
  GIT_CONFIG_VALUE_0=
  GIT_CONFIG_KEY_1=credential.helper
  GIT_CONFIG_VALUE_1=
  "NO_PROXY=$_implementer_no_proxy"
  "no_proxy=$_implementer_no_proxy"
)

# Claude Code deny rules: they hold with --dangerously-skip-permissions too.
IMPLEMENTER_DENIED_TOOLS=(
  --disallowedTools
  "Bash(git push:*)"
  "Bash(git push)"
  "Bash(gh pr merge:*)"
  "Bash(gh api:*)"
  "Bash(git config:*)"
)
