# Chief-of-staff agent. khive (kkernel) for memory/graph/comm, Claude Code for the brain,
# lionagi for multi-agent flows, gh for the work queue.
# khive is the one thing not pinned: every build takes its latest stable release. The build tests it
# (tests/khive_smoke.py), so a release that breaks the agent fails here and the running container stays as it is.
# To hold a version for a while: --build-arg KHIVE_VERSION=0.28.0
ARG KHIVE_VERSION=stable

# rust 1.100.1 (rust:1-bookworm); pinned by digest, bump deliberately
FROM rust:1-bookworm@sha256:e8e9a26557403bec5a37ba8b0c3f57ec0992f984ade7dee820071ab418a86b85 AS kkernel
ARG KHIVE_VERSION
RUN apt-get update && apt-get install -y --no-install-recommends clang cmake jq pkg-config && rm -rf /var/lib/apt/lists/*
# crates.io's own list of releases. Docker re-reads it on every build, so a new release rebuilds what's below it and
# nothing else does. Stable = the highest version that isn't yanked or a pre-release.
ADD https://index.crates.io/kk/er/kkernel /khive-releases
# The packs mcp.json asks for (kg is always in). khive links no others by default since 0.28.0.
ARG KHIVE_FEATURES=pack-memory,pack-comm,pack-gtd,pack-schedule,pack-knowledge
RUN v="${KHIVE_VERSION}" \
 && if [ "$v" = stable ]; then v=$(jq -r 'select(.yanked | not) | .vers | select(test("^[0-9.]+$"))' /khive-releases | sort -V | tail -n 1); fi \
 && test -n "$v" && echo "khive $v" \
 && cargo install kkernel --version "$v" --locked --root /out --features "${KHIVE_FEATURES}" \
 && curl -fsSL "https://raw.githubusercontent.com/ohdearquant/khive/v$v/LICENSE" -o /out/LICENSE

# node 24.23.0 (node:24-bookworm-slim); pinned by digest
FROM node:24-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq tini python3 openssh-client procps \
 && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /usr/share/keyrings/gh.gpg \
 && echo "deb [signed-by=/usr/share/keyrings/gh.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/gh.list \
 && apt-get update && apt-get install -y --no-install-recommends gh \
 && rm -rf /var/lib/apt/lists/*
RUN npm install -g @anthropic-ai/claude-code@2.1.337 && npm cache clean --force
# uv 0.13.13
COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /usr/local/bin/uv
COPY --from=kkernel /out/bin/kkernel /usr/local/lib/khive/kkernel
# khive by Haiyang Li (github.com/ohdearquant/khive), Apache-2.0: licence travels with the binary
COPY --from=kkernel /out/LICENSE /usr/share/doc/khive/LICENSE

# .peerlink-private is the mount point of peerlink's own volume (keys, peer tokens, task store); made here so
# a fresh volume starts owned by node and mode 700. Only the peerlink container mounts it.
RUN mkdir -p /work /home/node/.agent /home/node/.khive /home/node/.lattice /home/node/.claude /home/node/.peerlink-private \
 && chown -R node:node /work /home/node && chmod 700 /home/node/.peerlink-private
USER node
# Claude Code's own config file goes inside ~/.claude, which is a volume. By default it's beside it, and every new container lost it.
ENV PATH=/home/node/.local/bin:$PATH HOME=/home/node KHIVE_NO_DAEMON=1 CLAUDE_CONFIG_DIR=/home/node/.claude
RUN uv tool install lionagi==1.3.0
# peerlink: the agent's A2A front door (a2a-sdk is Apache-2.0, a2aproject/a2a-python). The same venv runs the
# web chat and Slack front ends (slack_sdk is MIT, slackapi/python-slack-sdk).
RUN uv venv -q /home/node/.peerlink && uv pip install -q --python /home/node/.peerlink/bin/python \
      "a2a-sdk[http-server,sqlite]==1.4.0" uvicorn==0.55.0 httpx==0.29.0 "pyjwt[crypto]==2.15.1" cryptography==51.0.1 \
      slack_sdk==3.52.0
COPY --chown=node:node agent/ /opt/agent/
USER root
# Skills the agent can use, pinned by commit (the fetch checks the hash). They land in /opt/agent/skills;
# bootstrap.sh copies them into ~/.claude/skills (a volume) at each start. Add or swap skills here.
# acl: ACL (AISP Common Language), github.com/cgbarlow/skills, CC BY-SA 4.0, based on ACL v1.7 by Bradley Ross.
ARG SKILLS_REPO=https://github.com/cgbarlow/skills
ARG SKILLS_REF=30e7de9b3f440589a7a71dc92889b1f4d99f03be
RUN git init -q /tmp/skills \
 && git -C /tmp/skills fetch -q --depth 1 "${SKILLS_REPO}" "${SKILLS_REF}" \
 && git -C /tmp/skills checkout -q FETCH_HEAD \
 && test "$(git -C /tmp/skills rev-parse HEAD)" = "${SKILLS_REF}" \
 && mkdir -p /opt/agent/skills \
 && cp -R /tmp/skills/skills/acl /opt/agent/skills/acl \
 && rm -rf /opt/agent/skills/acl/evals /tmp/skills
RUN printf '#!/bin/sh\nexec /home/node/.peerlink/bin/python /opt/agent/peerlink/cli.py "$@"\n' > /usr/local/bin/peerlink \
 && printf '#!/bin/sh\nexec /home/node/.peerlink/bin/python /opt/agent/slack/channels.py "$@"\n' > /usr/local/bin/slack-channels \
 && printf '#!/bin/sh\nexec /home/node/.peerlink/bin/python /opt/agent/lessons.py "$@"\n' > /usr/local/bin/learn \
 && chmod 755 /usr/local/bin/peerlink /usr/local/bin/slack-channels /usr/local/bin/learn \
 && ln -s /opt/agent/boss.sh /usr/local/bin/boss \
 && ln -s /opt/agent/khive-as.sh /usr/local/bin/khive-as \
 && ln -s /opt/agent/kkernel.sh /usr/local/bin/kkernel
USER node
# The agent's memory code against the real khive just built, in a throwaway home. Fails the build if anything the agent relies on broke.
RUN --mount=type=bind,source=tests/khive_smoke.py,target=/tmp/khive_smoke.py python3 /tmp/khive_smoke.py
WORKDIR /work

HEALTHCHECK --interval=2m --timeout=10s --start-period=2m \
  CMD test $(( $(date +%s) - $(cat /home/node/.agent/heartbeat 2>/dev/null || echo 0) )) -lt $(( ${AGENT_TICK_TIMEOUT:-3000} + 600 )) || exit 1
ENTRYPOINT ["tini", "--"]
CMD ["/opt/agent/loop.sh"]
