#!/usr/bin/env bash
# shellcheck disable=SC2034  # out and rc are read inside check's eval
# install-skills.sh: copies bundled skills into the Claude skills folder, replaces only those, leaves others alone.
set -u
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails+1)); fi; }

mkdir -p "$t/src/acl/scripts" "$t/src/notaskill" "$t/dest/acl" "$t/dest/mine"
printf -- '---\nname: acl\n---\nnew\n' >"$t/src/acl/SKILL.md"
echo 'print(1)' >"$t/src/acl/scripts/acl_check.py"
echo 'stale' >"$t/dest/acl/old.txt"
echo 'keep' >"$t/dest/mine/SKILL.md"
out=$("$here/../agent/install-skills.sh" "$t/src" "$t/dest"); rc=$?
check "exit 0" '[ "$rc" = 0 ]'
check "skill copied with its files" '[ -f "$t/dest/acl/SKILL.md" ] && [ -f "$t/dest/acl/scripts/acl_check.py" ]'
check "old copy replaced, not merged" '[ ! -e "$t/dest/acl/old.txt" ] && grep -q new "$t/dest/acl/SKILL.md"'
check "other skills left alone" 'grep -q keep "$t/dest/mine/SKILL.md"'
check "folders without SKILL.md skipped" '[ ! -e "$t/dest/notaskill" ]'
check "says what it installed" '[ "$out" = "skills: acl" ]'
out=$("$here/../agent/install-skills.sh" "$t/missing" "$t/dest2"); rc=$?
check "nothing bundled is fine" '[ "$rc" = 0 ] && [ "$out" = "skills: none bundled" ]'
exit $((fails > 0))
