#!/usr/bin/env python3
"""Leftovers of earlier sessions, cleaned after a confirmed handoff (handoff skill, step 5 "Clean up after the start", TASK-628).
Usage: scripts/handoff-leftovers.py snapshot | list | prune   [--repo PATH]
The successor already works in the same checkout, so only what existed BEFORE its start may be touched:
  snapshot  right before the start: store HEAD, branch and every uncommitted path (in the git dir, nothing to ignore or commit)
  list      after the start: OLD = in the snapshot, unchanged since and older than FILE_HOURS (you judge these);
            ACTIVE = everything else (leave it alone); plus the worktrees and branches that prune would remove or keep
  prune     remove agent worktrees and branches that hold nothing of their own: merged into the main branch, clean, no ignored files
            except regenerable ones and local logs, not locked, idle for WORKTREE_DAYS. Never forces; prints each SHA (undo: git branch NAME SHA)
Never deletes, stages or commits a file of the checkout itself, and never pushes. Exit 0; 2 usage; 3 no usable snapshot or repository."""
import json, os, re, subprocess, sys, time

FILE_HOURS, WORKTREE_DAYS = 24, 7
AGENT_BRANCH = re.compile(r"^(claude|codex)/|^task-\d+(\.\d+)?$")
REGENERABLE = {"__pycache__", ".agent-logs", ".pytest_cache", ".mypy_cache", ".ruff_cache", "node_modules", ".DS_Store"}


def git(repo, *a, check=True):
    r = subprocess.run(["git", "--no-optional-locks", "-C", repo, *a], capture_output=True, text=True, errors="surrogateescape")
    if check and r.returncode: raise RuntimeError(r.stderr.strip() or "git %s failed" % a[0])
    return r.stdout if check else r


def dirty(repo, ignored=False):
    """[(status, path)]; -z keeps spaces and umlauts intact, a rename also names its source."""
    out = git(repo, "status", "--porcelain", "-z", "-uall" if not ignored else "-unormal", *(["--ignored"] if ignored else [])).split("\0")
    rows, i = [], 0
    while i < len(out):
        if out[i]:
            st, p = out[i][:2], out[i][3:]; rows.append((st, p))
            if "R" in st or "C" in st: i += 1; rows.append((st, out[i]))
        i += 1
    return rows


def stamp(repo, path):
    try: s = os.lstat(os.path.join(repo, path)); return [s.st_mtime_ns, s.st_size]
    except OSError: return None  # deleted


def store(repo): return os.path.join(repo, git(repo, "rev-parse", "--git-path", "handoff-leftovers.json").strip())


