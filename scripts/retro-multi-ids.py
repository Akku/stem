#!/usr/bin/env python3
"""TASK-481: counts commit subjects naming several task IDs (retro-metrics.sh used ~9 processes per subject). Usage: retro-multi-ids.py REPO SINCE_LOCAL
Same rule as the shell loop: more than one distinct 'task[- ]?N', or 'task N/M', 'task N,M', 'task N+M', 'task N&M' (case-insensitive)."""
import re, subprocess, sys
repo, since = sys.argv[1], sys.argv[2]
subjects = subprocess.run(["git", "-C", repo, "log", "--since=" + since, "--format=%s"], capture_output=True, text=True, errors="replace").stdout.splitlines()
n = 0
for s in subjects:
    ids = {re.sub(" ", "-", m.lower()) for m in re.findall(r"(?i)task[- ]?[0-9]+", s)}
    if len(ids) > 1 or re.search(r"(?i)task[- ]?[0-9]+[/,+&][0-9]+", s):
        n += 1
print(n)
