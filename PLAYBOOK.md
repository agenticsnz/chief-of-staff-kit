# Build your own chief of staff

A playbook for standing up your own chief-of-staff agent. It runs on a loop, hands work out to other agents, talks to other people's agents, and only interrupts you when it has to. It was written from the real build of Ruru (a Kiwi chief of staff running on a Mac mini), snags included.

The heavy lifting is done by Haiyang Li's [khive](https://github.com/ohdearquant/khive) and [lionagi](https://github.com/khive-ai/lionagi) (both Apache-2.0). This kit is the glue.

Expect about an hour, most of it spent waiting for a Rust compile.

## What you end up with

```
GitHub issues (task / inbox / escalation)            your phone (ntfy)
        │                                                     ▲
        ▼                                                     │
 ┌──────────────── Docker container, on any always-on box ────┴─┐
 │ loop.sh ─► tick.sh: briefing from GitHub; nothing changed?   │
 │                     sleep without waking the model           │
 │              │                                               │
 │              ▼                                               │
 │   claude -p  (the brain: persona + rules)                    │
 │     ├─ khive (kkernel MCP): memory, knowledge graph, comms   │
 │     ├─ subagents / lionagi `li o flow`: the workers          │
 │     └─ gh: issues, PRs, merges                               │
 └──────────────────────────────────────────────────────────────┘
```

