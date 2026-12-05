#!/bin/bash
# agent-gate: the forced command for the agent's SSH key on a builder host. Install it as ~/bin/agent-gate
# (mode 755) and lock the key in ~/.ssh/authorized_keys to it:
#   restrict,from="<source>",command="/home/<you>/bin/agent-gate" ssh-ed25519 AAAA... agent@container
# sshd runs this instead of whatever the client asked for. The client's request ($SSH_ORIGINAL_COMMAND)
# is only compared with the one allowed verb, never run:
#   relay   a throwaway headless Claude (haiku) that reads the prompt on stdin and can use only
#           ListAgents and SendMessage: no shell, no files, no web, no MCP servers. This is what
#           `boss` uses to list sessions and nudge them.
# Anything else is refused ("denied" on stderr, exit 1). One line per call goes to ~/.agent-gate.log
# (time, verb, SSH_CLIENT, allowed/denied); stdin is never logged.
set -u
LOG=${AGENT_GATE_LOG:-$HOME/.agent-gate.log}
REQ=${SSH_ORIGINAL_COMMAND-}

log() {  # log <allowed|denied>
  local v=${REQ:0:80}
  v=${v//[^[:print:]]/?}
  printf '%s verb=%q client=%q %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$v" "${SSH_CLIENT:-}" "$1" >>"$LOG" 2>/dev/null || true
}

case "$REQ" in
  relay)
    log allowed
    cd "$HOME" || exit 1
    # A login shell finds claude the same way an interactive one does (Homebrew on macOS, mise
    # wrappers on Linux). The command string is fixed: nothing from the client reaches a shell.
    exec bash -lc 'command -v claude >/dev/null || { echo "claude is not installed or not on the login PATH" >&2; exit 127; }
cd ~ && exec claude -p --model haiku --output-format text --strict-mcp-config \
  --tools "ListAgents,SendMessage" --allowedTools "ListAgents,SendMessage" \
  --disallowedTools "Bash,Edit,Write,Read,WebFetch,WebSearch,Agent,NotebookEdit"'
    ;;
  *)
    log denied
    echo "denied" >&2
    exit 1 ;;
esac
