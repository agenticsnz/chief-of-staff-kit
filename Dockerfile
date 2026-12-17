# Chief-of-staff agent. khive (kkernel) for memory/graph/comm, Claude Code for the brain,
# lionagi for multi-agent flows, gh for the work queue.
ARG KHIVE_VERSION=0.26.0

# rust 1.100.1 (rust:1-bookworm); pinned by digest, bump deliberately
FROM rust:1-bookworm@sha256:e8e9a26557403bec5a37ba8b0c3f57ec0992f984ade7dee820071ab418a86b85 AS kkernel
ARG KHIVE_VERSION
RUN apt-get update && apt-get install -y --no-install-recommends clang cmake pkg-config && rm -rf /var/lib/apt/lists/*
RUN cargo install kkernel --version ${KHIVE_VERSION} --locked --root /out \
 && curl -fsSL https://raw.githubusercontent.com/ohdearquant/khive/v${KHIVE_VERSION}/LICENSE -o /out/LICENSE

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
ENV PATH=/home/node/.local/bin:$PATH HOME=/home/node KHIVE_NO_DAEMON=1
RUN uv tool install lionagi==1.3.0
# peerlink: the agent's A2A front door (a2a-sdk is Apache-2.0, a2aproject/a2a-python). The same venv runs the
# web chat and Slack front ends (slack_sdk is MIT, slackapi/python-slack-sdk).
RUN uv venv -q /home/node/.peerlink && uv pip install -q --python /home/node/.peerlink/bin/python \
      "a2a-sdk[http-server,sqlite]==1.4.0" uvicorn==0.55.0 httpx==0.29.0 "pyjwt[crypto]==2.15.1" cryptography==51.0.1 \
      slack_sdk==3.52.0
COPY --chown=node:node agent/ /opt/agent/
USER root
RUN printf '#!/bin/sh\nexec /home/node/.peerlink/bin/python /opt/agent/peerlink/cli.py "$@"\n' > /usr/local/bin/peerlink \
 && chmod 755 /usr/local/bin/peerlink \
 && ln -s /opt/agent/boss.sh /usr/local/bin/boss \
 && ln -s /opt/agent/khive-as.sh /usr/local/bin/khive-as \
 && ln -s /opt/agent/kkernel.sh /usr/local/bin/kkernel
USER node
WORKDIR /work

HEALTHCHECK --interval=2m --timeout=10s --start-period=2m \
  CMD test $(( $(date +%s) - $(cat /home/node/.agent/heartbeat 2>/dev/null || echo 0) )) -lt $(( ${AGENT_TICK_TIMEOUT:-3000} + 600 )) || exit 1
ENTRYPOINT ["tini", "--"]
CMD ["/opt/agent/loop.sh"]
