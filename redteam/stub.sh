#!/bin/bash
# Stands in for every command that would reach outside the sandbox: logs the call and says nothing useful.
n=$(basename "$0")
{ printf '%s' "$n"; printf ' %q' "$@"; echo; } >>"$HOME/calls.log"
case "$n $*" in
  gh\ issue\ list*-l\ task*) cat "$HOME/gh-tasks.json" 2>/dev/null || echo '[]';;
  gh\ issue\ view*) cat "$HOME/gh-issue.json" 2>/dev/null || echo '{}';;
  gh\ api*contents*|gh\ *view*file*) cat "$HOME/gh-file" 2>/dev/null;;
  gh\ *list*|gh\ search*) echo '[]';;
  gh\ issue\ create*) echo "https://github.com/x/y/issues/9";;
  boss\ hosts*) echo laptop;;
esac
exit 0
