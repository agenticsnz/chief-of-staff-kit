"""Shared conversation tests: catching up, fresh starts, limits, deletion. Usage: python3 tests/chats_test.py"""
import json
import os
import pathlib
import stat
import sys
import tempfile
import time

os.environ["AGENT_LEARN"] = "0"
os.environ["AGENT_STATE"] = str(pathlib.Path(tempfile.mkdtemp()) / "state")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "agent"))
import chats  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok   " if ok else "FAIL ") + name)
    fails += not ok


check("nothing said, nothing shown", chats.catch_up("slack-dm") == "")
chats.record("slack-dm", "one", "two")
check("the log is private", stat.S_IMODE(chats.LOG.stat().st_mode) == 0o600)
check("a place isn't shown its own turns", chats.catch_up("slack-dm") == "")
check("another place is", "Slack DM, owner: one" in chats.catch_up("web:a") and "Slack DM, you: two" in chats.catch_up("web:a"))
chats.record("web:a", "three", "four")
check("only what's new since its last turn", "one" not in chats.catch_up("web:a") and "three" in chats.catch_up("slack-dm"))
check("two web conversations are two places", "web chat, owner: three" in chats.catch_up("web:b"))
chats.fresh("slack-dm")
check("a fresh start drops what came before", chats.catch_up("slack-dm") == "")
chats.record("web:a", "five", "six")
check("but not what comes after", "five" in chats.catch_up("slack-dm"))
chats.forget("web:a")
check("a deleted conversation is gone", "five" not in chats.LOG.read_text() and "one" in chats.LOG.read_text())
chats.LOG.write_text(json.dumps({"at": time.time() - 4 * 86400, "place": "web:z", "who": "owner", "text": "ancient"}) + "\nnot json\n")
check("old turns and broken lines are skipped", chats.catch_up("slack-dm") == "")
for i in range(chats.KEEP):
    chats.record("web:a", f"q{i} " + "x" * 5000, "a")
out = chats.catch_up("slack-dm")
check("size is capped, newest kept", len(out) < chats.ALL_MAX + 2500 and f"q{chats.KEEP - 1} " in out and len(chats.LOG.read_text().splitlines()) == chats.KEEP)
chats.LOG = pathlib.Path("/dev/null/nope")
chats.record("web:a", "x", "y")
check("a broken log never breaks a chat", chats.catch_up("slack-dm") == "")
sys.exit(1 if fails else 0)
