#!/usr/bin/env python3
"""Acceptance criteria waiting for the user (R-LIFECYCLE 1.5: marker `[user]` in the AC text), with their age (TASK-594).
Usage: scripts/user-waits.py [--stale DAYS]
Scans backlog/tasks for unchecked ACs marked `[user]` at the start or end of their text in tasks that are not Done. Age: days since the oldest commit
that added that AC text (git log -S over backlog/); an AC not committed yet is 0 days old.
Default: one line 'waiting on user (ACs marked [user], R-LIFECYCLE 1.5): n ACs, oldest x days (TASK-a #k)' (for retro-metrics.sh).
--stale DAYS: that line only when an AC is older than DAYS days, otherwise nothing (for session-start.sh).
Both add ', k without a guide' for ACs whose guide is due and missing (only user checks are open in an active task, TASK-674).
Reads files and git history only; nothing from task text is executed."""
import datetime, glob, os, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
import user_checks
ST = stem_status.load()

AC = user_checks.AC_OPEN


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
        sm = re.search(r"^status: *(.*?)\s*$", t, re.M); status = sm.group(1).strip("'\"") if sm else ""
        lacks = user_checks.missing_guides(t, tid, status, ST)
        for n, text in AC.findall(t):
            if not user_checks.is_user(text): continue
            ts = added_at(text)
            res.append((int((now - ts) // 86400) if ts else 0, tid, n, n in lacks))
    return res


def main():
    args = sys.argv[1:]
    stale = int(args[args.index("--stale") + 1]) if "--stale" in args else None
    if not os.path.isdir("backlog/tasks"): return 0
    w = waits()
    guide = lambda xs: ", %d without a guide" % sum(x[3] for x in xs) if any(x[3] for x in xs) else ""
    if stale is not None:
        old = [x for x in w if x[0] > stale]
        if old:
            d, tid, n, _ = max(old)
            print("USER WAITS: %d AC(s) marked [user] wait longer than %d days, oldest %d days (%s #%s)%s; check what an agent can check, ask the user with the guide, or record why it waits (R-LIFECYCLE 1.5)" % (len(old), stale, d, tid, n, guide(old)))
        return 0
    if not w:
        print("waiting on user (ACs marked [user], R-LIFECYCLE 1.5): 0 ACs"); return 0
    d, tid, n, _ = max(w)
    print("waiting on user (ACs marked [user], R-LIFECYCLE 1.5): %d ACs, oldest %d days (%s #%s), %d older than 14 days%s" % (len(w), d, tid, n, sum(x[0] > 14 for x in w), guide(w)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
