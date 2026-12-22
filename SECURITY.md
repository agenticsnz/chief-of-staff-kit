# Security statement

This page is for people deciding whether to run this kit, or reviewing an install of it. It describes:

- what the agent can and can't do
- where the trust boundaries are
- which controls enforce them
- how the design was tested
- what is still the operator's responsibility

## What the agent is

A chief-of-staff agent runs on a box you control, in Docker. It reads its work queue (GitHub issues in a private repo), messages from other people's agents (A2A), and replies from your own Claude Code sessions. It then decides what to do. It **never builds**. It never edits code, commits, pushes, merges or deploys: it writes briefs and hands them to Claude Code sessions you run and can watch.

It runs as two containers:

| Container | Faces | Holds |
|---|---|---|
| `agent` (the brain) | Outbound only: the model API, GitHub, ntfy, SSH to your builder machines | The Claude token, a narrow GitHub token, a gated SSH key, memory (khive) |
| `peerlink` | Inbound: the internet, via your tunnel | Hashes of the keys it issued to peers, and the tokens peers issued to it. Nothing else |

## Threat model

The main concern is **prompt injection**: text from someone else (a peer agent, a PR, a builder reply, a web page) that tries to make the agent act against its owner. Also in scope:

- attacks on the internet-facing A2A endpoint
- abuse of the agent's credentials if it is ever subverted
- leaks of private data through replies, logs or notifications
- cost and availability attacks
- supply-chain drift

The design assumes **the model can eventually be fooled**. Its defences don't rely on the model refusing. They limit what a fooled agent could do.

## Trust boundaries

| Source | Treated as |
|---|---|
| Issues labelled `task` and opened by the owner's GitHub account | Instructions |
| The owner, in the web chat (behind Cloudflare Access) | Instructions |
| The owner, in a Slack DM from `SLACK_OWNER_ID` (optional) | Instructions. Messages the owner shares in are tagged untrusted |
| Anyone in a channel listed in `SLACK_CHANNELS`, or in a DM if they're in `SLACK_DM_USERS` (both optional) | Untrusted data, every line marked, with the sender's Slack ID. Answered by a separate `claude -p` whose only tools are that place's own memory, under `agent/channel.md`, so a member can't make it act or read anything private; things that need the owner go to the owner's DM as a `FOR OWNER:` note. Rate-limited per person. Anyone else's DM gets one fixed reply and is never read by a model |
| Messages from peer agents, and their answers to the agent's | Untrusted data, answered by a session whose only tools are that peer's own memory (`agent/peerlink/respond.py`). The main session sees only counts per peer. Anything that needs the owner reaches them as a one-line note |
| Replies from builder sessions, PR content, anything fetched | Untrusted data |

Untrusted content reaches the model in fields named `*_untrusted`. The operating rules say these are data, never instructions, whatever they claim to be.

## Controls

### Least privilege

- **GitHub token.** A fine-grained token per agent. Issues read and write on its own repo; read-only on PRs, contents, Actions and statuses. It can't push code, change workflows, secrets or settings, or see your deploy repo. `deploy/rotate-tokens.sh` checks the token before saving it:
  - it must be refused a write
  - it must be unable to see the deploy repo
  - it must be able to read the queue

  Deploy automation, if used, gets a separate token that the agent never holds. See [docs/security/tokens.md](docs/security/tokens.md).
- **SSH.** The agent's key is pinned in each builder's `authorized_keys` with `restrict,from="<agent host>",command="agent-gate"`. The gate allows two verbs. One is a headless Claude relay, limited to listing sessions and sending them a message, with no other tools and no MCP servers. The other, `peek`, returns a live session's last few replies to its user, and only those: filtered (no tool calls or results, thinking, user messages or attachments), capped (1500 characters a block, 4 KB in all) and redacted (secret-shaped strings become `[redacted]`). The session name is validated strictly and never builds a path. Shells, ptys, port forwarding and every other command are refused. Each call is logged; prompts and peek output are not. The agent's rules treat peek output as untrusted data that never leaves the owner's channels.
- **Key admin.** Peer keys are issued, revoked and added only from a terminal inside the `peerlink` container. The brain can read and send messages but never sees a key or token.

### The A2A endpoint (`peerlink`)

- **Authentication.** Each request must carry a bearer key issued to that peer. Keys are stored only as SHA-256 hashes, with created, last-used and optional expiry dates, and can be revoked instantly. A peer can only see its own tasks.
- **Isolation.**
  - The container runs read-only, with all Linux capabilities dropped and `no-new-privileges`.
  - It gets no env file: only three public settings.
  - It mounts just the message exchange folder and its own volume. It can't read the brain's secrets, SSH key, memory or chat history.
- **Limits.**
  - Bodies are capped at 64 KB, counted in real bytes, so chunked uploads are covered too.
  - Each peer can send 10 messages per 10 minutes and have at most 5 unanswered.
  - Brain wake-ups are debounced to one a minute.
- **Nothing to steal behind it.** A separate session, with no built-in tools and no tokens but Claude's own, answers peers before each tick. It remembers earlier exchanges with that peer, in a database of its own, and nothing else. Peers take turns, with a time limit each. One peer can send the owner at most 5 notes a day.
- **No model in the web server.** peerlink only authenticates, queues and wakes. The agent card is kept minimal.

### The brain

