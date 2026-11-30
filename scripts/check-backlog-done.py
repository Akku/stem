#!/usr/bin/env python3
"""TASK-481: the per-task Done checks of scripts/check-backlog.sh in ONE process (the shell loop spawned ~15 processes per Done task).
Usage: check-backlog-done.py FILE...   (env STEM_CHECK_CUTOFF 'YYYY-MM-DD HH:MM' or empty, STEM_PLAN_CHECK_SINCE, run from the repository root)
Prints problem lines as the shell did; Done tasks of the recent window without an Outcome line as '@@noout <id>' (a notice, the shell collects them). Exit 1 when a problem was printed."""
import os, pathlib, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
ST = stem_status.load()   # TASK-484: status names

cutoff = os.environ.get("STEM_CHECK_CUTOFF", "")
since_pc = os.environ.get("STEM_PLAN_CHECK_SINCE", "2026-11-30")
OPEN = re.compile(r"^- \[ \] #", re.M)


def field(text, key):   # awk -F': ' '/^key:/{print $2; exit}'
    m = re.search(r"^" + key + r":.*$", text, re.M)
    return m.group(0).split(": ", 1)[1].strip("'\"\r") if m and ": " in m.group(0) else ""


def stamp(text, key, n):   # awk -F"'" '/^key:/{print substr($2,1,n); exit}'
    m = re.search(r"^" + key + r":.*$", text, re.M)
    parts = m.group(0).split("'") if m else []
    return parts[1].replace("T", " ", 1)[:n] if len(parts) > 1 else ""   # backlog.md >= 1.57 writes 'YYYY-MM-DDTHH:MM:SSZ'


def main(files):
    texts = {}
    for f in files:
        if os.path.isfile(f):
            texts[f] = open(f, errors="replace").read()
    # dependency lookup over every task file: (lowercase prefix, number without leading zeros) -> status
    status_by_key = {}
    for p in pathlib.Path("backlog/tasks").glob("*.md"):
        key = p.name.split(" - ")[0].lower() if " - " in p.name else None
        m = re.match(r"^(.*)-0*([^-]*)$", key) if key else None
        if m and (m.group(1), m.group(2)) not in status_by_key:
            t = texts.get(str(p)) or texts.get("./" + str(p))
            if t is None:
                t = p.read_text(errors="replace")
            status_by_key[(m.group(1), m.group(2))] = field(t, "status")
    bad = 0
    for f in files:
        text = texts.get(f)
        if text is None or field(text, "status") != ST.done:
            continue
        tid = field(text, "id")
        opn = len(OPEN.findall(text))
        ac = re.search(r"<!-- AC:BEGIN -->.*?<!-- AC:END -->", text, re.S)
        for ln in (ac.group(0).splitlines() if ac else []):
            if not ln.startswith("- [ ] #"):
                continue
            n = ln[len("- [ ] #"):].split(" ")[0]
            if not ln.endswith(f"[probe: {tid}#{n}]"):
                continue
            g = subprocess.run(["git", "grep", "--cached", "-h", "-F", f"probe.py fire {tid}#{n} ", "--", ".", ":!backlog", ":!docs", ":!.github"],
                               capture_output=True, text=True, errors="replace").stdout
            if len(g.splitlines()) == 1:
                opn -= 1
        if opn > 0:
            print(f"{tid}: Done with {opn} unchecked box(es) (an AC only later real use can prove: usage probe, docs/agent/PROBES.md)"); bad = 1
        if cutoff and not re.search(r"^Outcome:", text, re.M):
            upd = stamp(text, "updated_date", 16)
            if upd and not upd < cutoff:
                print(f"@@noout {tid}")
        upd_d = stamp(text, "updated_date", 10)
        if upd_d and not upd_d < since_pc:
            if re.search(r"^  - size-[ML]$", text, re.M) and not re.search(r"^Plan check:", text, re.M):
                print(f"{tid}: size-M/L task Done without a 'Plan check:' line (adjacent states, defect class, search for sibling copies; R-LIFECYCLE plan rules)"); bad = 1
            if any("defects=unknown" in l for l in re.findall(r"^Outcome:.*$", text, re.M)) and not re.search(r"^Wait:", text, re.M):
                print(f"{tid}: Done with defects=unknown in the Outcome line and no 'Wait:' line (attach a wait-check, e.g. 'Wait: retros-since <date> 1 -- check defects')"); bad = 1
        m = re.search(r"^dependencies:[ \t]*\n((?:  - .*\n?)*)", text, re.M)
        for dl in (m.group(1).splitlines() if m else []):
            dep = dl.split()[1] if len(dl.split()) > 1 else ""
            if not dep or "-" not in dep:
                continue
            pre, num = dep.lower().rsplit("-", 1)
            st = status_by_key.get((pre, num.lstrip("0") if num.lstrip("0") else ""))
            if st is not None and st != ST.done:
                print(f"{tid}: Done but depends on {dep} which is not Done"); bad = 1
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
