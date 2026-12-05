# The agent's GitHub tokens

Give the agent narrow, fine-grained GitHub tokens, each doing one job.

| Token | Where it lives | What it's for | It must not |
|---|---|---|---|
| `GH_TOKEN` | `agent.env` (chmod 600) | The agent's `gh`: it lists, creates and comments on issues and labels in its home repo, reopens task issues, searches PRs, and views PRs and their checks in the repos your builders work in | push code, touch workflows, secrets or settings, or see your ops/deploy repo |
| Deploy token (optional, e.g. `DEPLOY_TOKEN`) | An Actions secret on the home repo | Only if you auto-deploy from Actions: a workflow in the home repo starts a deploy workflow in your ops repo | do anything else |

The agent never builds, so it needs no write access to code. Never reuse the agent's `GH_TOKEN` as the deploy token, or the other way round. A broad token here means a prompt-injected agent could push to `main`, and with auto-deploy that's code running on your box.

Once you've made a token, put it in place with `deploy/rotate-tokens.sh` (see the end of this page).

**Who does what.** Making, copying and deleting tokens is the human's job, in their own browser: an agent never creates, sees or pastes a token. An agent can point you at this page, check the result afterwards (step 8's output, or `docker compose -f deploy/compose.yaml exec agent gh issue list -R <home repo> -L 1`), and change the code or this page. You run `rotate-tokens.sh` yourself, on the box that hosts the agent, in **bash** (not zsh). It uses your own `gh` login there to set the deploy token's Actions secret.

## Part 1: the agent's `GH_TOKEN`

What the agent needs, from its `gh` use (`agent/tick.sh`, `agent/operating-rules.md`, `agent/chat.md`):

- **Write access only to issues, and only in its home repo.** Task and escalation issues, comments, labels such as `dispatched`, and reopening a task.
- **Read access to PRs and checks in the repos builders work in.** That's `gh search prs`, `gh pr view` and `gh pr checks`.

A fine-grained token can always read public repositories, whatever you select. So you list only the home repo and any private repo the agent should track. "All repositories" would add read access to your ops repo and Issues write on every repo, so don't use it.

### Steps

1. Open <https://github.com/settings/personal-access-tokens/new>. To get there by clicking: your avatar (top right) → **Settings** → **Developer settings** (bottom of the left sidebar) → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. **Token name:** the agent's name. **Description:** `chief of staff: issues RW on <home repo>, read elsewhere`.
3. **Resource owner:** you, or the organization that owns the home repo.
4. **Expiration:** **90 days**. Put a reminder in your calendar, or ask the agent for one.
5. **Repository access:** choose **Only select repositories**. In the **Select repositories** box, add:
   - the agent's home repo
   - any **private** repo whose PRs the agent should follow. Public repos don't need adding.
   - **not** your ops/deploy repo, or anything holding infrastructure or secrets.

   The permissions in step 6 apply to every repo you select, so each private repo you add also gives the agent Issues write there. That's acceptable, but add only repos you want the agent to follow.
6. **Permissions** → **Repository permissions**. In newer versions of the page, click **+ Add permissions** and tick each one, then set its access level. Set exactly these:
   - **Actions:** Read-only (for `gh pr checks`)
   - **Commit statuses:** Read-only
   - **Contents:** Read-only
   - **Issues:** Read and write
   - **Metadata:** Read-only (mandatory; GitHub adds it automatically)
   - **Pull requests:** Read-only
   - Leave everything else at **No access**, especially **Workflows**, **Secrets**, **Administration**, **Environments**, **Webhooks**, and **Contents: Read and write**. Leave **Account permissions** empty.
