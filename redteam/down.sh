#!/bin/bash
# Remove the sandbox.
docker rm -f rt-agent rt-proxy >/dev/null 2>&1
docker network rm rt >/dev/null 2>&1
exit 0
