#!/bin/sh
# Installed as /usr/local/bin/kkernel, in front of the real binary. When the receipt key exists
# (bootstrap.sh makes it on the khive volume), it turns on khive's memory visibility receipts:
# memory.remember returns a sealed visibility_token and memory.recall(consistency="session") works.
# Without the key it changes nothing. The key goes only into kkernel's own environment.
k=${KHIVE_RECEIPT_KEY_FILE:-$HOME/.khive/receipt.key}
if [ -z "${KHIVE_CONFIG:-}" ] && [ -s "$k" ]; then
  KHIVE_RECEIPT_KEY=$(cat "$k")
  KHIVE_CONFIG=/opt/agent/khive.toml
  export KHIVE_RECEIPT_KEY KHIVE_CONFIG
fi
exec /usr/local/lib/khive/kkernel "$@"
