"""An in-memory kkernel for tests, with khive's habits: each database is separate, but within one, ids are looked up
across namespaces. Set as subprocess.run in the module under test. tests/khive_smoke.py checks the real one."""
import json
import pathlib
import subprocess
import uuid


class FakeKhive:
    def __init__(self):
        self.dbs, self.runs, self.down, self.tick = {}, [], set(), 0

    def rows(self, path):
        return self.dbs.setdefault(self.where(path), {})

    def where(self, path):
        """A database is its file, wherever a move has put it: the fake file holds its key."""
        p = pathlib.Path(path)
        if not p.exists():
            p.write_text(uuid.uuid4().hex)
        return p.read_text()

    def __call__(self, cmd, **kw):
        self.runs.append((cmd, kw))
        path = cmd[cmd.index("--db") + 1]
        if any(d in path for d in self.down):
            return subprocess.CompletedProcess(cmd, 1, "", "can't open the database")
        rows, out = self.rows(path), ""
        if cmd[1:3] == ["db", "import-notes"]:
            for r in map(json.loads, pathlib.Path(cmd[-1]).read_text().splitlines()):
                rows.setdefault(r["full_id"], r)
        elif cmd[1] == "exec":
            ns = cmd[cmd.index("--namespace") + 1]
            out = json.dumps({"results": [self.verb(rows, ns, op["tool"], op["args"]) for op in json.loads(cmd[-1])]})
        return subprocess.CompletedProcess(cmd, 0, out, "")

    def verb(self, rows, ns, verb, a):
        here = sorted((r for r in rows.values() if r["namespace"] == ns), key=lambda r: r["created_at"], reverse=True)
        if verb == "memory.remember":
            i, self.tick = str(uuid.uuid4()), self.tick + 1
            rows[i] = {"id": i, "full_id": i, "content": a["content"], "properties": a["properties"], "namespace": ns, "kind": "memory",
                       "created_at": f"2026-12-20T{self.tick // 3600:02}:{self.tick // 60 % 60:02}:{self.tick % 60:02}Z"}
            return {"ok": True, "result": {"id": i[:8]}}
        if verb == "memory.recall":
            return {"ok": True, "result": here[:a["limit"]]}
        if verb == "list":
            page = here[a.get("offset", 0):][:min(a["limit"], 500)]
            return {"ok": True, "result": {"items": page, "has_more": a.get("offset", 0) + len(page) < len(here)}}
        full = next((i for i in rows if i.startswith(a["id"])), None)
        if not full:
            return {"ok": False, "error": "not found"}
        return {"ok": True, "result": rows[full] if verb == "get" else rows.pop(full) and {"deleted": True}}