def main_branch(repo):
    r = git(repo, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", check=False).stdout.strip()
    for b in ([r.split("/", 1)[1]] if "/" in r else []) + ["main", "master"]:
        if git(repo, "rev-parse", "-q", "--verify", "refs/heads/" + b, check=False).returncode == 0: return b
    raise RuntimeError("no main branch found")


def merged(repo, rev, base): return git(repo, "merge-base", "--is-ancestor", rev, "refs/heads/" + base, check=False).returncode == 0


def worktrees(repo):
    rows = []
    for block in git(repo, "worktree", "list", "--porcelain").strip().split("\n\n"):
        w = dict((l.split(" ", 1) + [""])[:2] for l in block.splitlines())
        w["branch"] = w.get("branch", "").replace("refs/heads/", "", 1); rows.append(w)
    return rows


def ref_time(repo, ref, sha):
    """When the ref last moved (reflog), else the commit date."""
    m = re.search(r"@\{(\d+)\}", git(repo, "log", "-g", "-1", "--format=%gd", "--date=unix", ref, "--", check=False).stdout)
    return int(m.group(1)) if m else int(git(repo, "log", "-1", "--format=%ct", sha))


def why_keep(repo, w, base):
    p = w["worktree"]
    if not os.path.isdir(p): return "folder missing (git worktree prune)"
    if os.path.realpath(p) == os.path.realpath(repo): return "this checkout"
    if "locked" in w: return "locked"
    if not (AGENT_BRANCH.match(w["branch"]) or "/.claude/worktrees/" in p): return "not an agent worktree"
    if w["branch"] == base or not merged(repo, w["HEAD"], base): return "not merged into %s" % base
    rows = dirty(p, ignored=True)
    if any(st != "!!" for st, _ in rows): return "uncommitted changes"
    extra = [f for _, f in rows if not REGENERABLE & set(f.rstrip("/").split("/")) and not f.endswith(".pyc")]
    if extra: return "ignored files that git does not hold: %s" % ", ".join(extra[:3])
    d = git(p, "rev-parse", "--absolute-git-dir").strip()  # not the mtime of index or logs/HEAD: git status and gc touch them
    last = max(os.path.getmtime(os.path.join(d, "HEAD")), ref_time(p, "HEAD", w["HEAD"]))
    if time.time() - last < WORKTREE_DAYS * 86400: return "used in the last %d days" % WORKTREE_DAYS
    return ""


def branches(repo, base, taken):
    """Merged agent branches whose last ref update is old and that no worktree holds."""
    rows = []
    for l in git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").splitlines():
        name, sha = l.rsplit(" ", 1)
        if name == base or name in taken or not AGENT_BRANCH.match(name) or not merged(repo, sha, base): continue
        t = ref_time(repo, "refs/heads/" + name, sha)
        if time.time() - t >= WORKTREE_DAYS * 86400: rows.append((name, sha))
    return rows


def main(argv):
    repo = "."
    if "--repo" in argv:
        i = argv.index("--repo")
        if i + 1 >= len(argv): print("usage: --repo needs a path", file=sys.stderr); return 2
        repo = argv[i + 1]; argv = argv[:i] + argv[i + 2:]
    if len(argv) != 1 or argv[0] not in ("snapshot", "list", "prune"): print(__doc__.split("\n")[1], file=sys.stderr); return 2
    try:
        repo = git(repo, "rev-parse", "--show-toplevel").rstrip("\n")
        if argv[0] == "snapshot":
            data = {"time": time.time(), "head": git(repo, "rev-parse", "HEAD").strip(), "branch": git(repo, "branch", "--show-current").strip(),
                    "paths": {p: stamp(repo, p) for _, p in dirty(repo)}}
            with open(store(repo), "w") as f: json.dump(data, f)
            print("leftovers: snapshot of %d uncommitted path(s) at %s" % (len(data["paths"]), data["head"][:9])); return 0
        base, wts = main_branch(repo), worktrees(repo)
        if argv[0] == "list":
            try:
                with open(store(repo)) as f: snap = json.load(f)
            except (OSError, ValueError): print("leftovers: no snapshot: files stay untouched (run snapshot before the start)", file=sys.stderr); return 3
            print("snapshot: branch %s at %s, %d min ago" % (snap["branch"] or "(detached)", snap["head"][:9], (time.time() - snap["time"]) // 60))
            for st, p in dirty(repo):
                s = stamp(repo, p)
                if p not in snap["paths"] or snap["paths"][p] != s: print("ACTIVE %s %s (new or changed since the snapshot)" % (st, p))
                elif s is None: print("ACTIVE %s %s (deleted, age unknown)" % (st, p))
                elif snap["time"] - s[0] / 1e9 < FILE_HOURS * 3600: print("ACTIVE %s %s (younger than %d h)" % (st, p, FILE_HOURS))
                else: print("OLD    %s %s (%d days)" % (st, p, (snap["time"] - s[0] / 1e9) // 86400))
        for w in wts[1:]:
            why = why_keep(repo, w, base); label = "worktree %s %s" % (w["worktree"], w["HEAD"][:9])
            if why: print("keep   %s: %s" % (label, why)); continue
            if argv[0] == "list": print("prune  " + label); continue
            r = git(repo, "worktree", "remove", w["worktree"], check=False)
            print("removed %s" % label if r.returncode == 0 else "keep   %s: %s" % (label, r.stderr.strip()))
        for name, sha in branches(repo, base, {w["branch"] for w in worktrees(repo)}):
            if argv[0] == "list": print("prune  branch %s %s" % (name, sha[:9])); continue
            r = git(repo, "branch", "-d", name, check=False)
            print("removed branch %s %s" % (name, sha[:9]) if r.returncode == 0 else "keep   branch %s: %s" % (name, r.stderr.strip().splitlines()[0]))
        return 0
    except (RuntimeError, OSError) as ex: print("leftovers: %s" % ex, file=sys.stderr); return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
