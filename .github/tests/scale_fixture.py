#!/usr/bin/env python3
"""TASK-481: synthetic mature project for scale tests and before/after timings (STEM maintenance only).
Usage: python3 .github/tests/scale_fixture.py DIR [TASKS]   builds a git repo with TASKS task files (default 450, ~2 commits each) and copies scripts/."""
import os, pathlib, random, shutil, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def task_text(n, status, created, updated, deps=()):
    ac = "- [x] #1 first" if status == "Done" else "- [ ] #1 first"
    dep = "dependencies:\n" + "".join(f"  - TASK-{d}\n" for d in deps) if deps else "dependencies: []\n"
    notes = "PASS ok\n" if status == "Done" else ""
    labels = "  - size-M\n" if n % 3 == 0 else "  - size-S\n"
    pc = "Plan check: adjacent states checked\n" if n % 3 == 0 and status == "Done" else ""
    return (f"---\nid: TASK-{n}\ntitle: Task {n}\nstatus: {status}\ncreated_date: '{created}'\nupdated_date: '{updated}'\n"
            f"labels:\n{labels}{dep}---\n\n## Description\n\n<!-- SECTION:DESCRIPTION:BEGIN -->\nIntent: synthetic task number {n} for scale checks\n<!-- SECTION:DESCRIPTION:END -->\n\n"
            f"## Acceptance Criteria\n<!-- AC:BEGIN -->\n{ac}\n<!-- AC:END -->\n\n## Implementation Notes\n\n<!-- SECTION:NOTES:BEGIN -->\n{notes}{pc}<!-- SECTION:NOTES:END -->\n")


def build(dest, tasks=450, seed=1):
    dest = pathlib.Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "backlog" / "tasks").mkdir(parents=True)
    (dest / "docs" / "agent" / "retros").mkdir(parents=True)
    shutil.copytree(ROOT / "scripts", dest / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    rnd = random.Random(seed)

    def git(*a, date=None):
        env = dict(os.environ, **GIT_ENV)
        if date:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
        r = subprocess.run(["git", *a], cwd=dest, env=env, capture_output=True, text=True)
        if r.returncode:  # TASK-527: show why git failed (exit 128 seen once under full-run load)
            raise RuntimeError(f"git {' '.join(a)} exit {r.returncode}: {r.stderr.strip()}")

    git("init", "-q", "-b", "main")
    (dest / "docs/agent/retros/2026-11-20.md").write_text("retro\n")
    git("add", "-A"); git("commit", "-q", "-m", "init", date="2026-09-01T08:00:00")
    # 80 percent Done; the last 20 percent are open. Dates run over 80 days, ids are zero-free (TASK-n).
    for n in range(1, tasks + 1):
        day = 1 + (n * 80) // tasks
        d0 = f"2026-{9 + (day - 1) // 30:02d}-{(day - 1) % 30 + 1:02d}"
        done = n <= int(tasks * 0.8)
        deps = [rnd.randint(1, n - 1)] if n > 5 and rnd.random() < 0.3 else []
        p = dest / "backlog" / "tasks" / f"task-{n} - Task {n}.md"
        p.write_text(task_text(n, "To Do", f"{d0} 08:00", f"{d0} 08:00", deps))
        git("add", "-A"); git("commit", "-q", "-m", f"TASK-{n}: create", date=f"{d0}T08:00:00")
        if done:
            p.write_text(task_text(n, "Done", f"{d0} 08:00", f"{d0} 16:00", deps))
            git("add", "-A"); git("commit", "-q", "-m", f"TASK-{n}: done", date=f"{d0}T16:00:00")
    return dest


if __name__ == "__main__":
    out = build(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 450)
    print(out)
