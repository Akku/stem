#!/usr/bin/env python3
"""TASK-481: batched done_since. One `git log -p` call answers "reached Done since SINCE" for all task files (the shell version cost several processes per task).
Usage: done_since.py SINCE_UTC [FILE ...]   SINCE_UTC 'YYYY-MM-DD HH:MM' (empty = every Done task); default files backlog/tasks/*.md.
Prints the files (one per line, as given) that reached Done in the window. Same rules as scripts/done-since.sh:
  - not 'status: Done' -> no; updated_date (else created_date) before SINCE -> no (a Done transition always bumps it)
  - a file with git history and no uncommitted change: the newest commit that adds or removes a 'status: Done' line decides (UTC commit time >= SINCE); none found -> yes
  - untracked, never committed or changed since HEAD -> yes
Commits older than the window are not read; a file passing the prefilter but without a Done commit in the window is re-checked with the per-file git call (rare)."""
import datetime, glob, os, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
ST = stem_status.load()   # TASK-484: status names

DONE = stem_status.line_re(ST.done)


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, errors="replace").stdout


def stamp(text):
    m = re.search(r"^updated_date: '([^']*)'", text, re.M) or re.search(r"^created_date: '([^']*)'", text, re.M)
    return m.group(1).replace("T", " ", 1)[:16] if m else ""   # both 'YYYY-MM-DD HH:MM' and 'YYYY-MM-DDTHH:MM:SSZ' (backlog.md >= 1.57)


def utc(ts):
    return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def newest_done_commit(path):
    """Per-file fallback: UTC time of the newest commit adding/removing a 'status: Done' line, or ''."""
    out = git("log", "-1", "--format=%ct", "-G^status: [\"']?" + stem_status.ere(ST.done), "--", path).strip()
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
    newest, cur, cur_path, hdr = {}, None, None, False
    for line in git("-c", "core.quotepath=off", "log", "-p", "-U0", "--no-renames", "--no-color", "--since=" + lo + " +0000", "--format=@@@%ct", "--", "backlog/tasks").splitlines():
        if line.startswith("@@@"):   # commit marker (hunk headers start with "@@ ")
            cur = int(line[3:]) if line[3:].isdigit() else None
            cur_path, hdr = None, False
        elif line.startswith("diff --git "):
            cur_path, hdr = None, True   # new file section: no path until its "+++ b/" line
        elif hdr and line.startswith("@@ "):
            hdr = False                  # headers end at the first hunk; later "--- "/"+++ " lines are content
        elif hdr and line.startswith("+++ "):
            # "+++ /dev/null" (deleted file) leaves no path, so its removed lines are ignored
            cur_path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None   # git appends a TAB after paths with spaces
        elif not hdr and cur is not None and cur_path is not None and line[:1] in "+-" and line[1:].replace("'", "").replace('"', "").startswith("status: " + ST.done.replace("'", "").replace('"', "")):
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
