#!/usr/bin/env python3
"""TASK-571: meta share of commits split by kind (release / meta / value) and by task size (S/M/L), per repository.
Usage: retro-meta-split.py REPO LABEL SINCE   (SINCE as for git --since). Prints text lines for retro-metrics.sh.
Kinds by subject: release = Release/tag-style subject; meta = handoff, sync, retro, stem-update or process; value = the rest.
Per size: for each task ID named in a commit subject (a commit naming n IDs counts 1/n for each), commits per task and the meta share;
size comes from the task file's `size-X` label (none: 'unsized'). Keyword-based, an indication."""
import collections, pathlib, re, subprocess, sys

REL = re.compile(r"^(release\b|v?\d+\.\d+\.\d+)", re.I)
META = re.compile(r"handoff|sync|retro|stem-update|process", re.I)
ID = re.compile(r"task[- ]?(\d+(?:\.\d+)?)", re.I)


def kind(s):
    return "release" if REL.search(s) else "meta" if META.search(s) else "value"


def sizes(repo):
    out = {}
    for f in pathlib.Path(repo, "backlog").rglob("task-*.md"):
        m = re.match(r"task-(\d+(?:\.\d+)?) ", f.name)
        if not m:
            continue
        t = f.read_text(errors="ignore")[:1500]
        s = re.search(r"size-(XL|[SML])\b", t)
        out[m.group(1)] = s.group(1) if s else "unsized"
    return out


def pct(a, b):
    return f"{round(100 * a / b)} %" if b else "0 %"


def main(repo, label, since):
    subs = subprocess.run(["git", "-C", repo, "log", f"--since={since}", "--format=%s"], capture_output=True, text=True).stdout.splitlines()
    n = len(subs)
    k = collections.Counter(kind(s) for s in subs)
    print(f"{label}: meta split of {n} commits: release {k['release']} ({pct(k['release'], n)}), meta {k['meta']} ({pct(k['meta'], n)}), value {k['value']} ({pct(k['value'], n)}); "
          f"meta share without releases {pct(k['meta'], n - k['release'])}")
    sz = sizes(".")   # task files live in the repo the script runs from (a product repo names harness task IDs)
    per = collections.defaultdict(lambda: [0.0, 0.0])   # task -> [commits, meta commits]
    for s in subs:
        ids = set(ID.findall(s))
        if not ids or kind(s) == "release":
            continue
        for i in ids:
            per[i][0] += 1 / len(ids)
            per[i][1] += (1 / len(ids)) if kind(s) == "meta" else 0
    by = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for i, (c, m) in per.items():
        b = by[sz.get(i, "unsized")]
        b[0] += 1; b[1] += c; b[2] += m
    if not by:
        print(f"{label}: meta per task size: no commit names a task")
    for s in ("S", "M", "L", "XL", "unsized"):
        if s in by:
            t, c, m = by[s]
            print(f"{label}: size {s}: {t} tasks, {c / t:.1f} commits/task, meta share {pct(m, c)} (per task, releases excluded)")


if __name__ == "__main__":
    main(*sys.argv[1:4])
