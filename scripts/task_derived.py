#!/usr/bin/env python3
"""TASK-514/518: post-acceptance record of ONE Done task, derived from git (nothing is typed by the agent). Shared by retro-task-metrics.py and metrics-explorer.py.
rework  = commits after the task's Done commit whose subject starts with this task ID (count; minutes from the Done commit to the last one)
defects = commits after the Done commit whose subject names this task ID but starts with another task and says "fix"
Run from the repository root."""
import os, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
ST = stem_status.load()


def commit_list():
    """[(epoch, subject)], newest first."""
    log = subprocess.run(["git", "log", "--format=%ct%x09%s"], capture_output=True, text=True, errors="replace").stdout.splitlines()
    res = []
    for ln in log:
        t, _, subj = ln.partition("\t")
        if t.isdigit():
            res.append((int(t), subj))
    return res


def derive(path, tid, commits):
    """(rework_commits, rework_min, defects) for the task file `path`, or None without a numeric TASK-n ID or a Done commit in git history."""
    m = re.fullmatch(r"(?i)task-(\d+)", tid or "")
    if not m:
        return None
    n = m.group(1)
    named = re.compile(r"(?i)\btask-0*" + n + r"\b")
    g = subprocess.run(["git", "log", "-1", "--follow", "--format=%ct", "-G^status: [\"']?" + stem_status.ere(ST.done), "--", path],
                       capture_output=True, text=True, errors="replace").stdout.strip()
    if not g.isdigit():
        return None
    done_t = int(g)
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
