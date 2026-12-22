#!/usr/bin/env bash
# khive-backup.sh: a consistent copy of every database when the kkernel version changes, and only then.
# shellcheck disable=SC2034  # check() reads b and rc through eval
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd); t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
export KHIVE_DIR="$t/khive" PATH="$t/bin:$PATH"; mkdir -p "$t/bin" "$KHIVE_DIR/slack"
fails=0
check() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails+1)); fi; }
version() { printf '#!/bin/sh\necho "kkernel %s (revision x, built y)"\n' "$1" > "$t/bin/kkernel"; chmod +x "$t/bin/kkernel"; }
db() { python3 -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute(sys.argv[2]).fetchall()); c.commit()' "$@"; }
run() { "$root/agent/khive-backup.sh" >"$t/out" 2>&1; }
copies() { find "$KHIVE_DIR/backups" -mindepth 1 -maxdepth 1 2>/dev/null | wc -l | tr -d ' '; }

version 1.0.0; run
check "a fresh install starts, with nothing to copy" '[ $? -eq 0 ] && [ "$(copies)" = 0 ] && [ "$(cat "$KHIVE_DIR/.kkernel-version")" = 1.0.0 ]'
for f in khive.db slack/khive.db places/group-a/khive.db places/orders-a/khive.db; do
  mkdir -p "$(dirname "$KHIVE_DIR/$f")"
  db "$KHIVE_DIR/$f" "PRAGMA journal_mode=WAL" >/dev/null; db "$KHIVE_DIR/$f" "CREATE TABLE t(x)" >/dev/null
  db "$KHIVE_DIR/$f" "INSERT INTO t VALUES ('$f')" >/dev/null
done
run; check "the same version copies nothing" '[ "$(copies)" = 0 ]'
version 1.1.0; run; rc=$?
b=$(find "$KHIVE_DIR/backups" -name '*-before-1.1.0')
check "a new version copies every database" '[ $rc -eq 0 ] && [ "$(db "$b/khive.db" "SELECT x FROM t")" = "[('"'khive.db'"',)]" ] && [ "$(db "$b/slack/khive.db" "SELECT x FROM t")" = "[('"'slack/khive.db'"',)]" ] && [ "$(find "$b/places" -name khive.db | wc -l | tr -d " ")" = 2 ]'
check "and says which version they came from" '[ "$(cat "$b/from-version")" = 1.0.0 ]'
version 1.2.0; echo "not a database" > "$KHIVE_DIR/slack/khive.db"; rm -f "$KHIVE_DIR"/slack/khive.db-*
run; rc=$?
check "a copy that fails is an error, leaves no half copy, and is retried" '[ $rc -ne 0 ] && [ "$(copies)" = 1 ] && [ "$(cat "$KHIVE_DIR/.kkernel-version")" = 1.1.0 ]'
rm "$KHIVE_DIR/slack/khive.db"
for v in 1.2.0 1.3.0 1.4.0; do sleep 1; version $v; run; done
check "the newest 3 copies are kept" '[ "$(copies)" = 3 ] && [ ! -e "$b" ]'
printf '#!/bin/sh\nexit 1\n' > "$t/bin/kkernel"; run
check "an unreadable version is an error" '[ $? -ne 0 ]'
exit $((fails > 0))
