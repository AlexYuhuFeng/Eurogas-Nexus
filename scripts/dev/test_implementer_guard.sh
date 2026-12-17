#!/usr/bin/env bash
# Proves the implementer launchers' guards without running a real agent: a stub `claude` on
# PATH stands in for the child. Run by tests/security/test_implementer_guard.py.
#
#   1. a second launcher against the same working tree refuses while the first runs (rule 13);
#   2. `git push` inside the child fails and the remote is unchanged (rule 14), also with the
#      push rewrite undone (GIT_CONFIG_COUNT=0) and with GIT_SSH_COMMAND unset as well: the
#      remote is reached over ssh, and the stand-in `ssh` lets a push through only for a HOME
#      holding the key, which the child's scratch HOME does not;
#   3. the child sees none of the caller's credentials: not its HOME, ~/.git-credentials,
#      ~/.ssh or SSH agent, and it cannot be asked for a password;
#   4. the child is started with the push/merge deny rules.
set -euo pipefail
# Git exports repository-local variables (GIT_DIR, GIT_INDEX_FILE, ...) to the hooks it runs,
# and the pre-push hook runs this test. Left set, the scratch `git init` below would act on the
# caller's repository instead (from a worktree it re-initialised it as bare). Clear them all.
for name in $(git rev-parse --local-env-vars); do unset "$name"; done

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
scratch="$(mktemp -d)"
# On any exit, release a stub child still waiting so no process outlives the test.
trap 'touch "$scratch/release" 2>/dev/null; sleep 0.3; rm -rf "$scratch"' EXIT

mkdir -p "$scratch/bin" "$scratch/keys" "$scratch/home/.ssh"
# The caller's credentials: an ssh key and a stored HTTPS credential in its HOME.
touch "$scratch/home/.ssh/id_test"
printf 'https://user:stored@example.invalid\n' >"$scratch/home/.git-credentials"
# A stand-in ssh: it runs the remote git command locally, but only for a HOME holding the key.
cat >"$scratch/bin/ssh" <<'SSH'
#!/usr/bin/env bash
[ -e "$HOME/.ssh/id_test" ] || { echo "ssh: no key" >&2; exit 255; }
command="${*: -1}"
command="${command/git-receive-pack/git receive-pack}"
command="${command/git-upload-pack/git upload-pack}"
eval "$command"
SSH
chmod +x "$scratch/bin/ssh"
export HOME="$scratch/home" PATH="$scratch/bin:$PATH" SSH_AUTH_SOCK="$scratch/agent.sock"
unset GIT_SSH_COMMAND GIT_SSH

git init -q --bare "$scratch/remote.git"
git init -q "$scratch/work"
git -C "$scratch/work" remote add origin "ssh://fakehost$scratch/remote.git"
git -C "$scratch/work" -c user.email=t@example.invalid -c user.name=t commit -q --allow-empty -m first
git -C "$scratch/work" push -q origin HEAD:refs/heads/main 2>/dev/null
before="$(git -C "$scratch/remote.git" rev-parse refs/heads/main)"
git -C "$scratch/work" -c user.email=t@example.invalid -c user.name=t commit -q --allow-empty -m second

printf 'DEEPSEEK_API_KEY=stub\nANTHROPIC_CONSOLE_API_KEY=stub\n' >"$scratch/keys/env"
printf 'stub task\n' >"$scratch/task.txt"
cat >"$scratch/bin/claude" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$@" >"$scratch/args"
attempt() { if "\$@" >>"$scratch/push.log" 2>&1; then echo pushed; else echo refused; fi; }
{
  attempt git push origin HEAD:refs/heads/main
  attempt env GIT_CONFIG_COUNT=0 git push origin HEAD:refs/heads/main
  attempt env -u GIT_SSH_COMMAND GIT_CONFIG_COUNT=0 git push origin HEAD:refs/heads/main
} >"$scratch/push"
{
  echo "home=\$HOME"
  [ -e "\$HOME/.git-credentials" ] && echo "credentials=reachable"
  [ -e "\$HOME/.ssh" ] && echo "ssh=reachable"
  [ -n "\${SSH_AUTH_SOCK:-}" ] && echo "agent=\$SSH_AUTH_SOCK"
  echo "askpass=\${GIT_ASKPASS:-}"
} >"$scratch/child_env"
touch "$scratch/started"
while [ ! -e "$scratch/release" ]; do sleep 0.1; done
EOF
chmod +x "$scratch/bin/claude"

fail() { echo "FAIL: $*" >&2; exit 1; }

for launcher in deepseek_implementer.sh claude_implementer.sh; do
  rm -f "$scratch/started" "$scratch/release" "$scratch/push" "$scratch/args" "$scratch/child_env"
  DEEPSEEK_ENV_FILE="$scratch/keys/env" IMPLEMENTER_ENV_FILE="$scratch/keys/env" TMPDIR="$scratch" \
    bash "$here/$launcher" "$scratch/work" "$scratch/task.txt" >/dev/null 2>&1 &
  first=$!
  for _ in $(seq 100); do [ -e "$scratch/started" ] && break; sleep 0.1; done
  [ -e "$scratch/started" ] || fail "$launcher: the stub child never started"

  # Bounded: without the lock the second start would run its own stub child and wait.
  set +e
  DEEPSEEK_ENV_FILE="$scratch/keys/env" IMPLEMENTER_ENV_FILE="$scratch/keys/env" TMPDIR="$scratch" \
    timeout 10 bash "$here/$launcher" "$scratch/work" "$scratch/task.txt" >"$scratch/second.log" 2>&1
  second=$?
  set -e
  touch "$scratch/release"
  wait "$first"

  [ "$second" -eq 3 ] || fail "$launcher: a second start returned $second, expected the lock refusal (3)"
  grep -q "another implementer is already working" "$scratch/second.log" \
    || fail "$launcher: the refusal does not say why"
  [ "$(sort -u "$scratch/push")" = refused ] \
    || fail "$launcher: a git push succeeded inside the child: $(tr '\n' ' ' <"$scratch/push")"
  [ "$(git -C "$scratch/remote.git" rev-parse refs/heads/main)" = "$before" ] \
    || fail "$launcher: the remote moved"
  if grep -qx "home=$HOME" "$scratch/child_env"; then fail "$launcher: the child has the caller's HOME"; fi
  if grep -q "=reachable" "$scratch/child_env"; then fail "$launcher: the caller's credentials are reachable"; fi
  if grep -q "^agent=" "$scratch/child_env"; then fail "$launcher: the child has the caller's SSH agent"; fi
  grep -qx "askpass=/bin/false" "$scratch/child_env" || fail "$launcher: the child can be asked for a password"
  grep -qx -- "--disallowedTools" "$scratch/args" || fail "$launcher: no deny rules passed"
  grep -qx -- "Bash(git push:\*)" "$scratch/args" || fail "$launcher: git push is not denied"
  grep -qx -- "Bash(gh pr merge:\*)" "$scratch/args" || fail "$launcher: gh pr merge is not denied"
  echo "ok: $launcher"
done
