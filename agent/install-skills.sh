#!/usr/bin/env bash
# Copy the skills baked into the image (/opt/agent/skills/<name>/SKILL.md) into Claude Code's personal skills
# folder. ~/.claude is a volume, so the image can't put them there itself; bootstrap.sh runs this at each start,
# so a redeploy brings the new version. Only the named skill folders are replaced; nothing else is touched.
# Usage: install-skills.sh [src] [dest]
set -u
src=${1:-/opt/agent/skills}
dest=${2:-$HOME/.claude/skills}
[ -d "$src" ] || { echo "skills: none bundled"; exit 0; }
mkdir -p "$dest" || exit 1
rc=0
for d in "$src"/*/; do
  [ -f "${d}SKILL.md" ] || continue
  name=$(basename "$d")
  case $name in *[!A-Za-z0-9._-]*|.*) echo "skills: skipped odd name"; continue ;; esac
  rm -rf "${dest:?}/${name:?}"
  if cp -R "$d" "$dest/$name"; then echo "skills: $name"; else echo "skills: $name failed"; rc=1; fi
done
exit $rc
