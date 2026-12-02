#!/usr/bin/env python3
"""TASK-481: all per-task numbers of scripts/retro-metrics.sh in ONE process (the shell loops spawned several processes per task).
Usage: retro-task-metrics.py SINCE_UTC   (run from the repository root; reads backlog/tasks/*.md and calls scripts/done_since.py once)
Prints 'key<TAB>value' lines; repeated keys are lines of one list (the shell prints them in its own wording, so the report text stays unchanged)."""
import datetime, glob, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from done_since import done_since
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
ST = stem_status.load()   # TASK-484: status names

since = sys.argv[1]
files = sorted(glob.glob("backlog/tasks/*.md"))
texts = {f: open(f, errors="replace").read() for f in files}
DONE = stem_status.line_re(ST.done)
is_done = {f: bool(DONE.search(t)) for f, t in texts.items()}


def first(text, key, sep=": "):   # awk -F': ' '/^key:/{print $2; exit}'
    m = re.search(r"^" + key + r":.*$", text, re.M)
    return m.group(0).split(sep)[1] if m and sep in m.group(0) else ""


def date_field(text, key, n):   # awk -F"'" '/^key:/{print substr($2,1,n); exit}'
    m = re.search(r"^" + key + r":.*$", text, re.M)
    parts = m.group(0).split("'") if m else []
    return parts[1].replace("T", " ", 1)[:n] if len(parts) > 1 else ""   # backlog.md >= 1.57 writes 'YYYY-MM-DDTHH:MM:SSZ'


def title(text):
    m = re.search(r"^title:.*$", text, re.M)
    if not m:
        return ""
    line = m.group(0)
    if line.endswith(">-"):
        rest = text[m.end():].split("\n")
        return rest[1].lstrip(" ") if len(rest) > 1 else ""
    return line[len("title: "):]


def out(k, v):
    print(f"{k}\t{v}")


out("done_n", sum(is_done.values()))
out("open_n", len(files) - sum(is_done.values()))
out("learn", sum(1 for t in texts.values() if "Learning" in t))
for f, t in texts.items():
    if not is_done[f] and re.search("retro", t, re.I):
        out("retro_created", f"{first(t, 'id')} {title(t)}")
dp = done_since(since, files)
out("done_p", len(dp))
out("created_p", sum(1 for t in texts.values() if (c := date_field(t, "created_date", 16)) and c >= since))
rec = unk = corr = dfx = 0
for f in dp:
    m = re.search(r"^Outcome:.*$", texts[f], re.M)
    if not m:
        continue
    rec += 1
    line = m.group(0)
    def num(key):   # sed 's/.*key=\([0-9]*\).*/\1/p': last occurrence, digits may be empty
        i = line.rfind(key + "=")
        return re.match(r"[0-9]*", line[i + len(key) + 1:]).group(0) if i >= 0 else ""
    c, d = num("corrections"), num("defects")
    if not c or not d:
        unk += 1
    corr += int(c or 0); dfx += int(d or 0)
out("outcome", f"{rec}\t{unk}\t{corr}\t{dfx}")   # legacy hand-written lines, still read

# TASK-514: derived post-acceptance record from git (nothing is typed by the agent).
# rework  = commits after the task's Done commit whose subject starts with this task ID (count, minutes from the Done commit to the last one)
# defects = commits after the Done commit whose subject names this task ID but starts with another task and says "fix"
def derived():
    log = subprocess.run(["git", "log", "--format=%ct%x09%s"], capture_output=True, text=True, errors="replace").stdout.splitlines()
    commits = []   # (epoch, subject), newest first
    for ln in log:
        t, _, subj = ln.partition("\t")
        if t.isdigit():
            commits.append((int(t), subj))
    tasks_rw = rw = mins = dfx = 0
    for f in dp:
        tid = first(texts[f], "id")
        m = re.fullmatch(r"(?i)task-(\d+)", tid or "")
        if not m:
            continue
        n = m.group(1)
        named = re.compile(r"(?i)\btask-0*" + n + r"\b")
        g = subprocess.run(["git", "log", "-1", "--format=%ct", "-G^status: [\"']?" + stem_status.ere(ST.done), "--", f],
                           capture_output=True, text=True, errors="replace").stdout.strip()
        if not g.isdigit():
            continue   # no git history: zero
        done_t = int(g)
        last = 0
        c_rw = 0
        for t, subj in commits:
            if t <= done_t or not named.search(subj):
                continue
            ids = re.findall(r"(?i)\btask-0*(\d+)\b", subj)
            if ids and ids[0] == n:
                c_rw += 1; last = max(last, t)
            elif re.search(r"(?i)fix", subj):
                dfx += 1
        if c_rw:
            tasks_rw += 1; rw += c_rw; mins += (last - done_t) // 60
    return tasks_rw, rw, mins, dfx

out("derived", "\t".join(str(v) for v in derived()))
noev = [first(texts[f], "id") for f in dp if not re.search(r"PASS|^[ \t]*user-accepted:", texts[f], re.M)]
out("noev", f"{len(noev)}\t" + "".join(" " + i for i in noev))
out("waiting", "".join(" " + first(t, "id") for f, t in texts.items() if stem_status.line_re(ST.active).search(t) and re.search(r"^- \[ \] #", t, re.M)))
old = sorted(f"{date_field(t, 'created_date', 10)} {first(t, 'id')}" for f, t in texts.items() if not is_done[f])
if old:
    d, i = old[0].split(" ", 1) if " " in old[0] else (old[0], "")
    try:
        age = (datetime.date.today() - datetime.date.fromisoformat(d)).days
    except ValueError:
        age = None
    out("oldest", f"{i}\t{d}\t{'' if age is None else age}")
