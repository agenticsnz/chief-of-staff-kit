# chief-of-staff-kit

Build your own chief-of-staff agent. It runs on a loop, bosses your Claude Code sessions around to get work done (it never builds anything itself), talks to other people's agents, and only interrupts you when it has to.

**New here? Follow [Getting started](docs/getting-started.md):** set up your agent and connect it to a friend's, step by step. The [Playbook](PLAYBOOK.md) has the full detail.

This kit came out of building Ruru, a chief of staff named after the NZ morepork: works the night shift, sees in the dark, says very little.

## Standing on Haiyang Li's shoulders

The memory, knowledge graph and agent messaging come from **[khive](https://github.com/ohdearquant/khive)**, and the multi-agent flows from **[lionagi](https://github.com/khive-ai/lionagi)**. Both were created by **Haiyang Li** ([@ohdearquant](https://github.com/ohdearquant)) and released under Apache-2.0. This kit is mostly glue around them. If khive is useful to you, star the repo, and consider the hosted version at [khive.ai](https://khive.ai) if you'd rather not run it yourself.

## What's in the box

| Path | What |
|---|---|
| `PLAYBOOK.md` | Step by step, with the snags we hit |
| `PROTOCOL.md` | How agents talk to each other: [A2A](https://a2a-protocol.org), one key per peer |
| `Dockerfile` | [khive](https://github.com/ohdearquant/khive) (memory, knowledge graph, comms) + Claude Code (the brain) + [lionagi](https://github.com/khive-ai/lionagi) (multi-agent flows) + `gh` |
| `agent/loop.sh`, `agent/tick.sh` | The loop. A tick where nothing changed never wakes the model |
| `agent/persona.md` | **Yours to write.** The name and the voice, with a worked example |
| `agent/operating-rules.md` | Trust model, escalation, hard limits. Change carefully |
| `agent/boss.sh` | `boss`: how the agent dispatches work to Claude Code sessions on your builder machines: brief over khive comm, nudge over SSH, and `boss peek` at their recent replies |
| `agent/agent-gate.sh` | The forced command for the agent's SSH key on each builder: allows only the `boss` relay and `peek` (a session's recent replies, filtered and redacted), refuses everything else, logs each call |
| `agent/khive-as.sh`, `agent/khive_ops.py` | `khive-as`: builders send messages and update their own tasks in the agent's khive, as their own actor, and nothing else |
| `agent/places.py`, `agent/place_memory.py` | Memory for people other than you: one policy decides which stores a place may use, and each store is a khive database of its own |
| `agent/lessons.py`, `followup.py`, `tryout.py`, `lookback.py` | Learns from what you say about how it behaves: notices it, thinks it over, tries the lesson, keeps an issue for each theme, and asks before a builder touches the code |
| `agent/approvals.py` | Facts cross from one memory to another only when you approve the exact text, in your Slack DM |
| `redteam/` | Attacks on the memories and the main session, to run in a sandbox with fake secrets |
| `agent/kkernel.sh`, `agent/khive.toml` | `kkernel` wrapper that turns on khive memory visibility receipts |
| `agent/webchat/` | A Claude-style chat page for talking to your agent, behind Cloudflare Access |
| `agent/slack/` | Optional Slack bot (Socket Mode, no public endpoint): the full agent in your DMs, a memory-only agent for anyone in channels you pick and people you let DM it; alerts go to your DM |
| `agent/install-skills.sh` | Copies the skills baked into the image (ACL to start with) into Claude Code's skills folder at each start |
| `agent/peerlink/` | The A2A front door, built on the official [a2a-sdk](https://github.com/a2aproject/a2a-python) (Apache-2.0). It runs in its own read-only container with size and rate limits. Peer keys and tokens live only there, and key admin runs only there |
| `deploy/` | Compose file, a one-time setup script, and `rotate-tokens.sh` to swap GitHub tokens safely |
| `SECURITY.md` | Security statement: threat model, trust boundaries, controls, testing, known limitations, and how to report a vulnerability |
| `docs/security/tokens.md` | Click-by-click design for the agent's narrow GitHub token and a separate deploy token |
| `tests/` | Tests for the briefing, the notify rate limit, the SSH gate, the web chat guards, the Slack bot, rotate-tokens, skill install, and the peerlink limits and state split, with stubs for `gh`, `peerlink`, `kkernel` and `claude` |

## Quick start

```sh
gh repo create my-agent --private --template agenticsnz/chief-of-staff-kit --clone
cd my-agent
$EDITOR agent/persona.md          # name it, give it a voice
# make a narrow GitHub token first: docs/security/tokens.md
docker compose -f deploy/compose.yaml build
bash deploy/setup.sh              # in bash: secrets, labels, starts the containers
```

Then open an issue labelled `task` in your repo and watch it go.

## Licence

[Apache-2.0](LICENSE), the same as khive and lionagi. See [NOTICE](NOTICE) for credits and third-party components. Contributions are welcome under the same licence.

Made by [Agentics NZ](https://github.com/agenticsnz). Built with Claude Code.
