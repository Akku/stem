#!/usr/bin/env python3
"""TASK-645: durations of scripts/run.sh runs. run.sh appends one tab-separated line per run to runs.tsv in its log folder:
  start epoch, label, PASS|FAIL, exit code, wall seconds, CPU seconds, log file name
and this script appends a line with NOTICE in the third column (then: slow|grown, wall seconds, median, log file name) for every notice it printed.
Usage: run_stats.py notice FILE [LOG]        hint line for the run with that log file name (default: the last run), or nothing (called by run.sh)
       run_stats.py report FILE [EPOCH]      cost per label since EPOCH (called by retro-metrics.sh)
Imported by retro-topics.py for its run_minutes and run_notices signals.
Thresholds, replayed on about 2600 runs of three projects (2026-10 to 2026-12), about 1 % of the runs get a hint:
  slow   more than 3x the median of the last 20 passing runs, at least 60 s more, and 1.5x above their 90th percentile (a label with
         mixed small and full runs has a wide normal range). Found all four hanging runs (21 to 67 minutes, median 70 s).
  grown  median of the last 10 passing runs at least 2x that of the 20 oldest among the last 100, and 30 s more; once per 30 days and label.
         Found the creeping case (11 s to 44 s) that a comparison with the directly preceding runs missed.
Catch metric: notices per period in the report. Expires 2027-06-30 if they never led to a change (R-LEARNING)."""
import collections, statistics, sys

SLOW_FACTOR, SLOW_EXTRA, SLOW_P90 = 3, 60, 1.5
GROWN_FACTOR, GROWN_EXTRA, GROWN_WINDOW, GROWN_PAUSE = 2, 30, 100, 30 * 86400
Run = collections.namedtuple("Run", "start label status exit wall cpu log")
Notice = collections.namedtuple("Notice", "start label kind wall median log")


def load(path):
    """(runs, notices) in file order; unreadable lines are skipped."""
    runs, notices = [], []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh: lines = fh.read().splitlines()
    except OSError: return runs, notices
    for line in lines:
        f = line.split("\t")
        try:
            if len(f) != 7: continue
            if f[2] == "NOTICE": notices.append(Notice(int(f[0]), f[1], f[3], float(f[4]), float(f[5]), f[6]))
            else: runs.append(Run(int(f[0]), f[1], f[2], int(f[3]), float(f[4]), float(f[5]), f[6]))
        except ValueError: continue
    return runs, notices


def slow_median(earlier, wall):
    """Median of the earlier passing runs when `wall` is far above them, else None."""
    prev = sorted(r.wall for r in earlier if r.status == "PASS")
    if len(prev) < 5: return None
    m, p90 = statistics.median(prev), prev[int(0.9 * (len(prev) - 1))]
    return m if wall > SLOW_FACTOR * m and wall - m >= SLOW_EXTRA and wall > SLOW_P90 * p90 else None


def grown(runs):
    """(old median, new median) when a label's passing runs grew strongly, else None."""
    w = [r.wall for r in runs if r.status == "PASS"][-GROWN_WINDOW:]
    if len(w) < 30: return None
    old, new = statistics.median(w[:20]), statistics.median(w[-10:])
    return (old, new) if new >= GROWN_FACTOR * old and new - old >= GROWN_EXTRA else None


def notice(path, log=None):
    runs, notices = load(path)
    if log: runs = runs[:max((i + 1 for i, r in enumerate(runs) if r.log == log), default=0)]  # parallel runs: judge the caller's run, not a later line
    if not runs: return
    last = runs[-1]
    same = [r for r in runs if r.label == last.label]
    passed = [r for r in same[:-1] if r.status == "PASS"][-20:]
    m = slow_median(passed, last.wall)
    if m is not None:
        kind = "slow"
        text = f"took {last.wall:.0f}s, normal is {m:.0f}s: check for a hang or a missing time limit"
    else:
        if last.status != "PASS" or any(n.label == last.label and n.kind == "grown" and last.start - n.start < GROWN_PAUSE for n in notices): return
        g = grown(same)
        if not g: return
        kind, m = "grown", g[0]
        text = f"now takes {g[1]:.0f}s, earlier {m:.0f}s: run fewer tests per task or speed up the slowest ones"
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(f"{last.start}\t{last.label}\tNOTICE\t{kind}\t{last.wall:.1f}\t{m:.1f}\t{last.log}\n")
    print(f"RUN TIME: {last.label} {text} (R-VERIFY). Tell the user in one line.")


def report(path, since=0, top=8):
    runs, notices = load(path)
    runs, notices = [r for r in runs if r.start >= since], [n for n in notices if n.start >= since]
    if not runs: return
    print(f"run time by run.sh label ({len(runs)} runs, {sum(r.wall for r in runs) / 60:.0f} min, CPU {sum(r.cpu for r in runs) / 60:.0f} min; "
          f"run time notices: {sum(n.kind == 'slow' for n in notices)} slow, {sum(n.kind == 'grown' for n in notices)} grown):")
    by = collections.defaultdict(list)
    for r in runs: by[r.label].append(r)
    ranked = sorted(by.items(), key=lambda kv: -sum(r.wall for r in kv[1]))
    for label, rs in ranked[:top]:
        out = [n.wall for n in notices if n.label == label and n.kind == "slow"]
        print(f"  {label}: {len(rs)} runs, {sum(r.wall for r in rs) / 60:.1f} min, median {statistics.median(r.wall for r in rs):.0f}s, "
              f"outliers {len(out)}" + (f" (longest {max(out):.0f}s)" if out else ""))
    if len(ranked) > top: print(f"  {len(ranked) - top} more labels: {sum(r.wall for _, rs in ranked[top:] for r in rs) / 60:.1f} min")


if __name__ == "__main__":
    if len(sys.argv) in (3, 4) and sys.argv[1] == "notice": notice(*sys.argv[2:])
    elif len(sys.argv) in (3, 4) and sys.argv[1] == "report": report(sys.argv[2], int(sys.argv[3]) if len(sys.argv) == 4 else 0)
    else: sys.exit("usage: run_stats.py notice FILE [LOG] | report FILE [EPOCH]")
