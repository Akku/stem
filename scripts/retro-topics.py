#!/usr/bin/env python3
"""Proposes extra retro topics (TASK-91 harness design). Called at the start of a retro (skill `retro`).
Usage: scripts/retro-topics.py [--retro LABEL] [--dry-run] [--fill N] [--max N] [--root DIR] [--now YYYY-MM-DD]
       scripts/retro-topics.py --set NAME=VALUE        store a project fact (names: FACTS in code_facts.py; empty VALUE deletes it)
       scripts/retro-topics.py --decline ID --reason TEXT   mute the signals of a `signal_only` topic that fire now, until the project has grown
Catalog: docs/agent/retro-topics.json (STEM-owned) + docs/agent/retro-topics.local.json (project-owned; same id replaces,
"disabled": true removes). State: docs/agent/retro-topics-state.json (commit it with the retro notes).
Selection, at most --max topics (default 2) in this rank order: (1) due triggers, (2) topics whose signal fired, both strongest
first; then fill up to --fill (default 2) with (3) never-given `once` topics and, only when no such topic is left, (4) `repeatable`
topics, longest ago first.
Kind `rotating` (open questions, TASK-439): never part of the ranking above; after it, exactly one rotating topic is added on top
(never counted against --fill or --max), the one given longest ago (never given first, then catalog order).
Optional `min_retro: N` on any topic: not offered before the N-th retro (retro number = recorded retros + 1).
Topics cut by the cap are named and noted as `held` in the state; the next retro ranks them first, longest held first, so no strong
signal can push another topic out for good.
Topics with `signal_only: true` come only through their signal, never through rotation. A declined one stays muted until the own code files
reach max(DECLINE_GROWTH times, DECLINE_FILES more than) the count at the refusal.
A topic given in the previous retro is skipped for signals (`cooldown_retros`, default 3: a persistent signal returns at most every 4th retro). Re-running with the same --retro label repeats
the earlier answer (resumable). --dry-run records nothing. Exit 2: unusable catalog or state."""
import argparse, datetime as dt, json, os, pathlib, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try: import run_stats
except ImportError: run_stats = None  # partial update: only the two run-time signals are missing
try: import code_facts
except ImportError: code_facts = None  # partial update: the code and documentation signals stay silent
ST = stem_status.load()   # TASK-484: status names (To Do / In Progress / Done by default)

CATALOG, LOCAL, STATE = "docs/agent/retro-topics.json", "docs/agent/retro-topics.local.json", "docs/agent/retro-topics-state.json"
KINDS = {"once", "repeatable", "rotating"}
DECLINE_GROWTH, DECLINE_FILES = 1.5, 25


def die(msg):
    print(f"retro-topics: {msg}", file=sys.stderr)
    sys.exit(2)


def load_json(path, what, default=None):
    if not path.exists():
        if default is not None:
            return default
        die(f"{what} missing: {path}")
    try:
        return json.loads(path.read_text())
    except ValueError as e:
        die(f"{what} is not valid JSON ({path}): {e}")


def load_catalog(root):
    topics = {}
    for rel, required in ((CATALOG, True), (LOCAL, False)):
        p = root / rel
        if not p.exists() and not required:
            continue
        data = load_json(p, "catalog")
        for t in data.get("topics", []) if isinstance(data, dict) else []:
            if not isinstance(t, dict) or not t.get("id"):
                die(f"{rel}: every topic needs an id")
            if t.get("disabled"):
                topics.pop(t["id"], None)
                continue
            if t.get("kind") not in KINDS:
                die(f"{rel}: topic {t['id']}: kind must be one of {sorted(KINDS)}")
            if t.get("min_retro") is not None and not isinstance(t["min_retro"], int):
                die(f"{rel}: topic {t['id']}: min_retro must be an integer")
            if not t.get("title") or not t.get("ask"):
                die(f"{rel}: topic {t['id']}: title and ask are required")
            topics[t["id"]] = t
    if not topics:
        die("catalog has no topics")
    return list(topics.values())


