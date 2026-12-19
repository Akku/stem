#!/usr/bin/env python3
"""Usage probes (docs/agent/PROBES.md): prove by a log line that a feature ran in a real session.
  probe.py fire <TASK-n#k> --at <location>   append a line to docs/agent/probes.jsonl; never fails the caller;
                                             writes nothing when STEM_TEST=1, CI or STEM_TRON=1 is set (test and Tron runs never confirm)
  probe.py report                            one line for session start: 'probes: N open, M fired (ids)'; silent without probes
  probe.py stray                             probe calls in tracked code whose AC is closed or has no marker (leftovers to remove; TASK-616)
  probe.py orphans [--sessions N]            open probes older than N sessions (default 10; session = distinct commit date after the marker was added)
Log line keys: id, ts, at (no content). Probes are unchecked ACs with '[probe: <task>#<ac>]' in the Acceptance Criteria section."""
import datetime, json, os, pathlib, re, subprocess, sys

LOG = "docs/agent/probes.jsonl"
ID = r"(TASK-\d+)#(\d+)"
AC_LINE = re.compile(rf"^- \[( |x)\] #(\d+) .*\[probe: {ID}\]\s*$")


def root():
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return pathlib.Path(r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else ".")


def valid_source(at):
    return isinstance(at, str) and bool(at.strip()) and at.isprintable()


def fire(args):
    try:
        if os.environ.get("STEM_TEST") == "1" or os.environ.get("CI") or os.environ.get("STEM_TRON") == "1": return 0  # TASK-430: only user-triggered use counts
        if not args or not re.fullmatch(ID, args[0]) or "--at" not in args or args.index("--at") + 1 >= len(args): return 0
        at = args[args.index("--at") + 1][:200]
        if not valid_source(at): return 0
        line = json.dumps({"id": args[0], "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "at": at},
                          separators=(",", ":"))
        p = root() / LOG
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f: f.write(line + "\n")
    except Exception:
        pass
    return 0


def fired_ids(base):
    ids = set()
    try:
        with (base / LOG).open("rb") as log:
            for line in log:
                try:
                    record = json.loads(line)
                    if not isinstance(record, dict) or record.keys() != {"id", "ts", "at"}:
                        continue
                    pid, ts, at = record["id"], record["ts"], record["at"]
                    if not isinstance(pid, str) or not re.fullmatch(ID, pid) or not valid_source(at):
                        continue
                    if not isinstance(ts, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", ts):
                        continue
                    datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")
                except ValueError:
                    continue
                ids.add(pid)
    except OSError:
        pass
    return ids


def open_probes(base):
    """[(probe id, task file)] for unchecked ACs with a valid marker (id names its own task and AC number)."""
    out = []
    for f in sorted((base / "backlog/tasks").glob("*.md")):
        text = f.read_text(errors="replace")
        m = re.search(r"<!-- AC:BEGIN -->(.*?)<!-- AC:END -->", text, re.S)
        tid = re.search(r"^id: *(\S+)", text, re.M)
        if not m or not tid: continue
        for ln in m.group(1).splitlines():
            a = AC_LINE.match(ln)
            if a and a.group(1) == " " and a.group(4) == a.group(2) and a.group(3).upper() == tid.group(1).upper():
                out.append((f"{a.group(3)}#{a.group(4)}", f))
    return out


def stray(base):
    """[(probe id, file)] for 'probe.py fire <id>' calls in tracked code (backlog, docs and .github excluded) whose id has no unchecked AC with a marker."""
    r = subprocess.run(["git", "grep", "-n", "-E", "probe[.]py fire TASK-[0-9]+#[0-9]+", "--", ".", ":!backlog", ":!docs", ":!.github"], capture_output=True, text=True, cwd=base)
    live = {i for i, _ in open_probes(base)}
    out = []
    for ln in r.stdout.splitlines():
        m = re.match(rf"([^:]+):\d+:.*?probe\.py fire ({ID})", ln)
        if m and m.group(2) not in live and m.group(1) != "scripts/probe.py": out.append((m.group(2), m.group(1)))
    return out


def report(base):
    probes = open_probes(base)
    if not probes: return 0
    done = fired_ids(base)
    fired = [i for i, _ in probes if i in done]
    msg = f"probes: {len(probes) - len(fired)} open, {len(fired)} fired"
    msg += f" ({', '.join(fired)}): close now: check the log line, add the evidence line, close the AC, remove marker and probe call in the same commit (docs/agent/PROBES.md)" if fired else " (docs/agent/PROBES.md)"
    print(msg)
    return 0


def stray_report(base):
    left = stray(base)
    if left: print(f"probes: {len(left)} probe call(s) without an open probe AC ({', '.join(f'{i} in {f}' for i, f in left)}): the AC is closed or lost its marker: remove the call (docs/agent/PROBES.md)")
    return 0


def orphans(base, sessions):
    done = fired_ids(base)
    for pid, f in open_probes(base):
        if pid in done: continue
        r = subprocess.run(["git", "log", "--reverse", "--format=%H", "-S", f"[probe: {pid}]", "--", str(f)], capture_output=True, text=True, cwd=base)
        first = r.stdout.split()[:1]
        if not first: continue
        d = subprocess.run(["git", "log", "--format=%cs", f"{first[0]}..HEAD"], capture_output=True, text=True, cwd=base).stdout.split()
        n = len(set(d))
        if n >= sessions: print(f"{pid}: {n} sessions without firing ({f.name})")
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "fire": return fire(argv[2:])
    if cmd == "report": return report(root())
    if cmd == "stray": return stray_report(root())
    if cmd == "orphans":
        n = int(argv[argv.index("--sessions") + 1]) if "--sessions" in argv else 10
        return orphans(root(), n)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
