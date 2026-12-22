#!/usr/bin/env bash
# One-time-per-start setup. Reports missing config by NAME only; never prints values.
set -u
ok=0
[ -n "${GH_TOKEN:-}" ] || { echo "missing env: GH_TOKEN"; ok=1; }
for v in AGENT_HOME_REPO AGENT_OWNER; do [ -n "${!v:-}" ] || { echo "missing env: $v"; ok=1; }; done
[ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}${ANTHROPIC_API_KEY:-}" ] || { echo "missing env: CLAUDE_CODE_OAUTH_TOKEN (or ANTHROPIC_API_KEY)"; ok=1; }
# No git credential helper: the agent never pushes, and its GH_TOKEN has no Contents write (docs/security/tokens.md).
git config --global user.name  "${AGENT_GIT_NAME:-${AGENT_NAME:-Agent}}"
git config --global user.email "${AGENT_GIT_EMAIL:-agent@users.noreply.github.com}"
git config --global init.defaultBranch main
mkdir -p "$HOME/.khive" /work
# khive runs in-process (KHIVE_NO_DAEMON=1); clear any stale warm-daemon files so strict mode never trips
rm -f "$HOME/.khive/khived.sock" "$HOME/.khive/khived.pid" "$HOME/.khive/khived.pid.exit"
# khive follows its latest stable release, and a new one may migrate the databases with no way back. So copy them
# before anything opens them with it. No copy, no start: the old data is still untouched at that point.
"${AGENT_HOME:-/opt/agent}/khive-backup.sh" || {
  echo "khive: backup before upgrade failed; not starting"; ok=1
  "${AGENT_HOME:-/opt/agent}/notify.sh" --key khive-backup "The agent is paused: khive was upgraded but its databases couldn't be backed up first. Logs: docker logs agent-agent-1" || true
}
# khive memory visibility receipts: one 32-byte signing key, made once, kept on the khive volume.
# kkernel.sh picks it up; it is never printed. Replacing it invalidates receipts already issued.
if [ ! -s "$HOME/.khive/receipt.key" ]; then
  ( umask 077; head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n' > "$HOME/.khive/receipt.key" )
  echo "khive: made a memory receipt key"
fi
# Skills (ACL and friends) into ~/.claude/skills, where every claude -p here finds them.
"${AGENT_HOME:-/opt/agent}/install-skills.sh" || echo "skills: install failed (the agent still runs, without them)"
kkernel --version || { echo "kkernel missing"; ok=1; }
claude --version || { echo "claude missing"; ok=1; }
li --help >/dev/null 2>&1 || echo "lionagi (li) not available; subagents only"
exit $ok
