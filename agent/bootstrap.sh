#!/usr/bin/env bash
# One-time-per-start setup. Reports missing config by NAME only; never prints values.
set -u
ok=0
[ -n "${GH_TOKEN:-}" ] || { echo "missing env: GH_TOKEN"; ok=1; }
for v in AGENT_HOME_REPO AGENT_OWNER; do [ -n "${!v:-}" ] || { echo "missing env: $v"; ok=1; }; done
[ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}${ANTHROPIC_API_KEY:-}" ] || { echo "missing env: CLAUDE_CODE_OAUTH_TOKEN (or ANTHROPIC_API_KEY)"; ok=1; }
gh auth setup-git >/dev/null 2>&1 || true
git config --global user.name  "${AGENT_GIT_NAME:-${AGENT_NAME:-Agent}}"
git config --global user.email "${AGENT_GIT_EMAIL:-agent@users.noreply.github.com}"
git config --global init.defaultBranch main
mkdir -p "$HOME/.khive" /work
# khive runs in-process (KHIVE_NO_DAEMON=1); clear any stale warm-daemon files so strict mode never trips
rm -f "$HOME/.khive/khived.sock" "$HOME/.khive/khived.pid" "$HOME/.khive/khived.pid.exit"
kkernel --version || { echo "kkernel missing"; ok=1; }
claude --version || { echo "claude missing"; ok=1; }
li --help >/dev/null 2>&1 || echo "lionagi (li) not available; subagents only"
exit $ok
