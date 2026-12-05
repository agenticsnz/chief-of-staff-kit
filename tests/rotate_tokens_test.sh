#!/usr/bin/env bash
# deploy/rotate-tokens.sh tests, with dummy tokens, a temp env file and stub gh and docker. The gh stub
# answers by which token is in GH_TOKEN, logs its argv (no token may appear there), keeps the secret it gets.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
S=$(mktemp -d); mkdir -p "$S/bin"
cat >"$S/bin/gh" <<'STUB'
#!/usr/bin/env bash
echo "gh $*" >>"$STUB_DIR/argv"
t=${GH_TOKEN:-own}
st() { echo "HTTP/2.0 $1 X"; echo; echo '{}'; [ "$1" -lt 400 ]; }
case "$t:$*" in
  own:"auth status") exit 0 ;;
  own:"secret set DEPLOY_TOKEN -R o/home") cat >"$STUB_DIR/secret"; exit 0 ;;
  github_pat_DEPLOY*:"api repos/o/ops/actions/workflows -q .workflows[].path") echo .github/workflows/deploy.yml ;;
  github_pat_DEPLOY*:"api -i repos/o/home") st 404 ;;
  *BLIND*:"api repos/o/home -q .permissions.push") echo "gh: Not Found (HTTP 404)" >&2; exit 1 ;;
  *:"api repos/o/home -q .permissions.push") echo false ;;
  *:"api -i -X POST repos/o/home/git/refs"*) case "$t" in *WIDE*) st 422 ;; *) st 403 ;; esac ;;
  *:"api -i repos/o/ops") case "$t" in *OPSY*) st 200 ;; *) st 404 ;; esac ;;
  *:"issue list -R o/home -L 1") exit 0 ;;
  *:"api -i repos/o/home/actions/runs?per_page=1") st 200 ;;
  *) echo "gh stub: unexpected $t $*" >&2; exit 1 ;;
esac
STUB
printf '#!/bin/sh\necho "docker $*" >>"$STUB_DIR/docker"\n' >"$S/bin/docker"
chmod +x "$S/bin/gh" "$S/bin/docker"
export STUB_DIR="$S" PATH="$S/bin:$PATH"
ENVF="$S/agent.env"
reset() {
  rm -f "$S/argv" "$S/secret" "$S/docker"
  printf '%s\n' 'CLAUDE_CODE_OAUTH_TOKEN=sk-x/y&z\1' 'GH_TOKEN=github_pat_OLD' 'AGENT_HOME_REPO=o/home' '# GH_TOKEN=comment' 'AGENT_X=a=b' >"$ENVF"
  chmod 640 "$ENVF"
}
run() { AGENT_ENV_FILE="$ENVF" bash "$here/../deploy/rotate-tokens.sh" "$@" 2>&1; }
fail=0
ok() { echo "ok   $1"; }; bad() { echo "FAIL $1"; fail=1; }
mode() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }

# Happy path: both tokens (home repo read from the env file), pasted with stray whitespace.
reset; orig=$(grep -v '^GH_TOKEN=' "$ENVF")
out=$(printf ' github_pat_NEW1 \n github_pat_DEPLOY1\n' | AGENT_DEPLOY_REPO=o/ops run); rc=$?
[ $rc -eq 0 ] && ok "both tokens: exit 0" || bad "both tokens rc=$rc: $out"
[ "$(grep '^GH_TOKEN=' "$ENVF")" = "GH_TOKEN=github_pat_NEW1" ] && ok "GH_TOKEN replaced, whitespace trimmed" || bad "GH_TOKEN line"
[ "$(grep -v '^GH_TOKEN=' "$ENVF")" = "$orig" ] && ok "other lines untouched (incl. / & \\ and a commented GH_TOKEN)" || bad "other lines changed"
[ "$(mode "$ENVF")" = 600 ] && ok "env file mode 600" || bad "mode $(mode "$ENVF")"
[ "$(cat "$S/secret")" = github_pat_DEPLOY1 ] && ok "secret set from stdin" || bad "secret not set"
grep -q 'github_pat_' "$S/argv" && bad "a token reached gh's argv" || ok "no token in any argv"
grep -q 'github_pat_' <<<"$out" && bad "a token was printed" || ok "no token in the output"
grep -q 'compose -f deploy/compose.yaml up -d' "$S/docker" && ok "agent recreated" || bad "no recreate"

# Refusals leave the env file as it was and set no secret.
refuse() { # <label> <stdin> [args]
  local label=$1 input=$2; shift 2
  reset; local before; before=$(cksum <"$ENVF")
  out=$(printf "$input" | AGENT_DEPLOY_REPO=o/ops run "$@"); rc=$?
  [ $rc -ne 0 ] && [ "$(cksum <"$ENVF")" = "$before" ] && [ ! -e "$S/secret" ] && ok "refused: $label" || bad "$label (rc=$rc): $out"
  grep -q 'github_pat_' <<<"$out" && bad "$label printed a token" || true
}
refuse "empty input, three times" '\n\n\n'
refuse "not a token (sed metacharacters)" 'abc/def&\nabc def\\1\n%s\n' 'x'
refuse "token with contents write" 'github_pat_WIDE\n'
refuse "token that can see the deploy repo" 'github_pat_OPSY\n'
refuse "bad mode" '' bogus
refuse "token that can't read the home repo" 'github_pat_BLIND\n'
grep -q "can't read o/home (HTTP 404)" <<<"$out" && ok "says why it can't read the home repo" || bad "no HTTP status: $out"

# No deploy repo: GH_TOKEN only, no secret; deploy mode refuses.
reset; out=$(printf 'github_pat_NEW2\n' | ROTATE_NO_RESTART=1 run); rc=$?
[ $rc -eq 0 ] && [ ! -e "$S/secret" ] && grep -q '^GH_TOKEN=github_pat_NEW2$' "$ENVF" && ok "no deploy repo: GH_TOKEN only" || bad "no deploy repo rc=$rc: $out"
[ ! -e "$S/docker" ] && ok "ROTATE_NO_RESTART skips the recreate" || bad "recreated anyway"
reset; out=$(printf 'github_pat_DEPLOY2\n' | run deploy); rc=$?
[ $rc -ne 0 ] && ok "deploy mode needs AGENT_DEPLOY_REPO" || bad "deploy without repo rc=$rc"

rm -rf "$S"
exit $fail
