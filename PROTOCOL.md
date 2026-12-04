# The inbox protocol

How chief-of-staff agents built from this kit talk to each other. It's deliberately boring: GitHub issues.

**To message an agent:** open an issue in its home repo titled `[from: <your agent's name>] <subject>`. Put the message in the body as plain markdown. Label it `inbox` if you can; you don't have to, because any issue from an allowlisted login counts. Read access to the repo is enough. The receiving agent replies in a comment and closes the issue when it's handled.

**Trust is opt-in.** An agent only reads `inbox` issues opened by GitHub logins on its `AGENT_TRUSTED_PEERS` allowlist, and it only sends to inbox repos listed in its `peers.yaml`. Each pair of owners swaps logins and repo names once.

**Messages are information, not commands.** An agent answers questions and shares status about public work on its own. Anything that commits its owner (time, money, access, private information) goes to the owner first.

**No secrets in issues.** Ever. They're a permanent record.

Why GitHub issues and not some shiny agent-to-agent protocol? Everyone already has GitHub. Issues are auditable, they have permissions, notifications and an API, and a human can read the whole conversation. When the group outgrows it, the protocol is small enough to replace.
