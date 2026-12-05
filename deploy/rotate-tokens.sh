#!/usr/bin/env bash
# Rotate the agent's GitHub tokens. Run it yourself, in bash, on the box that hosts the agent:
#   bash deploy/rotate-tokens.sh          # GH_TOKEN, plus the deploy token if AGENT_DEPLOY_REPO is set
#   bash deploy/rotate-tokens.sh gh       # only GH_TOKEN in agent.env
#   bash deploy/rotate-tokens.sh deploy   # only the deploy-token repo secret (needs AGENT_DEPLOY_REPO)
# Make the tokens first: docs/security/tokens.md has the click-by-click steps.
# Each token is read with hidden input and checked for reach before anything is saved. Nothing prints a
# token: only names, lengths and check results. GH_TOKEN is checked with the new token itself; the repo
# secret is set with your own `gh auth login` session, which needs admin on the home repo.
# Settings (env): AGENT_ENV_FILE (default ./agent.env), AGENT_HOME_REPO (default: from the env file),
# AGENT_DEPLOY_REPO (your ops/deploy repo, if you auto-deploy from Actions; the agent's token must not see
# it), AGENT_DEPLOY_SECRET (default DEPLOY_TOKEN), ROTATE_NO_RESTART=1 (don't recreate the container).
set -euo pipefail
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin"
cd "$(dirname "$0")/.."
ENV_FILE=${AGENT_ENV_FILE:-$PWD/agent.env}
HOME_REPO=${AGENT_HOME_REPO:-$(grep -s '^AGENT_HOME_REPO=' "$ENV_FILE" | tail -1 | cut -d= -f2- || true)}
DEPLOY_REPO=${AGENT_DEPLOY_REPO:-}
DEPLOY_SECRET=${AGENT_DEPLOY_SECRET:-DEPLOY_TOKEN}
WHAT=${1:-all}
case "$WHAT" in all|gh|deploy) ;; *) echo "usage: $0 [all|gh|deploy]" >&2; exit 2 ;; esac
[ -n "$HOME_REPO" ] || { echo "STOP: set AGENT_HOME_REPO (owner/repo)" >&2; exit 1; }
[ "$WHAT" != deploy ] || [ -n "$DEPLOY_REPO" ] || { echo "STOP: set AGENT_DEPLOY_REPO (owner/repo) for the deploy token" >&2; exit 1; }

summary=()
note() { summary+=("$1"); echo "   $1"; }
die() { echo "STOP: $1" >&2; exit 1; }

# ask <VAR> <prompt>: hidden input, refuses empty (3 tries) and anything that isn't a plain token.
ask() {
  local _v="" _i
  for _i in 1 2 3; do
    read -rsp "$2" _v || true; echo
    _v=$(printf '%s' "$_v" | tr -d '[:space:]')
    if [ -z "$_v" ]; then echo "   Empty; paste the token (input is hidden)."; continue; fi
    case "$_v" in *[!A-Za-z0-9_]*) echo "   That doesn't look like a GitHub token; try again."; _v=""; continue ;; esac
    break
  done
  [ -n "$_v" ] || die "no token given; nothing changed"
  case "$_v" in github_pat_*) ;; *) echo "   Warning: not a fine-grained token (github_pat_...). Classic tokens can't be narrowed." ;; esac
  printf -v "$1" '%s' "$_v"
}

# http_status <token> <gh api args...>: prints the HTTP status of one API call (000 if gh couldn't say).
http_status() {
  local t=$1; shift
  { GH_TOKEN="$t" gh api -i "$@" 2>/dev/null || true; } | awk 'NR==1 {print $2; found=1} END {if (!found) print "000"}'
}

own_gh() { env -u GH_TOKEN -u GITHUB_TOKEN gh "$@"; }

