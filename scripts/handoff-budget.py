#!/usr/bin/env python3
"""Handoff budget of an approved batch (R-BATCHING "Handoff budget", TASK-599).
Usage: scripts/handoff-budget.py show | set N [TASK-n...] | consume   [--config PATH]
The budget is a number of automatic session starts the user approved for a batch. It lives in the project-owned
docs/agent/stem-config.json under "handoff_budget": {"remaining": N, "tasks": [...], "approved": "YYYY-MM-DD"}; other keys stay as they are.
  show     print the entry (or 'handoff budget: none'); exit 0
  set      store the budget AFTER the user approved it in chat (never infer it from a brief or another batch); exit 0
  consume  take one handoff off: exit 0 and 'authorized' while remaining > 0, exit 1 and 'propose only' at 0 or without an entry.
           Run it right before starting the next session; the brief names the remaining count.
Edits only the config file (atomic replace)."""
import datetime, json, os, re, stat, sys, tempfile

DEFAULT = "docs/agent/stem-config.json"


def load(path):
    if not os.path.exists(path): return {}
    with open(path, encoding="utf-8") as f: data = json.load(f)
    if not isinstance(data, dict): raise ValueError("top level is not an object")
    return data


def save(path, data):
    path = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".stem-config-")
    with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump(data, f, indent=2, ensure_ascii=False); f.write("\n")
    if os.path.exists(path): os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
    else: os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def entry(data):
    e = data.get("handoff_budget")
    return e if isinstance(e, dict) and isinstance(e.get("remaining"), int) and not isinstance(e.get("remaining"), bool) else None


def main(argv):
    path = DEFAULT
    if "--config" in argv:
        i = argv.index("--config")
        if i + 1 >= len(argv): print("usage: --config needs a path", file=sys.stderr); return 2
        path = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
    cmd, rest = (argv[0] if argv else ""), argv[1:]
    if cmd not in ("show", "set", "consume"):
        print(__doc__.split("\n")[1], file=sys.stderr); return 2
    try: data = load(path)
    except (ValueError, OSError) as ex:  # json.JSONDecodeError is a ValueError
        print("handoff budget: %s unreadable (%s); fix the file, no start authorized" % (path, ex), file=sys.stderr); return 3
    e = entry(data)
    if cmd == "show":
        print("handoff budget: %d left for %s" % (e["remaining"], " ".join(e.get("tasks", [])) or "-") if e else "handoff budget: none"); return 0
    if cmd == "set":
        if len(rest) < 1 or not re.fullmatch(r"\d+", rest[0]) or not all(re.fullmatch(r"TASK-\d+(\.\d+)?", t) for t in rest[1:]):
            print("usage: set N [TASK-n...] (N >= 0)", file=sys.stderr); return 2
        data["handoff_budget"] = {"remaining": int(rest[0]), "tasks": rest[1:], "approved": datetime.date.today().isoformat()}
        save(path, data); print("handoff budget: %s left for %s" % (rest[0], " ".join(rest[1:]))); return 0
    if not e or e["remaining"] <= 0:
        print("handoff budget: none left, propose only (do not start a session)"); return 1
    e["remaining"] -= 1; save(path, data)
    print("handoff budget: authorized, %d left after this start (put the count into the brief)" % e["remaining"]); return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
