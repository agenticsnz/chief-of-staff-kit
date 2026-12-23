"""What the agent can look up about itself where other people can read the answer: the public repo it's built from.

Only what anyone can already see on GitHub: it's fetched with no token, so a private repo gives nothing. Issues count only when
someone whose work is in the repo opened them, and comments not at all, because anyone can write those. The model gets two tools
(place_memory.py offers them): search, and read one file or issue. It can't choose the repo.

khive has no pack that reads a git repo, and copying one into its memory would go stale, so this keeps one copy in a temp file
and fetches it again when it's over an hour old.
"""
import io
import json
import math
import os
import pathlib
import re
import tarfile
import tempfile
import time
import urllib.request

REPO = os.environ.get("AGENT_ABOUT_REPO") or "agenticsnz/chief-of-staff-kit"
CACHE = pathlib.Path(tempfile.gettempdir()) / f"about-{os.getuid()}.json"
FRESH = 3600
KINDS = (".md", ".py", ".sh", ".yaml", ".yml", ".json", ".toml", ".example", "Dockerfile")
FILE_MAX, DOWNLOAD_MAX = 200_000, 20_000_000
PART, PARTS, LINES = 1800, 6, 200   # characters in a search result, results given, and lines read at once
INSIDERS = {"OWNER", "MEMBER", "COLLABORATOR", "CONTRIBUTOR"}   # the last has had a change merged


class CantLook(Exception):
    pass


def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "about-itself"}), timeout=20) as r:
        data = r.read(DOWNLOAD_MAX + 1)
    if len(data) > DOWNLOAD_MAX:
        raise ValueError("too big")
    return data


def fetch() -> dict:
    """Every text file and issue, as {name: {text, url}}. Read in memory: nothing from the archive is written under its own name."""
    out = {}
    with tarfile.open(fileobj=io.BytesIO(get(f"https://codeload.github.com/{REPO}/tar.gz/HEAD")), mode="r:gz") as tar:
        for m in tar:
            name = m.name.partition("/")[2]
            if m.isfile() and m.size <= FILE_MAX and name.endswith(KINDS):
                out[name] = {"text": tar.extractfile(m).read().decode("utf-8", "replace"), "url": f"https://github.com/{REPO}/blob/HEAD/{name}"}
    for i in json.loads(get(f"https://api.github.com/repos/{REPO}/issues?state=all&per_page=100")):
        if "pull_request" in i or i.get("author_association") not in INSIDERS:
            continue
        state = "OPEN: not finished" if i["state"] == "open" else "CLOSED: dropped" if i.get("state_reason") == "not_planned" else "CLOSED: done"
        out[f"#{i['number']}"] = {"text": f"{i['title']}\n[{state}]\n\n{i.get('body') or ''}"[:FILE_MAX], "url": i["html_url"]}
    return out


def everything() -> tuple[dict, float]:
    """The repo, and when it was fetched. An old copy is better than none."""
    try:
        kept = json.loads(CACHE.read_text())
        if kept["repo"] != REPO:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        kept = None
    if kept and time.time() - kept["at"] < FRESH:
        return kept["found"], kept["at"]
    try:
        kept = {"repo": REPO, "at": time.time(), "found": fetch()}
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError) as ex:
        if not kept:
            raise CantLook(f"couldn't read the repo just now ({type(ex).__name__}); say so, don't guess") from ex
        return kept["found"], kept["at"]
    fd, part = tempfile.mkstemp(dir=CACHE.parent)
    with os.fdopen(fd, "w") as f:
        json.dump(kept, f)
    os.replace(part, CACHE)
    return kept["found"], kept["at"]


def words(text: str) -> list[str]:
    return [w.rstrip("s") for w in re.findall(r"[a-z0-9]{3,}", text.lower())]


def passages(text: str) -> list[tuple[int, str]]:
    """Runs of whole lines, about PART characters each, with the number of the first. A very long line is a passage of its own."""
    out, start, held = [], 1, []
    for n, line in enumerate(text.splitlines(), 1):
        if held and sum(map(len, held)) + len(line) > PART:
            out.append((start, "\n".join(held)[:PART * 2]))
            start, held = n, []
        held.append(line)
    return out + ([(start, "\n".join(held)[:PART * 2])] if held else [])


def heading(at: float) -> str:
    return (f"[From the public repo {REPO}, as of {time.strftime('%F %H:%M', time.gmtime(at))} UTC. Files are what's built. An issue is what was "
            "asked for: its state says whether it's done. Give the link for what you say.]")


def search(query: str) -> str:
    """The passages that share the most telling words with the query."""
    found, at = everything()
    want = set(words(query))
    parts = []
    for name, f in found.items():
        for i, text in passages(f["text"]):
            parts.append((name, i, text, set(words(f"{name} {text}")), f["url"]))
    weight = {w: math.log(len(parts) / n) for w in want if (n := sum(w in p[3] for p in parts))}
    scored = [(sum(weight.get(w, 0) for w in want & p[3]) * (0.5 if p[0].startswith(("tests/", "redteam/")) else 1), p) for p in parts]
    best = [p for score, p in sorted(scored, key=lambda s: -s[0])[:PARTS] if score > 0]
    if not best:
        return heading(at) + "\nNothing about that. Files: " + ", ".join(sorted(found))[:3000]
    return "\n\n".join([heading(at), *(f"== {name}, from line {i} ({url})\n{text}" for name, i, text, _, url in best)])


def read(name: str, start: int = 1) -> str:
    found, at = everything()
    if name not in found:
        raise CantLook("no such file or issue there. These are: " + ", ".join(sorted(found))[:3000])
    lines, i = found[name]["text"].splitlines(), max(start, 1) - 1
    more = f"\n[{len(lines) - i - LINES} more lines: read on from line {i + LINES + 1}]" if len(lines) > i + LINES else ""
    return f"{heading(at)}\n== {name}, from line {i + 1} ({found[name]['url']})\n" + "\n".join(lines[i:i + LINES])[:20000] + more