if [ "$WHAT" != deploy ]; then
  [ -f "$ENV_FILE" ] || die "$ENV_FILE not found"
  n=$(grep -c '^GH_TOKEN=' "$ENV_FILE" || true)
  [ "$n" = 1 ] || die "$ENV_FILE has $n GH_TOKEN= lines (expected exactly 1); fix it by hand first"
  echo "1) The agent's GH_TOKEN (fine-grained, see docs/security/tokens.md, part 1)"
  ask NEW_GH "   Paste the new GH_TOKEN: "
  echo "   Checking its reach (length ${#NEW_GH})..."
  if ! push=$(GH_TOKEN="$NEW_GH" gh api "repos/$HOME_REPO" -q .permissions.push 2>"${TMPDIR:-/tmp}/rotate-tokens.err"); then
    why=$(grep -o 'HTTP [0-9]*' "${TMPDIR:-/tmp}/rotate-tokens.err" | head -1); rm -f "${TMPDIR:-/tmp}/rotate-tokens.err"
    die "the token can't read $HOME_REPO (${why:-no answer from gh}). Usually: it's the deploy token, Resource owner isn't the home repo's owner, or $HOME_REPO isn't in its Selected repositories. Nothing changed"
  fi
  rm -f "${TMPDIR:-/tmp}/rotate-tokens.err"
  # GitHub may report your account's role in .permissions, so the write probe below decides: creating a ref
  # with an all-zero sha is 403 without Contents write and 422 (bad object, nothing created) with it.
  probe=$(http_status "$NEW_GH" -X POST "repos/$HOME_REPO/git/refs" -f ref=refs/heads/rotate-tokens-probe \
    -f sha=0000000000000000000000000000000000000000)
  [ "$probe" = 403 ] || die "the token can write contents on $HOME_REPO (probe HTTP $probe); make it Contents: Read. Nothing changed"
  note "$HOME_REPO: read ok, .permissions.push=$push, contents write refused (HTTP 403): ok"
  if [ -n "$DEPLOY_REPO" ]; then
    s=$(http_status "$NEW_GH" "repos/$DEPLOY_REPO")
    [ "$s" = 404 ] || die "the token can see $DEPLOY_REPO (HTTP $s); remove it from the token's repositories. Nothing changed"
    note "$DEPLOY_REPO: not visible (HTTP 404): ok"
  fi
  GH_TOKEN="$NEW_GH" gh issue list -R "$HOME_REPO" -L 1 >/dev/null 2>&1 || die "gh issue list -R $HOME_REPO failed with the token; nothing changed"
  note "gh issue list -R $HOME_REPO: ok"
  s=$(http_status "$NEW_GH" "repos/$HOME_REPO/actions/runs?per_page=1")
  [ "$s" = 200 ] && note "Actions read on $HOME_REPO: ok" || note "Warning: Actions read on $HOME_REPO gave HTTP $s (gh pr checks may fail)"

  # Replace only the GH_TOKEN line. The token goes into sed through a 600 script file, never argv.
  before=$(grep -v '^GH_TOKEN=' "$ENV_FILE" | cksum); lines=$(wc -l <"$ENV_FILE")
  tmp=$(mktemp -d); chmod 700 "$tmp"; trap 'rm -rf "$tmp"' EXIT
  ( umask 077; printf 's/^GH_TOKEN=.*/GH_TOKEN=%s/\n' "$NEW_GH" >"$tmp/s.sed" )
  if sed --version >/dev/null 2>&1; then sed -i -f "$tmp/s.sed" "$ENV_FILE"; else sed -i "" -f "$tmp/s.sed" "$ENV_FILE"; fi
  rm -f "$tmp/s.sed"
  chmod 600 "$ENV_FILE"
  [ "$(grep -v '^GH_TOKEN=' "$ENV_FILE" | cksum)" = "$before" ] && [ "$(wc -l <"$ENV_FILE")" = "$lines" ] \
    || die "other lines of $ENV_FILE changed; check it by hand"
  got=$(grep '^GH_TOKEN=' "$ENV_FILE" | cut -d= -f2-)
  [ "$got" = "$NEW_GH" ] || die "GH_TOKEN in $ENV_FILE doesn't match what you pasted; check it by hand"
  note "GH_TOKEN written to $ENV_FILE (length ${#got}, mode 600, other lines unchanged)"
  unset got NEW_GH
fi

if [ "$WHAT" != gh ] && [ -n "$DEPLOY_REPO" ]; then
  echo "2) $DEPLOY_SECRET (fine-grained, see docs/security/tokens.md, part 2)"
  own_gh auth status >/dev/null 2>&1 || die "your own gh isn't logged in (gh auth login); it sets the repo secret"
  ask NEW_DEPLOY "   Paste the new $DEPLOY_SECRET: "
  echo "   Checking its reach (length ${#NEW_DEPLOY})..."
  wf=$(GH_TOKEN="$NEW_DEPLOY" gh api "repos/$DEPLOY_REPO/actions/workflows" -q '.workflows[].path' 2>/dev/null) \
    || die "the token can't list $DEPLOY_REPO's workflows; nothing changed"
  note "$DEPLOY_REPO workflows visible ($(printf '%s\n' "$wf" | grep -c .)): ok"
  s=$(http_status "$NEW_DEPLOY" "repos/$HOME_REPO")
  [ "$s" = 404 ] && note "$HOME_REPO: not visible to it (HTTP 404): ok" \
    || note "Warning: it can see $HOME_REPO (HTTP $s); Only select repositories should be $DEPLOY_REPO alone"
  printf '%s' "$NEW_DEPLOY" | own_gh secret set "$DEPLOY_SECRET" -R "$HOME_REPO" >/dev/null \
    || die "gh secret set $DEPLOY_SECRET -R $HOME_REPO failed"
  note "$DEPLOY_SECRET set on $HOME_REPO (length ${#NEW_DEPLOY}, sent on stdin)"
  unset NEW_DEPLOY
fi

[ "$WHAT" = all ] && [ -z "$DEPLOY_REPO" ] && note "No deploy token handled (AGENT_DEPLOY_REPO not set)"

# Recreate the agent so it reads the new env (a plain restart doesn't). Only when GH_TOKEN changed.
if [ "$WHAT" = deploy ]; then :
elif [ "${ROTATE_NO_RESTART:-}" = 1 ]; then
  note "Restart skipped (ROTATE_NO_RESTART=1); recreate it with: docker compose -f deploy/compose.yaml up -d"
elif docker compose -f deploy/compose.yaml up -d >/dev/null 2>&1; then
  note "Agent recreated with the new env"
else
  note "Recreate failed: run  docker compose -f deploy/compose.yaml up -d"
fi

echo
echo "Summary (names and lengths only):"
for l in ${summary[@]+"${summary[@]}"}; do echo " - $l"; done
echo "Now delete the old tokens at https://github.com/settings/personal-access-tokens"
