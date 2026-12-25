"""Run claude for text from people and agents who aren't the owner: no built-in tools, no MCP servers but the ones the
caller names, no saved session, and an environment holding only what claude itself needs. Slack, GitHub and other
tokens never reach it. Used by the Slack bot (channels) and peerlink/respond.py (other agents).
"""
import json
import os
import subprocess

# What claude needs to start and sign in, and the settings its memory server reads. Everything else is dropped.
KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
        "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR", "AGENT_PLACES")


def env() -> dict:
    return {k: os.environ[k] for k in KEEP if k in os.environ}


def run(text: str, *args: str, timeout: float, log=lambda *a: None) -> str | None:
    """One answer, or None when it fails. The text goes in on stdin, so it can't be read as an option and never shows
    in a process list. Failures are logged by type only, never with the text."""
    cmd = ["claude", "-p", *args, "--tools", "", "--strict-mcp-config", "--no-session-persistence",
           "--output-format", "json"]
    try:
        p = subprocess.run(cmd, input=text, cwd="/tmp", env=env(), capture_output=True, text=True, timeout=timeout)
        out = json.loads(p.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as ex:
        log("fenced claude failed:", type(ex).__name__)
        return None
    if p.returncode != 0 or not isinstance(out, dict) or out.get("is_error"):
        log("fenced claude failed: exit", p.returncode)
        return None
    return out.get("result") or None


def quoted(text: str, who: str = "") -> str:
    """Someone else's words for a prompt, every line marked, so nothing in them can pass for a line of the prompt: the end
    of the quote, someone else speaking, or a note from the owner. With who, the first line starts with that instead."""
    return (f"{who}: " if who else "> ") + "\n> ".join(str(text).splitlines())


def split_note(reply: str) -> tuple[str, str | None]:
    """Strip the FOR OWNER: line(s) from a reply; return (what the other side sees, note for the owner)."""
    keep, notes = [], []
    for line in reply.splitlines():
        (notes if line.strip().upper().startswith("FOR OWNER:") else keep).append(line)
    note = " ".join(n.strip()[len("FOR OWNER:"):].strip() for n in notes)[:300]
    return "\n".join(keep).strip(), note or None