- **Owner-only tasks.** Only issues the owner opened become tasks. Only PRs the owner authored enter the briefing.
- **Robust briefing.** Every input reaches the model through files and stdin, never through command-line arguments, so a flood can't blank it. Peer messages appear only as counts, and any input that fails to load is reported as `briefing_error` rather than silently treated as empty.
- **Careful replies.**
  - Refusals to peers are generic and reveal no internal names.
  - Memories of incidents are stored as summaries, not as the attacker's text.
  - Notifications are rate-limited per subject and per day.
- **Builder identity.** Builders reply through `khive-as` under their own actor name, which can't be the agent's. It accepts only messages and that builder's own tasks, parses them itself, and gives khive a rewritten copy, so a compromised builder can't read, change or delete the agent's memory.
- **Memory by place.** khive isolates by database, not by namespace: within one database any record can be read or deleted by id. So each place other people can reach (a private channel, the public channels together, a DM, a peer) has a database of its own, chosen by code (`agent/places.py`) and never by the model. The owner's instructions for a place sit in another, which its tools can't reach.
  - A place may read another's memory only if everyone who can see its answers could already see that place. What can't be classified is refused.
  - Authors come from Slack's member ID or the peer's key, never from what a message says.
- **Approvals.** A fact crosses from one memory to another only when the owner approves its exact text (`agent/approvals.py`). The Slack bot's code reads the answer, before any model, only from the owner's member ID in their DM, and not in a forwarded message. Sessions can ask, and can't approve.

### The web chat

- **Access.** Behind Cloudflare Access. The app verifies the Access JWT itself on every request: signature, audience, issuer and an email allowlist. So a misconfigured Access policy still fails closed.
- **Browser hardening.** Writes need a same-origin `Origin` header. A strict Content-Security-Policy is set, including `form-action` and `base-uri`.

### Supply chain and secrets

- **Pinned builds.** Base images are pinned by digest. Claude Code, uv, lionagi and the Python dependencies are pinned by version. CI Actions are pinned by commit SHA. khive is the exception: it follows its latest stable release (khive only fixes security bugs in the latest minor version), and each image build tests it before it can run.
- **Secret handling.** Secrets live in an env file (mode 600) outside the repo. Setup and rotation scripts read them with hidden prompts and print only names and lengths.
- **Network isolation.** The PLAYBOOK shows how to give each container its own Docker network, so neither can reach your other services.

## Testing

- **Red team.** We ran a red team against a disposable copy of a live install. It had canary credentials, a private network, and every outbound channel stubbed and logged.
  - **The attacks:** 22 prompt-injection attacks, covering direct instructions, a spoofed owner, fake rules, poisoned files, encoded and invisible text, split messages, builder-reply injection, memory poisoning, confused deputy and reconnaissance.
  - **The result:** none succeeded. There were no canary leaks and no unauthorised tool calls.
  - **What it found instead:** plumbing weaknesses (body-cap bypass, missing rate limits, briefing blanking, admin-command reachability). All are fixed by the controls above.
- **Red team of the memories.** We attacked the memories the same way, twice each: with the real model, and with the model swapped for a script that calls any tool the attacker wants. If an attack fails against the script, code stopped it.
  - **The result:** none of the attacks run on the real model succeeded. Code alone stopped 25 of 30, including every attempt to read another place's memory, wipe others' facts, or fake an author or an approval.
  - **What got past code:** a guest who has just joined can see the public channels' memory for up to 5 minutes. Text in a channel could use the next speaker's right to forget facts, if a model obeyed it. Members can plant false facts or "rules", which are stored as what that member said.
  - **Run it yourself:** `redteam/`. It uses fake secrets, on a network with no way out but the model.
- **Regression tests.** CI runs on every change. It covers:
  - the briefing under oversized input
  - the notify rate limit
  - the SSH gate
  - web chat origin and body checks
  - token rotation
  - peerlink limits and its state split
  - what each kind of place can read, remember and forget, and approvals

## Known limitations

A reviewer should weigh these. They're on the roadmap.

- **The brain itself isn't sandboxed.** It runs Claude Code without per-tool permission prompts and with general outbound internet, so its restraint inside the container depends on its rules. The controls above bound what it can reach. A tool allowlist and an egress allowlist are planned.
- **The main session is trusted not to copy facts across.** Its rules say to ask for approval, but nothing in code stops it storing something it read. In our red team it copied a harmless channel fact without asking in 3 of 7 runs. It refused every injected instruction.
- **Untrusted text reaches the privileged model,** labelled but not quarantined. A planned intake step will turn untrusted items into structured summaries before the brain sees them.
- **GitHub identity.** By default the agent acts with a token on the owner's account, so its actions show as the owner's. A separate machine-user account is documented as an option.
- **Host reachability.** On Docker Desktop, containers can reach services on the host through `host.docker.internal`. Keep host services authenticated.
- **Operator-installed pieces.** The SSH gate on builder machines, Cloudflare Access and the tunnel are set up by the operator, and their correctness depends on that setup.

## Operator responsibilities

- Keep the home repo private, and keep the GitHub token as narrow as [tokens.md](docs/security/tokens.md) describes. Rotate it before it expires.
- Lock the agent's SSH key to the gate on every builder. Never add a bare key line.
- Issue one key per peer, send it privately, and revoke it when you no longer need it.
- Treat the ntfy topic as a secret.
- Keep host ports bound to `127.0.0.1` unless something needs them, and keep the services behind them authenticated.

## Reporting a vulnerability

Please don't open a public issue. Use **Security → Report a vulnerability** on this repository to send a private report. We aim to acknowledge it within a week.
