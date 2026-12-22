#!/usr/bin/env bash
# Copy every khive database when the kkernel version has changed since the last start; do nothing otherwise.
# Copies go to ~/.khive/backups/<time>-before-<new version>/, laid out as in ~/.khive; the newest 3 are kept.
# To go back: stop the agent, put the copies back (removing the matching -wal and -shm files), and build with
# --build-arg KHIVE_VERSION=<old version>. The old version is in the copy's from-version file.
# Versions before 0.28.0 also need --build-arg KHIVE_FEATURES= (empty).
set -uo pipefail
dir="${KHIVE_DIR:-$HOME/.khive}"; mark="$dir/.kkernel-version"
new=$(kkernel --version | awk '{print $2}')
[[ "$new" =~ ^[0-9][0-9A-Za-z.+-]*$ ]] || { echo "khive-backup: can't read the kkernel version" >&2; exit 1; }
old=$(cat "$mark" 2>/dev/null || echo unknown)
[ "$old" = "$new" ] && exit 0
umask 077
to="$dir/backups/$(date -u +%Y%m%dT%H%M%SZ)-before-$new"
python3 - "$dir" "$to.part" <<'PY' || { rm -rf "$to.part"; exit 1; }
import pathlib, sqlite3, sys
src, to = map(pathlib.Path, sys.argv[1:])
n = 0
for db in sorted(src.rglob("*.db")):
    if (src / "backups") in db.parents:
        continue
    out = to / db.relative_to(src)
    out.parent.mkdir(parents=True, exist_ok=True)
    # VACUUM INTO, as khive's own backup design does (ADR-100): one consistent copy, WAL included
    con = sqlite3.connect(db, timeout=60)
    con.execute("VACUUM INTO ?", (str(out),))
    con.close()
    con = sqlite3.connect(out)
    if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        sys.exit(f"khive-backup: the copy of {db.name} is damaged")
    con.close()
    n += 1
print(f"khive-backup: copied {n} database(s)")
PY
if [ -d "$to.part" ]; then   # absent when there were no databases yet
  echo "$old" > "$to.part/from-version" && mv "$to.part" "$to" || exit 1
  find "$dir/backups" -mindepth 1 -maxdepth 1 -type d | sort -r | tail -n +4 | while read -r d; do rm -rf "$d"; done
fi
echo "$new" > "$mark" && echo "khive: $old -> $new"