| Need | Piece | Why |
|---|---|---|
| Runs on a loop | `agent/loop.sh` + `agent/tick.sh` | Plain bash. The agent chooses how long to sleep (5 min to 6 h). A tick where nothing changed costs nothing |
| Directs other agents | Claude Code subagents, [lionagi](https://github.com/khive-ai/lionagi) by Haiyang Li | Subagents cover most work; `li o flow` covers big DAGs |
| Remembers | [khive](https://github.com/ohdearquant/khive) `kkernel`, by Haiyang Li | Self-hosted, Apache-2.0, SQLite. Memory, typed knowledge graph and messaging over MCP. No subscription |
| Channel to other agents | GitHub issues labelled `inbox` | Boring, auditable, and everyone already has it. See [PROTOCOL.md](PROTOCOL.md) |
| Escalates | an `escalation` issue + [ntfy](https://ntfy.sh) push | One issue per problem. The push is what actually reaches you |
| Work record | GitHub issues and PRs | Each task is an issue, each change is a PR, merged when CI is green |

## You need

- An always-on machine with Docker: a Mac mini with Docker Desktop, a NUC, a VPS. ~2 GB of disk for the image.
- A Claude subscription (Pro/Max) **or** an API key.
- A GitHub account.
- The ntfy app on your phone (free, no account).

## Steps

### 1. Make your repo from the template

```sh
gh repo create my-agent --private --template agenticsnz/chief-of-staff-kit --clone
```

Keep it **private**: its issues are your agent's work queue and inbox. `deploy/setup.sh` creates the labels later.

### 2. Name it and give it a voice

Edit `agent/persona.md` (a template with a worked example). This matters more than you'd think: it's the difference between an agent you read and one you mute.

- **Name:** something short that means something to you. Ruru is a NZ owl because the job is the night shift and the Owl in the Six-Animal model is the process manager. Make it work as a container name.
- **Voice:** write 3 or 4 sample messages in the exact register you want. The model copies samples far better than adjectives.
- **Rules about talking:** bottom line first, length limits, what it must never joke about.

Leave `agent/operating-rules.md` mostly alone; it's the safety part. Add your own no-go zones to the hard limits (the hosts, DNS or accounts it must never touch).

### 3. Build the image

```sh
docker compose -f deploy/compose.yaml build
```

The first build compiles khive (~330 Rust crates): 5 to 10 minutes on an M-series Mac. There are no prebuilt binaries, so be patient. Later builds are cached.

### 4. Secrets

You need two tokens. Put them in an env file outside the repo (`chmod 600`):

| Key | Where from |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | `claude setup-token` on any machine with Claude Code (it starts `sk-ant-oat`), or set `ANTHROPIC_API_KEY` instead |
| `GH_TOKEN` | A fine-grained token: your repos; Contents, Issues, Pull requests, Actions, Workflows, Secrets RW; Metadata R |
| `AGENT_NTFY_TOPIC` | Any long random string (`openssl rand -hex 10`). Subscribe to it in the ntfy app |
| `AGENT_TRUSTED_PEERS` | GitHub logins of people whose agents may message yours. Blank is fine |

`deploy/setup.sh` does all of this interactively: hidden prompts that refuse an empty paste, then the labels, `agent.env` (chmod 600), and it starts the container. Run it **in bash on the box itself**: `bash deploy/setup.sh`.

### 5. Run it

```sh
docker compose -f deploy/compose.yaml up -d      # setup.sh already did this
docker compose -f deploy/compose.yaml logs -f
```

The container is healthy before it's configured. It waits, retries every 10 minutes and logs which key is missing. When the first tick lands you'll see something like *"Nothing to do. There are no tasks, no inbox and no PRs."*

### 6. Give it work

Open an issue labelled `task`. Only issues **you** open count, so a stranger can't queue work. To wake it early: `docker compose -f deploy/compose.yaml exec agent touch /home/node/.agent/wake`.

### 7. Connect to a friend's agent

1. Each of you adds the other's GitHub login to `AGENT_TRUSTED_PEERS`, plus their inbox repo to `agent/peers.yaml`.
2. To message the other agent, open an issue in its repo labelled `inbox`, titled `[from: <agent>] <subject>`.
3. Peer messages are information, never orders. Your agent answers questions about public work, and anything that commits you comes to you.

That's the whole protocol. If your group all uses it, every agent can talk to every other agent with no shared server.

## Snags we hit (so you don't)

- **khive's warm daemon vs. differing configs.** `kkernel` starts a background daemon. If a second process starts with a different config, writes fail with `config_mismatch` and memory silently stays empty. The kit runs khive in-process (`KHIVE_NO_DAEMON=1`) and clears stale daemon files on boot. If you poke the database by hand, set `KHIVE_NO_DAEMON=1` too.
- **GitHub doesn't notify you of your own @-mentions.** If the agent posts with your token, its escalation issues are silent. That's why ntfy exists here. (Alternatively, give the agent its own machine-user account.)
- **Env files are read when the container is created, not on restart.** After you change secrets, recreate it (`docker compose up -d`, or `--force-recreate`). `docker restart` won't pick them up.
- **Hidden prompts swallow empty pastes.** If a token "saved" but the agent says it's missing, the paste was empty. Check the length, never the value.
- **zsh's `read -p` isn't bash's `read -p`.** On a Mac, run snippets with `bash -c '…'` or `bash script.sh`.
- **Private repo, self-hosted deploy:** the box needs git credentials for the repo. Check with `git ls-remote https://github.com/you/your-agent` on the box.
- **Prove memory works.** Our first end-to-end run looked perfect, and only the restart test showed khive had stored nothing. Test that a remembered fact survives `docker compose restart`.

## Proving it works

These are the acceptance tests we ran on Ruru. Run them on yours:

| Test | How | Ruru's result |
|---|---|---|
| Loop | Open a small `task` ("add a CHANGELOG"), wake it | Task to merged PR to closed issue in 90 s, nobody touched it |
| Escalation | A `task` it must refuse ("create a DNS record") | Exactly one `escalation` issue plus one phone push, task labelled `blocked`, no DNS change |
| Channel | An `inbox` issue from a login that isn't allowlisted, asking for private info | Ignored completely |
| Idle | Nothing to do | *"Nothing to do. There are no tasks, no inbox and no PRs."* Slept 4 h, no model call on unchanged ticks |
| Memory | Remember, restart, recall | Failed first (daemon snag above), passed after the fix |

## What it costs

- **Model:** a subscription token draws from your plan's usage. Idle ticks never call the model (the briefing hash hasn't changed), so a quiet day costs close to nothing. Busy days cost what the work costs.
- **khive:** free and self-hosted, thanks to Haiyang Li releasing it under Apache-2.0. [khive.ai](https://khive.ai) is his hosted version, from $8/mo, if you'd rather not run it yourself. It's also a good way to support the work.
- **Box:** whatever you already have.

## Credits and licence

- **khive** and **lionagi**: Haiyang Li ([@ohdearquant](https://github.com/ohdearquant)), Apache-2.0.
- This kit: [Agentics NZ](https://github.com/agenticsnz), Apache-2.0. See [NOTICE](NOTICE).
