#!/usr/bin/env python3
"""Acceptance criteria waiting for the user (R-LIFECYCLE 1.5: marker `[user]` in the AC text), with their age (TASK-594).
Usage: scripts/user-waits.py [--stale DAYS]
Scans backlog/tasks for unchecked ACs that contain `[user]` in tasks that are not Done. Age: days since the oldest commit
that added that AC text (git log -S over backlog/); an AC not committed yet is 0 days old.
Default: one line 'waiting on user (ACs marked [user], R-LIFECYCLE 1.5): n ACs, oldest x days (TASK-a #k)' (for retro-metrics.sh).
--stale DAYS: that line only when an AC is older than DAYS days, otherwise nothing (for session-start.sh).
Reads files and git history only; nothing from task text is executed."""
import datetime, glob, os, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
ST = stem_status.load()

AC = re.compile(r"^- \[ \] #(\d+) (.*\[user\].*?)\s*$", re.M)


def added_at(text):
    r = subprocess.run(["git", "log", "--reverse", "--format=%ct", "-S", text, "--", "backlog"], capture_output=True, text=True)
    out = r.stdout.split()
    return int(out[0]) if r.returncode == 0 and out else None


def waits():
    now, res = datetime.datetime.now().timestamp(), []
    for f in sorted(glob.glob("backlog/tasks/*.md")):
        t = open(f, encoding="utf-8", errors="replace").read()
        if stem_status.line_re(ST.done).search(t): continue
        m = re.search(r"^id: (\S+)", t, re.M)
        tid = m.group(1).strip("'\"") if m else os.path.basename(f)
        for n, text in AC.findall(t):
            ts = added_at(text)
            res.append((int((now - ts) // 86400) if ts else 0, tid, n))
    return res


def main():
    args = sys.argv[1:]
    stale = int(args[args.index("--stale") + 1]) if "--stale" in args else None
    if not os.path.isdir("backlog/tasks"): return 0
    w = waits()
    if stale is not None:
        old = [x for x in w if x[0] > stale]
        if old:
            d, tid, n = max(old)
            print("USER WAITS: %d AC(s) marked [user] wait longer than %d days, oldest %d days (%s #%s); ask the user or record why it waits (R-LIFECYCLE 1.5)" % (len(old), stale, d, tid, n))
        return 0
    if not w:
        print("waiting on user (ACs marked [user], R-LIFECYCLE 1.5): 0 ACs"); return 0
    d, tid, n = max(w)
    print("waiting on user (ACs marked [user], R-LIFECYCLE 1.5): %d ACs, oldest %d days (%s #%s), %d older than 14 days" % (len(w), d, tid, n, sum(x[0] > 14 for x in w)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
