#!/usr/bin/env python3
"""TASK-481: batched done_since. One `git log -p` call answers "reached Done since SINCE" for all task files (the shell version cost several processes per task).
Usage: done_since.py SINCE_UTC [FILE ...]   SINCE_UTC 'YYYY-MM-DD HH:MM' (empty = every Done task); default files backlog/tasks/*.md.
Prints the files (one per line, as given) that reached Done in the window. Same rules as scripts/done-since.sh:
  - not 'status: Done' -> no; updated_date (else created_date) before SINCE -> no (a Done transition always bumps it)
  - a file with git history and no uncommitted change: the newest commit that adds or removes a 'status: Done' line decides (UTC commit time >= SINCE); none found -> yes
  - untracked, never committed or changed since HEAD -> yes
Commits older than the window are not read; a file passing the prefilter but without a Done commit in the window is re-checked with the per-file git call (rare)."""
import datetime, glob, re, subprocess, sys

DONE = re.compile(r"^status: Done", re.M)


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, errors="replace").stdout


def stamp(text):
    m = re.search(r"^updated_date: '([^']*)'", text, re.M) or re.search(r"^created_date: '([^']*)'", text, re.M)
    return m.group(1)[:16] if m else ""


def utc(ts):
    return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def newest_done_commit(path):
    """Per-file fallback: UTC time of the newest commit adding/removing a 'status: Done' line, or ''."""
    out = git("log", "-1", "--format=%ct", "-G^status: Done", "--", path).strip()
    return utc(out) if out else ""


def done_since(since, files):
    cand = []
    for f in files:
        try:
            text = open(f, errors="replace").read()
        except OSError:
            continue
        if not DONE.search(text):
            continue
        if since and stamp(text) < since:
            continue
        cand.append(f)
    if not since or not cand:
        return cand
    changed = set()
    for line in git("-c", "core.quotepath=off", "status", "--porcelain", "--no-renames", "-z", "--", "backlog/tasks").split("\0"):
        if len(line) > 3:
            changed.add(line[3:])
    # newest Done commit per file inside the window (one day of slack for timezone offsets)
    lo = (datetime.datetime.strptime(since, "%Y-%m-%d %H:%M") - datetime.timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    newest, cur = {}, None
    for line in git("-c", "core.quotepath=off", "log", "-p", "-U0", "--no-renames", "--no-color", "--since=" + lo + " +0000", "--format=@@@%ct", "--", "backlog/tasks").splitlines():
        if line.startswith("@@@"):   # commit marker (hunk headers start with "@@ ")
            cur = int(line[3:]) if line[3:].isdigit() else None
        elif line.startswith("+++ b/") or line.startswith("--- a/"):
            path = line[6:].rstrip("\t")   # git appends a TAB after paths with spaces
            if line.startswith("+++ b/"):
                cur_path = path
        elif cur is not None and line[:1] in "+-" and line[1:].startswith("status: Done"):
            newest.setdefault(cur_path, cur)   # log runs newest first
    res = []
    for f in cand:
        if f in changed:
            res.append(f)
        elif f in newest:
            if utc(newest[f]) >= since:
                res.append(f)
        else:
            c = newest_done_commit(f)   # no Done commit in the window: older, or no history at all
            if not c or c >= since:
                res.append(f)
    return res


if __name__ == "__main__":
    since = sys.argv[1] if len(sys.argv) > 1 else ""
    files = sys.argv[2:] or sorted(glob.glob("backlog/tasks/*.md"))
    for f in done_since(since, files):
        print(f)
