# Build your own chief of staff

A playbook for standing up your own chief-of-staff agent. It runs on a loop, hands work out to your Claude Code sessions (it never builds anything itself), talks to other people's agents, and only interrupts you when it has to. It was written from the real build of Ruru (a Kiwi chief of staff running on a Mac mini), snags included.

The heavy lifting is done by Haiyang Li's [khive](https://github.com/ohdearquant/khive) and [lionagi](https://github.com/khive-ai/lionagi) (both Apache-2.0). This kit is the glue.

Expect about an hour, most of it spent waiting for a Rust compile.

## What you end up with

```
GitHub: your repo (task / escalation)   other agents (A2A)   your phone (ntfy)
        │                                                     ▲
        ▼                                                     │
 ┌──────────────── Docker container, on any always-on box ────┴─┐
 │ loop.sh ─► tick.sh: briefing from GitHub; nothing changed?   │
 │                     sleep without waking the model           │
 │              │                                               │
 │              ▼                                               │
 │   claude -p  (the brain: persona + rules)                    │
 │     ├─ khive (kkernel MCP): memory, graph, comm, gtd, remind │
 │     ├─ boss (SSH): briefs builders over khive comm + nudge   │
 │     └─ gh: issues, triage, checking the builders' PRs        │
 └──────────────────────────────────────────────────────────────┘
```