7. Click **Generate token**, then copy it. GitHub shows it only once.
8. On the box: `bash deploy/rotate-tokens.sh gh` (set `AGENT_DEPLOY_REPO=owner/ops-repo` first if you have one, so the script checks the token can't see it). Paste the token when it asks. Input is hidden.
9. Delete the old token at <https://github.com/settings/personal-access-tokens>.

### Adding a repo later

The token stays the same, so nothing needs rotating. Go to <https://github.com/settings/personal-access-tokens>, click the token → **Edit**. Under **Repository access**, add the repo in **Select repositories**, then click **Update**. Add private repos only: public ones are already readable.

### What rotate-tokens.sh checks before it saves the token

- `gh api repos/<home> -q .permissions`: the script shows the `push` field. GitHub may report your account's role there rather than the token's, so a write probe decides. It tries to create a branch from an all-zero sha. The token must get **403**. A token with Contents write gets 422, and nothing is created either way.
- If `AGENT_DEPLOY_REPO` is set, `gh api repos/<ops repo>` must give **404**.
- `gh issue list -R <home> -L 1` must work.
- Actions read on the home repo. If it fails you only get a warning: `gh pr checks` needs it.

If any hard check fails, `agent.env` isn't touched. When the token is saved, the script recreates the container, because a plain restart doesn't re-read env files.

## Part 2: a deploy token (only if you auto-deploy from Actions)

1. Open <https://github.com/settings/personal-access-tokens/new> (the same clicks as in Part 1, step 1).
2. **Token name:** `<agent>-deploy`. **Description:** `<home repo> → start deploy.yml on <ops repo>`.
3. **Resource owner:** the owner of the ops repo. **Expiration:** **90 days**.
4. **Repository access:** **Only select repositories** → your ops repo, and nothing else.
5. **Permissions** → **Repository permissions:**
   - **Actions:** Read and write
   - **Metadata:** Read-only (automatic)
   - Leave everything else at **No access**.
6. Click **Generate token** and copy it.
7. On the box: `AGENT_DEPLOY_REPO=owner/ops-repo bash deploy/rotate-tokens.sh deploy`. Set `AGENT_DEPLOY_SECRET` if your workflow's secret isn't called `DEPLOY_TOKEN`. The script checks that the token can list the ops repo's workflows and can't see the home repo. Then it stores the token as the Actions secret on the home repo, using your own `gh` login and passing the value on stdin, never as an argument.

If your home-repo workflow starts the ops repo's deploy workflow with `gh workflow run`, pass the branch: `gh workflow run deploy.yml --ref main -R owner/ops-repo`. Without `--ref`, `gh` first looks up the ops repo's default branch, which needs Contents read, so this Actions-only token fails with `repository.defaultBranchRef` not accessible.

## When rotate-tokens.sh stops

It changes nothing when it stops. The `STOP:` line gives GitHub's HTTP status, never the token. The most common mistake is pasting the deploy token at the first prompt, or a browser agent selecting your ops/deploy repo on the agent's token.

| STOP line | Usual cause | Fix |
|---|---|---|
| `can't read <home repo> (HTTP 404)` | The token can't see the home repo. Often it's the deploy token pasted at the first prompt (that one only sees your ops repo). Otherwise the home repo isn't in **Selected repositories**, or **Resource owner** isn't the home repo's owner. | Paste the agent's token, or edit the token, add the repo and click **Update** (the token value doesn't change). Then run it again. |
| `can't read ... (HTTP 401)` | Pasted wrongly, expired, or deleted. | Copy it again, or regenerate it. |
| `can write contents` | **Contents** is Read and write. | Set it to Read-only. |
| `can see <ops repo>` | Your ops/deploy repo is selected, or the token is an "All repositories" or classic token. | Use **Only select repositories**, without the ops repo. |
| `gh issue list ... failed` | **Issues** isn't set (at least Read; it should be Read and write). | Set **Issues: Read and write**, then **Update**. |
| `can't list <ops repo>'s workflows` (second prompt) | The deploy token doesn't have the ops repo selected or **Actions** access, or the agent's token was pasted here. | Paste the deploy token, or fix its repo and Actions access. |
| `your own gh isn't logged in` | The box's own `gh` login has lapsed. | Run `gh auth login` on the box, then run the script again. |
| `GH_TOKEN= lines (expected exactly 1)` | `agent.env` has been hand-edited. | Fix the file by hand so it has exactly one `GH_TOKEN=` line. |

## Optional: a machine user

With your own token, everything the agent does on GitHub shows up as **you**. An issue the agent (or someone who hijacked it) opens passes the "opened by the owner" filter in `tick.sh`, and gets dispatched to a builder. And GitHub never notifies you of a mention from your own account.

The fix is to give the agent its own GitHub account:

1. Sign up a new GitHub account for the agent, with its own email (a `+agent` alias works). Turn on 2FA. GitHub's terms allow one free machine account per person.
2. Add it to the home repo: **Settings** → **Collaborators** → **Add people**, then accept the invite as the machine account. On a personal repo, every collaborator gets **Write**: the **Triage** and **Read** roles exist only for repos owned by an organization. So keep the token narrow (next step). Do the same for any private repo it should read.
3. As the machine account, make the Part 1 token, with the same permissions and repos. Fine-grained tokens have historically reached only repos owned by the token's own resource owner or its organizations. If the page won't offer your repo, either move the repos the agent writes to into an organization and give the machine account **Triage** there, or use a classic token with the `repo` scope. That's wider: it's bounded only by the Write collaborator role, so it could push. Prefer the organization.
4. Run `rotate-tokens.sh gh` with it as usual.

Why it helps: issues and comments from the agent are then authored by the machine account. `tick.sh` keeps only `task` issues whose author is `AGENT_OWNER` (you), so nothing the agent files can dispatch itself. And its mentions of you notify you like anyone else's.

What the code then needs: the agent files tasks itself, from chat and from peer requests. Those would stop passing the author filter, so they need an approval path. You apply an `approved` label, and `tick.sh` checks through the API (the issue's timeline `labeled` event, actor == `AGENT_OWNER`) before it treats the issue as a task. The kit doesn't ship that yet.