def front(path):
    m = re.match(r"---\n(.*?)\n---", path.read_text(), re.S)
    out = {}
    for line in (m.group(1) if m else "").splitlines():
        k, _, v = line.partition(":")
        if v.strip() and not line.startswith(" "):
            out[k.strip()] = v.strip().strip("'\"")
        elif v.strip() == "" and k.strip() == "labels":
            out["_labels"] = []
        elif line.startswith("  - ") and "_labels" in out:
            out["_labels"].append(line[4:].strip().strip("'\""))
    return out


def tasks(root):
    return [dict(front(p), _path=p) for p in sorted((root / "backlog/tasks").glob("task-*.md"))]


def sh(root, *cmd):
    try:
        r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def day(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


class Ctx:
    def __init__(self, root, state, now):
        self.root, self.state, self.now = root, state, now
        self.tasks = tasks(root)
        self._code = None

    @property
    def code(self):
        """Own code, linters, module map and README age; None without code_facts.py."""
        if self._code is None and code_facts:
            self._code = code_facts.Facts(self.root, self.state["facts"])
        return self._code

    def held_streak(self, tid):
        """How many retros in a row the cap has held the topic back."""
        n = 0
        for run in reversed(self.state["runs"]):
            if tid not in run.get("held", []):
                break
            n += 1
        return n

    def muted(self, tid):
        """{declined signal type: own code files at which it returns}, without those that have returned."""
        if not self.state["declined"].get(tid) or not self.code:
            return {}
        back = {k: max(round(d["code_files"] * DECLINE_GROWTH), d["code_files"] + DECLINE_FILES) for k, d in self.state["declined"][tid].items()}
        return {k: n for k, n in back.items() if len(self.code.code) < n}

    def last_run(self, tid):
        for run in reversed(self.state["runs"]):
            if tid in run["topics"]:
                return day(run["date"])
        return None

    def done_since(self, since):
        return sum(1 for t in self.tasks if t.get("status") == ST.done and (since is None or (day(t.get("updated_date") or t.get("created_date")) or dt.date.min) > since))

    def count(self, status):
        return sum(1 for t in self.tasks if t.get("status") == status and "waiting" not in t.get("_labels", []))  # label `waiting`: parked on an outside event or the next retro


def sig_done_since_topic(c, t, p):
    n = c.done_since(c.last_run(t["id"]))
    return n, p["min"], f"{n} Done tasks since this topic last ran (threshold {p['min']})"


def runs_since(c, t, days):
    """run.sh runs and notices of the last `days` days, at most back to the day the topic last ran."""
    start = max(filter(None, [c.last_run(t["id"]), c.now - dt.timedelta(days=days)]))
    epoch = dt.datetime.combine(start, dt.time()).timestamp()
    if run_stats is None: return [], []
    runs, notices = run_stats.load(pathlib.Path(os.environ.get("AGENT_LOG_DIR") or c.root / ".agent-logs") / "runs.tsv")
    return [r for r in runs if r.start >= epoch], [n for n in notices if n.start >= epoch]


def sig_run_minutes(c, t, p):
    """Measured time of all scripts/run.sh runs; no record means no signal."""
    runs, _ = runs_since(c, t, p.get("days", 14))
    n = round(sum(r.wall for r in runs) / 60)
    return n, p["min"], f"scripts/run.sh ran {n} minutes in the last {p.get('days', 14)} days or since this topic last ran (threshold {p['min']})"


def sig_run_notices(c, t, p):
    """RUN TIME notices: a run far slower than usual or a label that grew."""
    _, notices = runs_since(c, t, p.get("days", 14))
    return len(notices), p["min"], f"{len(notices)} RUN TIME notices ({', '.join(sorted({n.label for n in notices})) or 'none'}; threshold {p['min']})"


def sig_days_since_topic(c, t, p):
    last = c.last_run(t["id"])
    n = 0 if last is None else (c.now - last).days  # a topic never given has no clock yet: it comes through rotation, not as a signal
    return n, p["min"], ("never discussed, clock starts at its first run" if last is None else f"{n} days since this topic last ran") + f" (threshold {p['min']})"


def sig_status_count(c, t, p):
    name = {"To Do": ST.todo, "In Progress": ST.active, "Done": ST.done}.get(p["status"], p["status"])   # the JSON names the default statuses; a project maps them
    n = c.count(name)
    return n, p["min"], f"{n} tasks '{name}' without label waiting (threshold more than {p['min']})", n > p["min"]


def sig_file_pct(c, t, p):
    f = c.root / p["path"]
    n = round(100 * f.stat().st_size / p["limit_bytes"]) if f.exists() else 0
    return n, p["min_pct"], f"{p['path']} is {n} % of its {p['limit_bytes']} byte limit (threshold {p['min_pct']} %)"


def sig_file_over(c, t, p):
    f = c.root / p["path"]
    n = f.stat().st_size if f.exists() else 0
    return n, p["bytes"], f"{p['path']} is {n} bytes (threshold more than {p['bytes']})", n > p["bytes"]


def sig_files_growth(c, t, p):
    """Growth against the sizes recorded when the topic last ran; no earlier record means no signal."""
    base = c.state["sizes"].get(t["id"], {})
    worst, why = 0, "no earlier size recorded"
    for rel in p["paths"]:
        f = c.root / rel
        if f.exists() and base.get(rel):
            g = round(100 * (f.stat().st_size - base[rel]) / base[rel])
            if g >= worst:
                worst, why = g, f"{rel} grew {g} % since this topic last ran (threshold {p['min_pct']} %)"
    return worst, p["min_pct"], why


def sig_git_state(c, t, p):
    changes = sh(c.root, "git", "status", "--porcelain")
    unpushed = sh(c.root, "git", "rev-list", "--count", "@{u}..HEAD")
    nc = len(changes.splitlines()) if changes else 0
    nu = int(unpushed) if unpushed and unpushed.isdigit() else 0
    n = nc + nu
    return n, p["min"], f"{nc} uncommitted file(s) + {nu} unpushed commit(s) (threshold more than {p['min']})", n > p["min"]


def sig_vision(c, t, p):
    docs = [d for d in (c.root / "backlog/docs").glob("*") if "vision" in d.name.lower()] if (c.root / "backlog/docs").is_dir() else []
    if not docs:
        return 1, 1, "no vision document in backlog/docs"
    ts = sh(c.root, "git", "log", "-1", "--format=%cs", "--", str(docs[0].relative_to(c.root)))
    age = (c.now - (day(ts) or c.now)).days
    if age > p["max_age_days"]:
        return age, p["max_age_days"], f"vision {docs[0].name} unchanged for {age} days (threshold {p['max_age_days']})", True
    todo = {t.get("milestone") for t in c.tasks if t.get("status") == ST.todo}
    ms = [m for m in sorted((c.root / "backlog/milestones").glob("*.md"))] if (c.root / "backlog/milestones").is_dir() else []
    open_ms = {t.get("milestone") for t in c.tasks if t.get("status") != ST.done}  # a milestone with only Done tasks is finished, not starved
    empty = [front(m).get("id") for m in ms if front(m).get("id") in open_ms and front(m).get("id") not in todo]
    if empty:
        return len(empty), 1, f"milestone(s) without {ST.todo} tasks: {', '.join(empty)}", True
    return 0, 1, f"vision recent, every milestone has {ST.todo} tasks", False


def sig_cmd_version(c, t, p):
    """New version of an installed CLI since the topic last ran. A missing command or no earlier record means no signal."""
    base = c.state["sizes"].get(t["id"], {})
    changed = []
    for cmd in p["cmds"]:
        v = sh(c.root, cmd, "--version")
        if v and base.get(cmd) and base[cmd] != v:
            changed.append(f"{cmd} {base[cmd]} -> {v}")
    return len(changed), 1, "; ".join(changed) or "no CLI version change recorded", bool(changed)


def sig_learning_words(c, t, p):
    since, n = c.last_run(t["id"]), 0
    for tk in c.tasks:
        if since and (day(tk.get("updated_date") or tk.get("created_date")) or dt.date.min) <= since:
            continue
        for line in tk["_path"].read_text().splitlines():
            if "Learning:" in line and re.search(p["words"], line, re.I):
                n += 1
    return n, p["min"], f"{n} Learning notes mention a skipped or ignored rule (threshold {p['min']})"


def sig_done_total(c, t, p):
    n = c.done_since(None)
    return n, p["min"], f"{n} Done tasks in total (fixed trigger at {p['min']})"


def sig_done_since_commit(c, t, p):
    ts = sh(c.root, "git", "log", "-1", "--format=%cs", p["commit"])
    n = c.done_since(day(ts)) if ts else 0
    return n, p["min"], f"{n} Done tasks since commit {p['commit']} (fixed trigger at {p['min']})"


def sig_unlinted_code(c, t, p):
    """Own code files in languages without a linter."""
    n = c.code.unlinted() if c.code else {}
    langs = ", ".join(f"{k} {v}" for k, v in sorted(n.items(), key=lambda x: -x[1]))
    return sum(n.values()), p["min"], f"{sum(n.values())} own code files without a linter ({langs or 'none'}; threshold {p['min']})"


def sig_no_module_map(c, t, p):
    n = len(c.code.code) if c.code and not c.code.map else 0
    return n, p["min_files"], f"{n} own code files and no module map found (threshold {p['min_files']})"


def sig_map_drift(c, t, p):
    n = c.code.map_drift() if c.code else 0
    return n, p["min"], f"{n} own code files added, removed or renamed since {c.code.map if c.code else 'the module map'} last changed (threshold {p['min']})"


def sig_readme_age(c, t, p):
    """Only for projects whose stored fact says that they have external readers."""
    if not c.code or c.state["facts"].get("external_readers") != "yes":
        return 0, 1, "no external readers recorded"
    age = c.code.readme_age(c.now)
    if age is None:
        return 1, 1, "the project has external readers but no committed README"
    ratio = min(age[0] / p["min_days"], age[1] / p["min_commits"])
    return ratio, 1, f"external readers, README unchanged for {age[0]} days and {age[1]} content commits (threshold {p['min_days']} days and {p['min_commits']} commits)"


SIGNALS = {k[4:]: v for k, v in globals().items() if k.startswith("sig_")}


def evaluate(c, t, fired_types=None):
    """Returns (kind, fired, ratio, reason) for the trigger or signal of topic t, or None when it has neither (or all are declined).
    A list of signals fires when any one does (strongest wins). fired_types: a list that collects the types that fire."""
    muted = c.muted(t["id"])
    for key in ("trigger", "signal"):
        specs = t.get(key)
        if specs is None:
            continue
        results = []
        for spec in specs if isinstance(specs, list) else [specs]:
            if spec.get("type") in muted:
                continue
            fn = SIGNALS.get(spec.get("type"))
            if fn is None:
                die(f"topic {t['id']}: unknown {key} type {spec.get('type')!r}")
            try:
                res = fn(c, t, spec)
            except KeyError as e:
                die(f"topic {t['id']}: {key} misses parameter {e}")
            value, limit, reason = res[:3]
            results.append((res[3] if len(res) > 3 else value >= limit, value / limit if limit else 1.0, reason))
            if results[-1][0] and fired_types is not None:
                fired_types.append(spec["type"])
        if not results:
            continue
        fired, ratio, reason = max(results, key=lambda r: (r[0], r[1]))
        if fired and t.get("signal_only"):  # --decline mutes every firing signal, so the user must see all of them
            reason = "; ".join(r[2] for r in sorted(results, key=lambda r: -r[1]) if r[0])
        return key, fired, ratio, reason
    return None


def select(c, topics, fill, cap):
    cooldown_hit = lambda t: any(t["id"] in r["topics"] for r in c.state["runs"][-t.get("cooldown_retros", 3):])
    due, signal, once, rep, rotating = [], [], [], [], []
    retro_no = len(c.state["runs"]) + 1
    for t in topics:
        if t.get("min_retro") and retro_no < t["min_retro"]:
            continue
        if t["kind"] == "rotating":
            rotating.append((c.last_run(t["id"]) or dt.date.min, len(rotating), t))
            continue
        ev = evaluate(c, t)
        last = c.last_run(t["id"])
        if ev and ev[1] and ev[0] == "trigger" and (last is None or t["kind"] == "repeatable") and not cooldown_hit(t):
            due.append((ev[2], t, "due", ev[3]))
        elif ev and ev[1] and ev[0] == "signal" and not cooldown_hit(t) and (t["kind"] == "repeatable" or last is None):
            signal.append((ev[2], t, "signal", ev[3]))
        elif t.get("signal_only"):
            continue
        elif t["kind"] == "once" and last is None and not (ev and ev[0] == "trigger"):
            once.append((0, t, "once", "not given yet" + (f"; {ev[3]}" if ev else "")))
        elif t["kind"] == "repeatable" and not cooldown_hit(t) and not (ev and ev[0] == "trigger"):
            rep.append((last or dt.date.min, t, "rotation", "rotation: " + ("never given" if last is None else f"last given {last}")))
    ranked = sorted(due, key=lambda x: -x[0]) + sorted(signal, key=lambda x: -x[0])
    ranked.sort(key=lambda x: -c.held_streak(x[1]["id"]))  # stable: due before signal, strongest first, among topics held equally long
    picked, held = ranked[:cap], [t["id"] for _, t, _, _ in ranked[cap:]]
    for pool in (once, [] if once else sorted(rep, key=lambda x: x[0])):  # repeatable topics return only after every once topic was given
        picked += pool[:max(min(fill, cap) - len(picked), 0)]
    out = [(t, why, reason) for _, t, why, reason in picked]
    if rotating:
        last, _, t = min(rotating, key=lambda x: x[:2])
        out.append((t, "open-question", "open question, extra slot: " + ("never given" if last == dt.date.min else f"last given {last}")))
    return out, held


def sizes_for(c, topics):
    out = {}
    for t in topics:
        s = t.get("signal") or []
        for spec in s if isinstance(s, list) else [s]:
            if spec.get("type") == "files_growth":
                out.setdefault(t["id"], {}).update({r: (c.root / r).stat().st_size for r in spec["paths"] if (c.root / r).exists()})
            if spec.get("type") == "cmd_version":
                out.setdefault(t["id"], {}).update({cmd: v for cmd in spec["cmds"] if (v := sh(c.root, cmd, "--version"))})
    return out


def save(path, state):
    path.write_text(json.dumps(state, indent=1, ensure_ascii=False) + "\n")


def set_fact(root, state, arg):
    """--set NAME=VALUE; returns the message."""
    name, eq, value = arg.partition("=")
    value = value.strip()
    if not code_facts or not eq or name not in code_facts.FACTS:
        die("--set needs NAME=VALUE with NAME one of: " + ", ".join(code_facts.FACTS if code_facts else ["(scripts/code_facts.py is missing)"]))
    if value and name == "external_readers" and value not in ("yes", "no"):
        die("external_readers must be yes or no")
    if value and name == "module_map" and not (root / value).is_file():
        die(f"module_map: no such file: {value}")
    known = set(code_facts.LANG.values()) | {"all"}
    if name == "linter" and set(code_facts.words(value)) - known:
        die(f"linter: unknown language, use: {', '.join(sorted(known))}")
    if not value:
        state["facts"].pop(name, None)
        return f"fact {name} deleted"
    state["facts"][name] = value
    return f"fact stored: {name}={value}"


def decline(c, topics, tid, reason):
    """--decline ID --reason TEXT; returns the message."""
    t = next((t for t in topics if t["id"] == tid), None)
    if not t or not t.get("signal_only"):
        die("--decline needs one of: " + ", ".join(x["id"] for x in topics if x.get("signal_only")))
    if not (reason or "").strip():
        die("--decline needs --reason TEXT")
    if not c.code:
        die("--decline needs scripts/code_facts.py")
    types = []
    evaluate(c, t, types)
    if not types:
        die(f"{tid}: no signal fires now, nothing to decline")
    entry = {"date": c.now.isoformat(), "reason": reason.strip(), "code_files": len(c.code.code)}
    c.state["declined"].setdefault(tid, {}).update({k: dict(entry) for k in types})
    return f"declined: {tid} ({', '.join(types)}) until the project has {c.muted(tid)[types[0]]} own code files (now {len(c.code.code)})"


def open_facts(c, topics):
    """The one question asked until its answer is stored."""
    specs = [s for t in topics for s in (t["signal"] if isinstance(t.get("signal"), list) else [t.get("signal") or {}])]
    return ["external_readers"] if code_facts and "external_readers" not in c.state["facts"] and any(s.get("type") == "readme_age" for s in specs) else []


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--retro"), ap.add_argument("--dry-run", action="store_true"), ap.add_argument("--fill", type=int, default=2), ap.add_argument("--max", type=int, default=2)
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent)), ap.add_argument("--now")
    ap.add_argument("--set", metavar="NAME=VALUE"), ap.add_argument("--decline", metavar="ID"), ap.add_argument("--reason")
    a = ap.parse_args()
    root = pathlib.Path(a.root)
    now = day(a.now) if a.now else dt.date.today()
    if now is None:
        die("--now must be YYYY-MM-DD")
    label = a.retro or now.isoformat()
    state_path = root / STATE
    state = load_json(state_path, "state", {"runs": [], "sizes": {}})
    if not isinstance(state.get("runs"), list) or not isinstance(state.get("sizes", {}), dict):
        die(f"state has an unexpected shape: {state_path}")
    for key in ("sizes", "facts", "declined"):
        if not isinstance(state.setdefault(key, {}), dict):
            die(f"state has an unexpected shape: {state_path}")
    topics = load_catalog(root)
    by_id = {t["id"]: t for t in topics}
    c = Ctx(root, state, now)
    if a.set or a.decline:
        for msg in ([set_fact(root, state, a.set)] if a.set else []) + ([decline(c, topics, a.decline, a.reason)] if a.decline else []):
            print(msg)
        return None if a.dry_run else save(state_path, state)
    earlier, held = next((r for r in state["runs"] if r["retro"] == label), None), []
    if earlier:
        chosen = [(by_id[i], "given-before", earlier["reasons"].get(i, "")) for i in earlier["topics"] if i in by_id]
        note = f"retro {label}: topics were already given, repeated unchanged"
    else:
        chosen, held = select(c, topics, a.fill, max(a.max, 0))
        note = f"retro {label}: {len(chosen)} topic(s)" + (" (dry run, nothing recorded)" if a.dry_run else "")
        if not a.dry_run:
            state["runs"].append({"retro": label, "date": now.isoformat(), "topics": [t["id"] for t, _, _ in chosen], "reasons": {t["id"]: r for t, _, r in chosen}, **({"held": held} if held else {})})
            state["sizes"].update(sizes_for(c, [t for t, _, _ in chosen]))
            save(state_path, state)
    print(f"## retro topics\n{note}")
    for t, why, reason in chosen:
        print(f"\nTOPIC {t['id']} [{why}] {t['title']}\n  reason: {reason}\n  ask: {t['ask']}")
    if held:
        print(f"\nheld back by the cap of {a.max} (ranked first next retro): {', '.join(held)}")
    if not chosen:
        print("no topic is due or has a signal; nothing to add")
    for name in open_facts(c, topics):
        print(f"\nASK ONCE {name}: {code_facts.FACTS[name]}\n  store the user's answer: python3 scripts/retro-topics.py --set {name}=yes|no")
    for tid in state["declined"]:
        for kind, back in c.muted(tid).items() if tid in by_id else ():
            d = state["declined"][tid][kind]
            print(f"\ndeclined on {d['date']}, returns at {back} own code files (now {len(c.code.code)}): {tid}/{kind} ({d['reason']})")


if __name__ == "__main__":
    main()