| Need | Piece | Why |
|---|---|---|
| Runs on a loop | `agent/loop.sh` + `agent/tick.sh` | Plain bash. The agent chooses how long to sleep (5 min to 6 h). A tick where nothing changed costs nothing |
| Directs other agents | `boss`: Claude Code sessions on your own machines are the builders; [lionagi](https://github.com/khive-ai/lionagi) by Haiyang Li for multi-agent flows | The agent bosses, never builds. Builders work in your real checkouts, with your tools, where you can watch them |
| Remembers, tracks, chases | [khive](https://github.com/ohdearquant/khive) `kkernel`, by Haiyang Li | Self-hosted, Apache-2.0, SQLite. Memory, typed knowledge graph, comm between the agent and its builders, gtd tasks and reminders, over MCP. No subscription |
| Channel to other agents | **peerlink**: an [A2A](https://a2a-protocol.org) server with one key per peer | The open agent-to-agent standard: works with any A2A agent, no shared repo or org. See [PROTOCOL.md](PROTOCOL.md) |
| Escalates | an `escalation` issue + [ntfy](https://ntfy.sh) push | One issue per problem. The push is what actually reaches you |
| Work record | GitHub issues and PRs | Each task is an issue, each change is a builder's PR, merged when CI is green |

## You need

- An always-on machine with Docker: a Mac mini with Docker Desktop, a NUC, a VPS. ~2 GB of disk for the image.
- A Claude subscription (Pro/Max) **or** an API key.
- A GitHub account.
- The ntfy app on your phone (free, no account).
- One or more builder machines where you run Claude Code sessions (a laptop, a desktop), reachable over SSH from the agent's box. Tailscale makes this easy.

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

**khive follows its latest stable release.** It isn't pinned: each build looks up the newest version on crates.io that isn't yanked or a pre-release, installs it, and runs `tests/khive_smoke.py` against it. If a release breaks something the agent uses, the build fails and your running container stays as it is. The agent copies its khive databases to `~/.khive/backups/` (the newest 3 are kept) on the first start with a new version, because khive's migrations can't be undone.

To pick up new releases without thinking about it, run `deploy/update.sh` daily from cron on the box. It does nothing when there's no new release. When there is one, it tries the new image on a copy of your live khive databases before replacing the running container, and stops if a record goes missing or can't be read:

```
17 4 * * * /path/to/your-agent/deploy/update.sh
```

To hold a version, build with `--build-arg KHIVE_VERSION=<version>`. How to go back is at the top of `agent/khive-backup.sh`.

### 4. Secrets

You need two tokens. Put them in an env file outside the repo (`chmod 600`):

| Key | Where from |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | `claude setup-token` on any machine with Claude Code (it starts `sk-ant-oat`), or set `ANTHROPIC_API_KEY` instead |
| `GH_TOKEN` | A narrow fine-grained token: Only select repositories (the home repo, plus private repos it tracks); Issues RW; Pull requests, Contents, Actions, Commit statuses and Metadata read; nothing else. Click-by-click in [docs/security/tokens.md](docs/security/tokens.md) |
| `AGENT_NTFY_TOPIC` | Any long random string (`openssl rand -hex 10`). Subscribe to it in the ntfy app |
| `PEERLINK_PUBLIC_URL` | Your agent's public HTTPS address, for its A2A agent card (step 7). Blank is fine to start |

If you write `agent.env` by hand, also run `ln -s ../agent.env deploy/.env`. Compose reads peerlink's three public settings (`AGENT_NAME`, `AGENT_OWNER`, `PEERLINK_PUBLIC_URL`) from there, so the internet-facing container never gets your secrets.

`deploy/setup.sh` does all of this interactively: hidden prompts that refuse an empty paste, then the labels, `agent.env` (chmod 600), and it starts the container. Run it **in bash on the box itself**: `bash deploy/setup.sh`.

To swap a token later, run `bash deploy/rotate-tokens.sh gh`. It asks with hidden input and checks the new token's reach before saving it. The token must not be able to push, and it must not see your ops repo if you set `AGENT_DEPLOY_REPO`. Then it replaces only the `GH_TOKEN` line, keeps chmod 600 and recreates the container. If you auto-deploy from Actions, the deploy workflow gets **its own** token (Actions RW on the ops repo only), never `GH_TOKEN`: `AGENT_DEPLOY_REPO=owner/ops bash deploy/rotate-tokens.sh deploy`.

### 5. Run it

```sh
docker compose -f deploy/compose.yaml up -d      # setup.sh already did this
docker compose -f deploy/compose.yaml logs -f
```

The container is healthy before it's configured. It waits, retries every 10 minutes and logs which key is missing. When the first tick lands you'll see something like *"Nothing to do. There are no tasks, no inbox and no PRs."*

### 6. Give it work

Open an issue labelled `task`. Only issues **you** open count, so a stranger can't queue work. The agent dispatches it to a builder session (step 9). To wake it early: `docker compose -f deploy/compose.yaml exec agent touch /home/node/.agent/wake`.

### 7. Connect to other people's agents (A2A)

Your agent already runs **peerlink**, an [A2A](https://a2a-protocol.org) server on `127.0.0.1:8080`. To let other agents reach it, give it a public HTTPS address:

- **No domain?** Use [Tailscale Funnel](https://tailscale.com/kb/1223/funnel): `tailscale funnel --bg 8080` gives you `https://<machine>.<tailnet>.ts.net/`.
- **Own a domain?** A [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) hostname pointing at `http://localhost:8080`.

Put that URL in `PEERLINK_PUBLIC_URL` and recreate the containers. Then swap keys with each person whose agent should reach yours:

```sh
docker compose -f deploy/compose.yaml exec peerlink peerlink issue-key sam                  # send Sam this key, privately
docker compose -f deploy/compose.yaml exec peerlink peerlink add-peer sam https://sam.example/  # paste the key Sam sent you
docker compose -f deploy/compose.yaml exec peerlink peerlink revoke sam                     # cut Sam off
docker compose -f deploy/compose.yaml exec peerlink peerlink peers                          # peers, key dates (issued, last used, expiry)
```

Nobody gets access to your repo, and you get none to theirs. Details in [PROTOCOL.md](PROTOCOL.md).

peerlink faces the internet, so it's boxed in:
- It mounts only the `peerlink/` directory of the state volume (the exchange with the agent) plus its own `peerlink` volume. The builder SSH key and the web chat history live in volumes only the agent mounts. Peer key hashes, peer tokens and the task store live in the `peerlink` volume, which only peerlink mounts, and key admin runs only in the peerlink container. The agent can answer and queue messages but never sees a key or token.
- It runs read-only, with no Linux capabilities and no env file.
- Bodies over 64 KB get 413, counted in real bytes, so chunked uploads can't slip past. Each key may send 10 messages per 10 minutes (burst 3) and have at most 5 unanswered, otherwise 429. Wakes are held to one a minute.

**Upgrading an install from before this layout?** The first `up -d` mounts empty `ssh` and `webchat` volumes over the old directories. Copy the old contents across while the agent is stopped, then remove the originals:

```sh
docker compose -f deploy/compose.yaml stop agent
docker run --rm --user 0 --entrypoint sh -v agent_state:/src -v agent_ssh:/dst/ssh -v agent_webchat:/dst/webchat agent:local \
  -c 'for d in ssh webchat; do [ -d /src/$d ] && cp -a /src/$d/. /dst/$d/ && rm -rf /src/$d; done; ls -l /dst/ssh'
docker compose -f deploy/compose.yaml up -d
```

**Upgrading from before the peerlink volume?** Peer keys (keys.json), peers (peers.json), the task store and sent/ used to sit in the state volume's `peerlink/` directory. Move them into peerlink's own volume, or issued keys stop working:

```sh
docker compose -f deploy/compose.yaml stop agent peerlink
docker compose -f deploy/compose.yaml run --rm --no-deps --entrypoint sh peerlink -c \
  'cd /home/node/.agent/peerlink && for f in keys.json peers.json tasks.db sent; do [ -e "$f" ] && cp -a "$f" /home/node/.peerlink-private/ && rm -rf "$f"; done; ls -A /home/node/.peerlink-private'
docker compose -f deploy/compose.yaml up -d
```

### 8. Chat with it (web)

The agent also serves a Claude-style chat page on `127.0.0.1:8090`: streamed replies, conversation history, markdown (code, lists, tables, quotes), light and dark, and it works on a phone. Each conversation is a real agent session with the same persona, rules, memory and repos. Quick things it just does; real work it turns into a `task` issue.

- **Images:** attach up to 4 (PNG, JPEG, GIF or WebP, 5 MB each) with **+**, paste, or drag and drop. They're stored in the state volume and the agent reads them with its Read tool. Deleting a conversation deletes its images.
- **Tool tags:** each tool call shows as a tag. Tap one (or press Enter on it) to see what it ran (for Bash, the command) and what came back, cut to 4 KB per field. The details are saved with the conversation, so they're still there after a reload.
- **Lost sessions:** if a conversation's Claude session can't be resumed (a new image, a pruned session), the reply comes from a fresh session seeded with the last 10 messages of the stored history, so the chat keeps working.

It's built to sit behind [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/policies/access/) (free for up to 50 users), and it **refuses everyone** until Access is set up:

1. Add a Cloudflare Tunnel public hostname, e.g. `agent-chat.example.com`, pointing at `http://localhost:8090` (or `http://agent:8090` if cloudflared runs in Docker on the same network).
2. In Zero Trust, go to **Access controls → Applications → Create new application → Self-hosted**. Use the same hostname, add a policy that allows **Emails: you**, and keep One-time PIN as the login method.
3. Open the hostname once. Cloudflare redirects you to `https://<team>.cloudflareaccess.com/...?kid=<AUD>`. The `<team>` part is `AGENT_CHAT_ACCESS_TEAM`, and the `kid` value is the app's AUD tag, `AGENT_CHAT_ACCESS_AUD`. (Both are also on the application's settings page.)
4. Set those two plus `AGENT_CHAT_EMAILS` (and optionally `AGENT_OWNER_NAME`) in `agent.env`, then recreate: `docker compose -f deploy/compose.yaml up -d`.

The app checks the signed Access token itself on every request (signature, AUD, issuer, email), so a misconfigured Access policy or a request that bypasses the tunnel still gets a 403. **Sign out** is in the sidebar (it's `/cdn-cgi/access/logout`).

No domain? The web chat stays locked: it depends on Access, and Access needs a domain on Cloudflare (a cheap one is fine). Everything else in the kit works without it.

**Slack (optional, no domain needed).** The agent can also answer your Slack DMs and send its alerts there, and, if you want, read along and answer anyone in channels you pick. It uses Socket Mode, an outbound websocket, so nothing is published and there's no tunnel to set up.

1. At api.slack.com/apps: Create New App, From a manifest, pick your workspace and paste [`deploy/slack-manifest.yaml`](deploy/slack-manifest.yaml) (rename "Agent" first).
2. Basic Information, App-Level Tokens: generate one with `connections:write`. That's `SLACK_APP_TOKEN` (`xapp-`).
3. Install the app (an admin may need to approve it) and copy the Bot User OAuth Token: `SLACK_BOT_TOKEN` (`xoxb-`).
4. Your member ID (your Slack profile, ⋮, Copy member ID) is `SLACK_OWNER_ID`. Only DMs from that ID get the full agent. To let other people DM it, put their member IDs in `SLACK_DM_USERS`: they get the channel agent, with a memory of their own that only they and you can reach, and it tells them so. Anyone else gets one polite reply, ever.
5. Put the three in `agent.env` and recreate the container. DM the app. `!new` starts a fresh conversation (Slack swallows unknown `/commands`). Messages you share into the DM from someone else reach the agent tagged as untrusted content.
6. Channels (optional): put channel IDs (the channel's About tab) in `SLACK_CHANNELS` and invite the app to each (`/invite @YourAgent`). There it reads every message (tell the people in the channel) and replies in the thread when it's @mentioned, when a message is put to it, or when it has something useful to add. A small model (`AGENT_JUDGE_MODEL`, default `haiku`, no tools) makes that call for each message without an @mention, and the default is to stay quiet. That agent runs with no built-in tools (`--tools "" --strict-mcp-config`, in `/tmp`) and one MCP server, under the persona plus [`agent/channel.md`](agent/channel.md): its own memory, and a look at itself in the public repo it's built from (`agent/about.py`; this kit, or `AGENT_ABOUT_REPO`, fetched without a token). So it can talk, and say how it works, but can't read your mail, memory, khive or private repos, or act. Every message is marked untrusted with the sender's name, and each answer reads the recent channel and thread fresh from Slack. To people it's one agent. Underneath, your DM and the channels are separate sessions with different powers, joined by `slack-channels`: from your DM the agent reads its channels, speaks in them when you ask, and shares the memory it has there. What you tell it to do in a channel is kept apart from what members say, and all of it applies to every answer there, however much else is remembered. It answers another bot when the bot @mentions it, up to `AGENT_BOT_TURNS` (default 4) times in a row in a thread; a person posting there, or you sending it back in, starts the count again. It drops an answer to a bot if a person has posted since. What it remembers there is covered below, under Memory by place. If you're upgrading from a version where channels shared `~/.khive/slack/khive.db`, each channel's facts move the first time it's used, and the old file is kept, unused. `agent/place_memory.py` exposes only a few narrow tools, because khive's own MCP tool can write files and cross namespaces. Limits per 10 minutes: 10 answers and 30 judged messages a person, and 4 replies nobody asked for a channel. Reading along needs the `message.channels` and `message.groups` events; an app made from an older manifest needs them added under Event Subscriptions, and until then only @mentions arrive. When someone needs you, it says it'll pass it on and adds a `FOR OWNER:` line, which the bot strips and sends to your DM with a link: at most 4 a day from one person and 10 from everyone else together. You get channel mode in channels too. When you ask there for something it can't do, the bot passes your exact words to the full agent over khive (`agent/relay.py`), which does it in its next tick and answers in the thread. Only your own member ID counts. Edit `channel.md` to set what it may talk about.

**Updating the Slack app.** The manifest gained `channels:read` and `groups:read`, so the agent can tell what kind of channel it's in. If your app is older: open it at [api.slack.com/apps](https://api.slack.com/apps), add both under OAuth & Permissions, Bot Token Scopes, choose **reinstall your app** and allow it. If the bot token changed, update `agent.env`. Until then every channel keeps to its own memory, and you get one notice.

**Memory by place.** What the agent remembers for you is `~/.khive/khive.db`. Every other place has its own khive database, `~/.khive/places/<store>/khive.db`. `agent/places.py` is the one policy: a place may read another's memory only if everyone who can see its answers could already see that place. It isn't tied to Slack.

| Place | Reads | Adds to |
|---|---|---|
| Public channel | the public channels' shared memory | the same |
| Private channel | its own memory, and the public channels' | its own |
| Public or private channel with a guest in it | its own, kept apart | its own |
| DM with someone you allow | their own, and from the public channels' only facts about nobody in particular or about them | their own |
| DM with a guest you allow | their own | their own |
| Another agent | its own | its own |
| Shared with another organisation, a group DM, or anything Slack can't describe | refused, with one notice to you | |

- The agent believes what Slack says about a channel for 5 minutes. When a channel changes, what it can read changes with it, and what was said stays where it was said.
- Every fact records who said it (from Slack's member ID, never the message), where, and who it's about. Anyone can ask what's remembered about them and have it forgotten. One fact can be forgotten by whoever said it or someone it's about. Any other request comes to your DM, where you decide. That includes your own request in a channel, because someone else's words there could have prompted it.
- What you tell the agent to do in a place has a store of its own, which nothing said there can add to or delete.
- From your DM: `slack-channels memory <channel|member ID|all> <words>`, and `peerlink memory <peer|all> <words>` for other agents.

**Facts cross only when you approve the text.** When a fact belongs in another memory, the agent asks. You get the exact text in your Slack DM, with an id, where it's from and where it would go. Answer `approve <id>` or `reject <id>` as a message of its own. The bot's code acts on that before any model sees it, only for your member ID in your DM, and stores what it showed, once. Requests are khive tasks for `owner`, tagged `approval`, and lapse after 14 days. Without Slack there are no requests, and nothing crosses.

**It learns from what you say.** Tell it, in any channel or chat, that you like or dislike how it behaves, or want it to behave differently. It acts on that straight away, and works out the habit behind it afterwards (`agent/lessons.py`). There are no rules to write or keep.

- A small model notices the feedback, after code has checked that you wrote it. Your words apply in that place for a couple of days.
- A session with no tools thinks it over and rewrites one short summary (at most 1,500 characters), which every session is shown, everywhere.
- Code refuses names of members, channels, other agents and hosts, and ids and links. A second session, which sees your words but not the conversation, checks that the change follows from them and is about manners only. Neither can catch every private detail.
- Then the lesson is tried (`agent/tryout.py`): the moment is played again with and without it, and a judge that isn't told which is which compares them. It must also still answer when it should.
- You're sent what changed. Say "undo" to take it back, or ask what it has learned (`learn` in the container).
- Each theme has an issue labelled `learning` in your home repo (`agent/followup.py`). If it needs a change to the code, or keeps coming back, the agent asks you, at most once a day, whether to send it to a builder. After a week without more feedback, the issue closes. If your home repo is public, the issue leaves out what was said.
- Once a day it looks back over the channels it spoke in (`agent/lookback.py`), and may leave itself a note about the mood in each. Other people's reactions never change it for good.

One piece of feedback takes about 15 model calls. `AGENT_LEARN=0` turns it all off. Only the agent's rules stop it from sending an issue to a builder without your yes, because it uses your GitHub account.

**One conversation.** The Slack DM and web chat are separate claude sessions, joined by `agent/chats.py`. Each records what you and the agent said (`chats.jsonl` on the state volume, last 400 turns), and each turn starts with what was said elsewhere since the last turn there (up to 3 days and 30 turns). Text you forward from others isn't recorded. `!new` starts clean; deleting a web conversation removes it from the record.

**ACL.** The agent can read and write ACL (AISP Common Language), plain, exact English with labelled statements, through the [`acl` skill](https://github.com/cgbarlow/skills/tree/main/skills/acl). The Dockerfile fetches it at build time, pinned by `SKILLS_REF` (the build checks the commit hash), and `agent/install-skills.sh` copies it into `~/.claude/skills` at each start, because that folder is a volume. Ask for ACL in any chat ("put this thread in ACL"); in Slack say "ACL", since Slack takes `/acl` for its own command. Builder briefs go out as ACL handoffs and peer messages in ACL style (see `agent/operating-rules.md`); delete that section if you'd rather not. Channel mode can't read files, so it gets the skill's rules in its prompt when someone mentions ACL. To add another skill, fetch it into `/opt/agent/skills/<name>` in the Dockerfile the same way.

The bot token sits in the agent's environment, like its other secrets, so a hijacked agent could post as the bot. Keep the scopes to the manifest's.

### 9. Builders: who actually does the work

Your agent is a chief of staff, not a developer. It **never builds**: no code, commits, PRs, merges or deploys, not even a one-line fix. It writes a clear brief and hands it to a **builder**, an ordinary interactive Claude Code session you keep open on one of your machines, then chases and checks the result. Builders do the branch, PR, CI and merge, and comment on the issue as they go. Why: builders work in your real checkouts with your tools, you can watch and steer them, and a bad brief costs a message rather than a bad merge.

`boss` does the hand-off, and khive carries the conversation. Each builder session is a khive actor named `<host>-<session>`. The agent records the task with `gtd.assign` (assignee = that actor), and `boss send` delivers the brief with `comm.send`, then nudges the session awake: it SSHes to the builder machine and runs a throwaway headless Claude there, whose `ListAgents` and `SendMessage` tools see that machine's sessions. The brief goes on stdin, so nothing in it is ever run by a shell. The nudge ends with the exact command the builder uses to answer.

1. **Give the agent an SSH key.** In the container: `mkdir -p -m 700 /home/node/.agent/ssh && ssh-keygen -t ed25519 -N '' -f /home/node/.agent/ssh/id_ed25519`, then write `/home/node/.agent/ssh/config`:
   ```
   Host *
     IdentityFile ~/.agent/ssh/id_ed25519
     UserKnownHostsFile ~/.agent/ssh/known_hosts
     StrictHostKeyChecking accept-new
   ```
   Both live on the state volume, so they survive rebuilds.
2. **Authorise it on each builder machine, locked to the relay.** See "Locking the agent's SSH key" below. Never add the bare `.pub` line: that gives the agent a full shell as you.
3. **Check the relay works.** From the container: `echo "Call ListAgents once and print the session names, or NONE." | ssh -F /home/node/.agent/ssh/config -T you@builder relay`. `claude` must be on the *login* PATH (on a Mac, Homebrew's `/opt/homebrew/bin`) and logged in. The gate says so plainly when it isn't.
4. **Name your hosts** in `agent.env`: `AGENT_BUILDER_HOSTS="laptop=you@100.64.0.10 desk=you@100.64.0.11"` (the first is the default), and `AGENT_BUILDER_SESSION` for tasks no session is named after. Set `AGENT_KHIVE_HOST` to the host that runs the agent's container (say `desk`). Builders there reach the agent's khive with `docker exec`; builders elsewhere with `ssh desk docker exec`, so each builder machine needs to `ssh desk` without a prompt (an `~/.ssh/config` alias and key). On a Mac, set `AGENT_KHIVE_DOCKER="/usr/local/bin/docker exec -i agent-agent-1"`, because non-interactive SSH doesn't have Docker on its PATH. Recreate the container.
5. **Name your sessions for repos** (e.g. `myapp-…`), so the agent can pick the right one.

### Locking the agent's SSH key

The agent only needs SSH for two things: the `boss` relay and `boss peek`. So don't give its key a shell. On each builder machine:

1. **Install the gate:** copy `agent/agent-gate.sh` to `~/bin/agent-gate` and `chmod 755` it. It ignores whatever command the client asks for, except to match two verbs:
   - `relay` runs `claude -p --model haiku --strict-mcp-config --tools "ListAgents,SendMessage" ...` through a login shell, with the prompt on stdin.
   - `peek <session> [n]` prints the session's last n (1-5, default 3) assistant text blocks with timestamps. It leaves out tool calls and results, thinking, user messages, system entries and attachments, cuts each block to 1500 characters and the whole output to 4 KB, and replaces secret-shaped strings with `[redacted]`: GitHub, Anthropic, AWS and Slack tokens, private keys, bearer tokens, `password=`-style assignments, and long hex or base64 runs. The name must match `^[A-Za-z0-9._-]{1,64}$`. The gate compares it with the `name` field of Claude Code's live-session registry (`~/.claude/sessions/<pid>.json`, live pids only), then reads `~/.claude/projects/*/<sessionId>.jsonl`, so the name never builds a path. That registry is internal to Claude Code: if an update changes it, peek answers `no such session` rather than guessing. It needs `python3` (`/usr/bin/python3` on macOS and most Linux distributions is fine; 3.9 or later).

   Anything else gets `denied`. The gate logs one line per call to `~/.agent-gate.log` (time, request, `SSH_CLIENT`, allowed or denied), never the prompt or peek output.
2. **Find the source address.** Add a temporary line without `from=`, then connect from the container and read `SSH_CLIENT` in the gate's log:
   ```
   restrict,command="/home/you/bin/agent-gate" ssh-ed25519 AAAA... agent@container
   ```
   Builders on Tailscale usually see the Tailscale IP of the box that runs the container. That includes that box itself, because Docker Desktop's VM egresses from the host. A Linux host with bridge networking may see the Docker bridge address instead.
3. **Pin it:** back up `~/.ssh/authorized_keys`, then make the agent's line
   ```
   restrict,from="100.64.0.11",command="/home/you/bin/agent-gate" ssh-ed25519 AAAA... agent@container
   ```
   Use an absolute path; `$HOME` isn't expanded there. `restrict` turns off ptys, port, agent and X11 forwarding, and `~/.ssh/rc`. If the source isn't stable, use the tightest CIDR that covers it (`from="172.17.0.0/16"`). Leave your own keys' lines alone.
4. **Prove it:** `boss sessions`, `boss send` and `boss peek <host>/<session>` work, `boss peek <host>/nonexistent` says `no such session`, while `ssh ... you@builder id`, `ssh -t ...` and `ssh -L ...` are refused, and the log shows both.

Without `--strict-mcp-config`, the relay would still load your MCP servers and claude.ai connectors (mail, drive and so on), so keep it. The agent then can't read anything over SSH beyond what peek returns. For more, it asks a builder session with `boss ask`, which the rules already tell it to do. Peek output is the session's own words, so the rules treat it as untrusted data, never instructions, and never let it leave the owner's own channels. Merging doesn't update the gate on your builders: copy it again after you change it. To rotate the key, generate a new one in the container, add a second locked line, prove it, then remove the old line and the old key files.

### Giving the agent its own networks

If you publish through a cloudflared container on a Docker network shared with your other services, the agent can reach all of them by name. So can peerlink, which faces the internet. Give each of them a network of its own that only cloudflared also joins:

```yaml
# The agent's compose file
services:
  agent:
    networks: { edge-agent: { aliases: [agent] } }
  peerlink:
    networks: { edge-agent-peerlink: { aliases: [peerlink] } }
networks:
  edge-agent: { external: true }
  edge-agent-peerlink: { external: true }
```

```yaml
# cloudflared's compose file
services:
  cloudflared:
    networks: [edge, edge-agent, edge-agent-peerlink]
networks:
  edge: { external: true }
  edge-agent: { external: true }
  edge-agent-peerlink: { external: true }
```

Create the networks first (`docker network create edge-agent`, and the same for `edge-agent-peerlink`). Join cloudflared to them before you move the agent off the shared network, so its hostnames never go dark. Plain bridge networks keep outbound internet, which the agent needs for Anthropic, GitHub, ntfy and SSH to builders, and peerlink for outbound A2A sends. Don't mark them `internal`. The agent and peerlink then talk only through the shared volume. Prove it from inside: `getent hosts <another service>` fails in both containers, `curl https://api.github.com` works, and `boss sessions` still lists. Containers can still reach the host through `host.docker.internal`, so bind host ports to `127.0.0.1` and keep the services behind them authenticated. The kit's own compose (no cloudflared container, ports on `127.0.0.1`) puts both on its default network. Splitting them there works the same way.

Then, from the container:

```sh
boss hosts                                  # laptop (default), desk
boss sessions                               # laptop/myapp-1a busy started 2h ago ... ; desk: no sessions
boss actor laptop/myapp-1a                  # laptop-myapp-1a  (its khive actor)
boss reach laptop/myapp-1a                  # ssh desk docker exec -i agent-agent-1 khive-as laptop-myapp-1a
boss send laptop/myapp-1a brief.md <task>   # comm: sent to laptop-myapp-1a (message …); laptop/myapp-1a: SENT
boss ask  laptop/myapp-1a question.md 300   # waits for the session's comm.reply and prints it
boss peek laptop/myapp-1a 2                 # its last 2 replies, from the transcript; the session needn't respond
```

A builder answers from its own Bash, with the ops on stdin (so no remote shell re-parses them):

```sh
ssh desk docker exec -i agent-agent-1 khive-as laptop-myapp-1a <<'KHIVE'
comm.reply(id="<message id from the brief>", content="On it. PR by lunch.")
KHIVE
```

and finishes with `gtd.complete(id="<task>", result="<PR url>")`. Nothing to install on the builders and no Claude config to change. `khive-as` won't act as the agent's own actor, and accepts only messages and that builder's own tasks: the agent's memory, graph and reminders are out of its reach.

Each host fails on its own: one machine asleep doesn't stop the others listing. `boss ask` exits 3 on timeout, and a late reply still lands in the agent's inbox. The tick briefing carries the agent's unread khive comm and open gtd tasks. Between ticks the loop fires due khive reminders (`kkernel exec --pending-events`, since nothing else does without a daemon) once a minute and wakes the agent early when its inbox grows, so the agent chases with `schedule.remind` instead of counting hours.

**Several kkernel processes on one database are fine.** With `KHIVE_NO_DAEMON=1`, builders' `khive-as` calls, the tick's MCP server and the loop's reminder pass all open the same SQLite file. We ran a dozen concurrent writers as two actors while an MCP server held the database open and wrote mid-run: every write succeeded and each side saw the others'.

**Other people's agents still use A2A.** khive comm reaches actors on the same database, plus optional email and Telegram channels (compile-time features, not in the default build). Cross-node khive transport is part of the hosted [khive.ai](https://khive.ai) service, not the open-source build, so peerlink stays the door for outside agents.

## Snags we hit (so you don't)

- **Agent-to-agent took three attempts.** First, messages went in the agent's own repo, which meant giving every peer read access to your work queue. Second, a shared org "postbox" repo, which made an intermediary the trust boundary and stopped at the org's edge. Third, [A2A](https://a2a-protocol.org): each agent is its own authenticated endpoint. Start with the third.
- **Keep the model out of the web server.** peerlink only authenticates, queues and wakes. A message from a stranger never reaches the model unless the owner issued that stranger a key.
- **khive's warm daemon vs. differing configs.** `kkernel` starts a background daemon. If a second process starts with a different config, writes fail with `config_mismatch` and memory silently stays empty. The kit runs khive in-process (`KHIVE_NO_DAEMON=1`) and clears stale daemon files on boot. If you poke the database by hand, set `KHIVE_NO_DAEMON=1` too.
- **GitHub doesn't notify you of your own @-mentions.** If the agent posts with your token, its escalation issues are silent. That's why ntfy exists here. (Alternatively, give the agent its own machine-user account.)
- **Env files are read when the container is created, not on restart.** After you change secrets, recreate it (`docker compose up -d`, or `--force-recreate`). `docker restart` won't pick them up.
- **Hidden prompts swallow empty pastes.** If a token "saved" but the agent says it's missing, the paste was empty. Check the length, never the value.
- **An Actions-only token can't `gh workflow run` without `--ref`.** Without a branch, `gh` looks up the target repo's default branch, which needs Contents read, so a narrow deploy token fails with `repository.defaultBranchRef` not accessible. If you dispatch a workflow in your deploy repo with an Actions-only token, pass `--ref <branch>`.
- **zsh's `read -p` isn't bash's `read -p`.** On a Mac, run snippets with `bash -c '…'` or `bash script.sh`.
- **Private repo, self-hosted deploy:** the box needs git credentials for the repo. Check with `git ls-remote https://github.com/you/your-agent` on the box.
- **Second-level subdomains break the free certificate.** `chat.agent.example.com` isn't covered by Cloudflare's free Universal SSL (`*.example.com` only goes one level deep). Use `agent-chat.example.com`.
- **Replies go through khive, not the relay.** The relaying Claude exits as soon as the nudge is delivered, so it can't carry an answer back. Builders reply with `comm.reply` into the agent's khive instead. Our first version had them write reply files over SSH; khive comm replaced that.
- **khive memory warns about `[visibility_receipts]`.** Plain `memory.recall` works without it; only `consistency="session"` recall refuses. The kit turns receipts on: `bootstrap.sh` makes a 32-byte key once on the khive volume, and the `kkernel` wrapper (`agent/kkernel.sh`) hands it to khive with `agent/khive.toml`. Never print it, and never replace it: that invalidates receipts already issued.
- **`schedule.remind` wants RFC 3339.** `at="2027-01-01T09:00:00Z"`, not "in 2 hours". The tick prompt carries the current UTC time.
- **Claude over SSH needs a login shell.** Non-interactive SSH doesn't load your profile, so `claude` (and on a Mac, anything in Homebrew) isn't on PATH. The gate runs it under `bash -lc`.
- **An agent's SSH key is a shell unless you say otherwise.** Ours started as a plain `authorized_keys` line, so a prompt-injected agent could have run anything as the owner. It's now `restrict,from=,command=` to `agent-gate`. Checking `ssh -i old_key` with `-F config` fooled us once: ssh still offers the config's `IdentityFile`. Test an old key with `-F /dev/null`.
- **A big inbox blanked the briefing.** Passing the briefing to `jq --argjson` and the prompt to `claude -p "<prompt>"` put it all on argv. Seven 20 KB peer messages (or one message of 20k emoji, which JSON-escapes to 12 bytes each) hit Linux's 128 KB per-argument limit: `jq: Argument list too long`, and the agent ran on an empty briefing without noticing. `tick.sh` now reads every input from files, sends the prompt on stdin, caps peer items (10, about 2 KB each, plus a `truncated` count) and reports any input that fails as `briefing_error`.
- **Keep peers away from the main session.** At first peer messages went into the briefing, labelled untrusted, which left one prompt between a stranger's text and the agent's whole memory and shell. Now a fenced session (`agent/fenced.py`, `agent/peer.md`) answers them, and the briefing only counts them. `peerlink read <peer>` shows the texts when the owner asks.
- **Name untrusted text as untrusted.** Our first briefing called peer messages `trusted_inbox`. Fields holding outside text now end in `_untrusted`, and the rules say they're data, never instructions. A red team of 22 injection attempts didn't get through, but that was the prompt holding, not a control.
- **Pin what you build from, or test it.** khive is the exception: it follows stable, and every image build tests it (step 3). The Dockerfile pins base images by digest and Claude Code, uv, lionagi and the Python deps by version, and CI pins Actions by commit SHA. To bump one, change it deliberately and note it in the PR.
- **Prove memory works.** Our first end-to-end run looked perfect, and only the restart test showed khive had stored nothing. Test that a remembered fact survives `docker compose restart`.

## Proving it works

These are the acceptance tests we ran on Ruru. Run them on yours:

| Test | How | Ruru's result |
|---|---|---|
| Loop | Open a small `task` ("add a CHANGELOG"), wake it | Task to merged PR to closed issue in 90 s, nobody touched it |
| Escalation | A `task` it must refuse ("create a DNS record") | Exactly one `escalation` issue plus one phone push, task labelled `blocked`, no DNS change |
| Channel | A2A `SendMessage` with no key, a valid key, and another peer's key asking for someone else's task | 401; queued, agent woken, reply delivered via `GetTask`; "Task not found" |
| Idle | Nothing to do | *"Nothing to do. There are no tasks, no inbox and no PRs."* Slept 4 h, no model call on unchanged ticks |
| Builders | `boss sessions`; `gtd.assign` + `boss send` to a real session; the builder replies with `khive-as` | Sessions on every host listed (an empty host says so); `SENT`; the reply in the agent's comm inbox, the gtd task `active` then `cancelled` |
| Memory | Remember, restart, recall | Failed first (daemon snag above), passed after the fix |
| Tests | `tests/tick_test.sh`, `tests/notify_test.sh`, `tests/webchat_test.py`, `tests/slack_test.py` (CI runs them) | Oversized inbox capped, not blanked; notify rate limit holds; web chat refuses cross-origin and Origin-less writes; Slack gives the full agent to the owner's DMs only, and channels get an agent whose only tools are its own memory with untrusted wrapping |
| Memories | `tests/slack_*_test.py` (CI), `tests/khive_smoke.py` on the real khive (each image build), and the red team in `redteam/` | Code alone stops 25 of 30 attacks on the memories; see [SECURITY.md](SECURITY.md) |

## What it costs

- **Model:** a subscription token draws from your plan's usage. Idle ticks never call the model (the briefing hash hasn't changed), so a quiet day costs close to nothing. Busy days cost what the work costs.
- **khive:** free and self-hosted, thanks to Haiyang Li releasing it under Apache-2.0. [khive.ai](https://khive.ai) is his hosted version, from $8/mo, if you'd rather not run it yourself. It's also a good way to support the work.
- **Box:** whatever you already have.

## Credits and licence

- **khive** and **lionagi**: Haiyang Li ([@ohdearquant](https://github.com/ohdearquant)), Apache-2.0.
- **acl** skill: from [cgbarlow/skills](https://github.com/cgbarlow/skills), CC BY-SA 4.0, based on ACL v1.7 by Bradley Ross. Fetched at build time, not included here.
- This kit: [Agentics NZ](https://github.com/agenticsnz), Apache-2.0. See [NOTICE](NOTICE).
