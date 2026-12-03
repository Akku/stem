#!/usr/bin/env python3
"""TASK-514/518: post-acceptance record of ONE Done task, derived from git (nothing is typed by the agent). Shared by retro-task-metrics.py and metrics-explorer.py.
rework  = commits after the task's Done commit whose subject starts with this task ID (count; minutes from the Done commit to the last one)
defects = commits after the Done commit whose subject names this task ID but starts with another task and says "fix"
corrections (TASK-517) = user messages in transcripts after the Done commit and before the next commit whose first task ID differs, counted only in
  sessions linked to the task: a session is linked when a commit naming the task ID falls inside its window (first to last record) + 10 min.
  None without any linked session (unknown, never 0). The link rule is documented once, in R-LIFECYCLE 1.6.
Run from the repository root."""
import functools, glob, json, datetime, os, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
ST = stem_status.load()
UNREADABLE = 0   # transcripts scan() could not open (TASK-538)


def commit_list():
    """[(epoch, subject)], newest first."""
    log = subprocess.run(["git", "log", "--format=%ct%x09%s"], capture_output=True, text=True, errors="replace").stdout.splitlines()
    res = []
    for ln in log:
        t, _, subj = ln.partition("\t")
        if t.isdigit():
            res.append((int(t), subj))
    return res


_PREFIX = re.compile(r"([^/]+?-\d+(?:\.\d+)*) - [^/]*\.md$")


@functools.lru_cache(maxsize=None)
def _done_index(root):
    """{task file prefix ('task-12'): epoch of its Done commit} for every task under the backlog root, from ONE git log pass (TASK-538).
    Renames are off, so a move shows as a deleted plus an added file: a commit counts for a task only when it adds a Done status line
    to one of its files and removes none, so a pure move or rename of a Done file never counts. Newest qualifying commit wins."""
    status = "^status: [\"']?" + stem_status.ere(ST.done)
    log = subprocess.run(["git", "-c", "core.quotePath=false", "log", "--no-renames", "--format=%x01%ct", "-p", "-U0", "-G" + status,
                          "--", root or "."], capture_output=True, text=True, errors="replace").stdout
    line = re.compile(r"^([+-])status: [\"']?" + re.escape(ST.done) + r"[\"']?\s*$")
    index = {}
    for block in log.split("\x01")[1:]:   # newest first
        head, _, diff = block.partition("\n")
        if not head.strip().isdigit():
            continue
        signs, key = {}, None
        for ln in diff.splitlines():
            if ln.startswith("diff --git "):
                m = _PREFIX.search(ln.rpartition(" b/")[2])
                key = m.group(1) if m else None
            elif key and (mm := line.match(ln)):
                signs.setdefault(key, set()).add(mm.group(1))
        for key, sg in signs.items():
            if key not in index and sg == {"+"}:
                index[key] = int(head.strip())
    return index


@functools.lru_cache(maxsize=None)
def done_time(path):
    """Epoch of the commit that set the task's status to Done, or None (cached per path; TASK-538).
    No `git log --follow`: task files look alike, so rename detection jumped to another task's file (13 % wrong in a field project).
    The task is found by its file name prefix (`task-12 - `) in every backlog folder (tasks, completed, archive) and under every title."""
    parts = path.replace(os.sep, "/").split("/")
    m = _PREFIX.search(parts[-1])
    cut = len(parts) - 1   # a file outside the known folders: search its own folder
    if len(parts) >= 2 and parts[-2] in ("tasks", "completed"):
        cut = len(parts) - (3 if len(parts) >= 3 and parts[-3] == "archive" else 2)
    if not m:
        return None
    return _done_index("/".join(parts[:cut])).get(m.group(1))


def is_user_message(r):
    """One transcript record that is a message the user typed (not meta, not a tool result). One predicate for parse_session and corrections."""
    m = r.get("message") if isinstance(r.get("message"), dict) else {}
    c = m.get("content")
    return r.get("type") == "user" and not r.get("isMeta") and (isinstance(c, str) or any(isinstance(b, dict) and b.get("type") == "text" for b in c or []))


def _epoch(s):
    try:
        return int(datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def scan(path):
    """(start, end, [user message epochs]) of one transcript's main thread, or None without timestamps or when unreadable."""
    times, users = [], []
    global UNREADABLE
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = list(fh)
    except OSError:
        UNREADABLE += 1
        return None
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("isSidechain"):
            continue
        t = _epoch(r.get("timestamp"))
        if t is None:
            continue
        times.append(t)
        if is_user_message(r):
            users.append(t)
    return (min(times), max(times), users) if times else None


def scan_dirs(dirs):
    """scan() of every transcript in the given folders; unreadable files are skipped and counted on stderr (TASK-538)."""
    before = UNREADABLE
    res = [x for d in dirs for f in sorted(glob.glob(glob.escape(d) + "/*.jsonl")) if (x := scan(f))]
    if (bad := UNREADABLE - before):
        print(f"note: {bad} unreadable transcript file(s) skipped", file=sys.stderr)
    return res


def corrections(path, tid, commits, sessions):
    """User messages after the task's Done commit, in sessions linked to the task, before the next commit of another task; None when unknown
    (no numeric ID, no Done commit, no linked session)."""
    m = re.fullmatch(r"(?i)task-(\d+)", tid or "")
    done_t = done_time(path) if m else None
    if done_t is None:
        return None
    n = m.group(1)
    named = re.compile(r"(?i)\btask-0*" + n + r"\b")
    own = [t for t, subj in commits if named.search(subj)]
    linked = [s for s in sessions if any(s[0] <= t <= s[1] + 600 for t in own)]
    if not linked:
        return None
    nxt = min((t for t, subj in commits if t > done_t and (ids := re.findall(r"(?i)\btask-0*(\d+)\b", subj)) and ids[0] != n), default=None)
    return sum(1 for s in linked for u in s[2] if u > done_t and (nxt is None or u < nxt))


def derive(path, tid, commits):
    """(rework_commits, rework_min, defects) for the task file `path`, or None without a numeric TASK-n ID or a Done commit in git history."""
    m = re.fullmatch(r"(?i)task-(\d+)", tid or "")
    if not m:
        return None
    n = m.group(1)
    named = re.compile(r"(?i)\btask-0*" + n + r"\b")
    done_t = done_time(path)
    if done_t is None:
        return None
    last = c_rw = dfx = 0
    for t, subj in commits:
        if t <= done_t or not named.search(subj):
            continue
        ids = re.findall(r"(?i)\btask-0*(\d+)\b", subj)
        if ids and ids[0] == n:
            c_rw += 1; last = max(last, t)
        elif re.search(r"(?i)fix", subj):
            dfx += 1
    return c_rw, ((last - done_t) // 60 if c_rw else 0), dfx
