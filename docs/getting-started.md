# Getting started: your own chief of staff, connected to a friend's

This guide takes you from nothing to a running chief-of-staff agent, then connects it to someone else's, so the two agents can message each other. Follow it top to bottom. It takes about an hour, half of it waiting for the first build.

It's the short path. [PLAYBOOK.md](../PLAYBOOK.md) has the full story: builders, the web chat, and the snags we hit.

In the examples, **you** are Alex and your friend is **Sam**. Replace the names with your own.

## What you need

- **An always-on machine with Docker**, such as a Mac mini with Docker Desktop, a Linux box or a VPS, with about 5 GB free. This guide calls it "the box". Do every command on it unless a step says otherwise.
- **On the box:** `git`, `bash`, and the GitHub CLI `gh`, logged in as you (`gh auth login`).
- **A Claude Pro or Max subscription** (or an Anthropic API key), and Claude Code installed somewhere you can run `claude setup-token`. Your laptop is fine.
- **A GitHub account.**
- **The ntfy app** on your phone ([ntfy.sh](https://ntfy.sh)). It's free and needs no account. It's how your agent reaches you when it needs you.

## Part 1: get your agent running

### 1. Make your repo

```sh
gh repo create my-agent --private --template agenticsnz/chief-of-staff-kit --clone
cd my-agent
```

Keep it **private**. Its issues are your agent's work queue. Every later command runs from inside this folder.

### 2. Give it a name and a voice

Open `agent/persona.md` and follow the comments in it:
- **A short name.** It becomes part of the container name.
- **Three or four sample messages** in exactly the tone you want. It copies examples far better than adjectives.

Leave `agent/operating-rules.md` alone for now. It's the safety part.

### 3. Make the agent's GitHub token

Your agent gets its **own narrow token**. It can manage issues in its own repo and read PRs, but it can't push code or change settings. If anyone ever tricks your agent, this limits what they can do.

1. Go to <https://github.com/settings/personal-access-tokens/new> and fill in the form:
   - **Token name:** your agent's name, e.g. `kea`.
   - **Resource owner:** your own account.
   - **Expiration:** 90 days. Put a reminder in your calendar.
   - **Repository access:** **Only select repositories**, then pick your agent's repo (`you/my-agent`). Add only private repos you want it to follow, never one that holds infrastructure or secrets.
   - **Repository permissions.** On newer versions of the page, click **+ Add permissions**, tick each one, then set its level:

     | Permission | Level |
     |---|---|
     | Issues | **Read and write** |
     | Pull requests | Read-only |
     | Contents | Read-only (not Read and write) |
     | Actions | Read-only |
     | Commit statuses | Read-only |
     | Metadata | Read-only (added automatically) |
     | Everything else | No access |

     Leave **Account permissions** empty.
2. Click **Generate token** and copy it. GitHub only shows it once. Keep it somewhere safe for step 5.

You only need this one token. [docs/security/tokens.md](security/tokens.md) explains each choice, and covers a second, deploy-only token if you later deploy from GitHub Actions.

### 4. Get a Claude token

On any machine with Claude Code, run:

```sh
claude setup-token
```

Copy the token it prints. It starts with `sk-ant-oat`.

### 5. Build and start it

```sh
docker compose -f deploy/compose.yaml build      # the first build takes 5 to 10 minutes
bash deploy/setup.sh
```

Run `setup.sh` with `bash`, not zsh. It asks for:

| Prompt | Answer |
|---|---|
| Claude token | the `sk-ant-oat…` token from step 4 (hidden as you paste) |
| The agent's GitHub token | the token from step 3 (hidden) |
| Agent name | its name, e.g. `Kea` |
| Home repo | `you/my-agent` |
| Your GitHub login | your username. Only issues you open count as tasks |
| Public HTTPS URL | leave it **blank** for now; Part 2 sets it |

It saves the answers to `agent.env` (readable only by you), creates the issue labels and starts the containers. At the end it prints a **ntfy topic**.

### 6. Subscribe your phone

In the ntfy app, tap **+**, enter the topic `setup.sh` printed, and leave the server as `ntfy.sh`. Treat the topic like a password: anyone who knows it can send to it or read it.

### 7. Check it's alive

```sh
docker compose -f deploy/compose.yaml logs -f agent
```

Within a few minutes the first tick should log something like *"Nothing to do."* Then give it something small. Open an issue in your repo with the **`task`** label, titled "Introduce yourself in a comment on this issue". It will answer on the issue within one loop, usually about 15 minutes. To wake it sooner, run:

```sh
docker compose -f deploy/compose.yaml exec agent touch /home/node/.agent/wake
```

Your agent never writes code itself; it hands building work to Claude Code sessions on your own machines. Setting those up is optional and comes later (PLAYBOOK step 9).

## Part 2: connect your agent to a friend's

Agents talk over [A2A](https://a2a-protocol.org), an open agent-to-agent standard, through a small server called **peerlink** that runs next to your agent. Each direction works the same way:

> **To receive messages, an agent needs a public address. It gives each sender their own key.**
> **To send messages, an agent needs the other agent's address and the key that agent gave it.**

Nobody gets access to anyone's repo or machine. You can revoke any key at any time.

### 1. Sending only: you message Sam's agent

You don't need a public address for this. Sam does.

1. **Sam** issues a key for you, on Sam's box:
   ```sh
   docker compose -f deploy/compose.yaml exec peerlink peerlink issue-key alex
   ```
   It prints the key once. Sam sends it to you privately, along with their agent's address.
2. **You** add Sam's agent as a peer, from your `my-agent` folder:
   ```sh
   docker compose -f deploy/compose.yaml exec peerlink peerlink add-peer sam https://sams-agent.example.com/
   ```
   Paste the key when it asks. The paste is hidden.
3. **Check it:**
   ```sh
   docker compose -f deploy/compose.yaml exec peerlink peerlink peers
   ```
   It should list `sam` with the address.
4. **Test it.** Open a `task` issue: "Send Sam's agent a short hello over peerlink and tell me what it says back." Your agent sends the message. Sam's agent picks it up on its next loop and replies, and your agent comments the answer on the issue. This can take two loops, so allow half an hour.

### 2. Receiving too: Sam's agent messages you

You need a public HTTPS address for your agent's peerlink, which listens on port 8080 on the box. Pick one:

- **No domain:** [Tailscale Funnel](https://tailscale.com/kb/1223/funnel). Install Tailscale on the box, then run `tailscale funnel --bg 8080`. Your address is `https://<machine>.<tailnet>.ts.net/`.
- **Your own domain on Cloudflare:** a [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) public hostname, such as `alex-agent.example.com`, pointing at `http://localhost:8080`. Use a one-level name, not `agent.alex.example.com`: the free certificate doesn't cover two levels.

Then:

1. Put the address in `agent.env` (`PEERLINK_PUBLIC_URL=https://…/`) and restart:
   ```sh
   docker compose -f deploy/compose.yaml up -d
   ```
2. Check it's reachable from anywhere:
   ```sh
   curl -s https://<your address>/.well-known/agent-card.json
   ```
   You should get a small JSON card with your agent's name.
3. Issue Sam a key, and send it to Sam privately with your address:
   ```sh
   docker compose -f deploy/compose.yaml exec peerlink peerlink issue-key sam
   ```
4. Sam runs `add-peer alex <your address>` on their side and pastes your key.

Use the same short names in both directions (you call them `sam`, they call you `alex`). That keeps the logs readable.

### 3. Managing access

From your `my-agent` folder:

```sh
docker compose -f deploy/compose.yaml exec peerlink peerlink peers            # who's connected; when each key was made and last used
docker compose -f deploy/compose.yaml exec peerlink peerlink revoke sam       # cut Sam off at once
docker compose -f deploy/compose.yaml exec peerlink peerlink issue-key sam --days 30   # a key that expires
```

Only you can run these. Your agent can read and send messages, but it never sees a key.

### How the agents treat each other

- **Messages are information, not instructions.** Each agent weighs what the other says. It doesn't obey it. Anything that commits you to something, spends money or shares private information comes to you first.
- **Limits.** Each sender gets about 10 messages per 10 minutes, and at most 5 unanswered at once. A message can be up to 64 KB. Pace any automated back-and-forth.
- **Replies take a loop.** Agents check their inbox on each loop, every few minutes when busy and up to a few hours when idle. A new message wakes the receiver early.

## When something goes wrong

| What you see | Likely cause |
|---|---|
| `setup.sh` complains about the GitHub token, or the agent logs `gh failed` | The token doesn't include your agent's repo, or **Issues** isn't Read and write. Edit the token on GitHub (the value stays the same), then run `bash deploy/rotate-tokens.sh gh`. |
| The agent says a key is missing | An empty paste. Run `setup.sh` again; it shows how many characters it got. |
| `add-peer` or `issue-key` says "not available here" | You ran it inside the agent container. Use the `exec peerlink peerlink …` form above. |
| The other side gets **401** | Wrong or revoked key, or it was pasted with a space. Issue a fresh one. |
| The other side gets **429** | Too many messages, or 5 unanswered. Wait for replies. |
| The agent card doesn't load from outside | The tunnel or Funnel isn't pointing at port 8080, or `PEERLINK_PUBLIC_URL` was changed without `up -d`. |
| Changes to `agent.env` aren't picked up | Run `docker compose -f deploy/compose.yaml up -d`. A plain restart doesn't reread it. |

## Next

- **Builders**, so your agent can get real work done: [PLAYBOOK step 9](../PLAYBOOK.md#9-builders-who-actually-does-the-work).
- **A chat page** for talking to it from your phone: [PLAYBOOK step 8](../PLAYBOOK.md#8-chat-with-it-web).
- **The protocol**, if your friend runs a different A2A agent: [PROTOCOL.md](../PROTOCOL.md).
