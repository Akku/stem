#!/usr/bin/env python3
"""TASK-481: the per-task Done checks (and the XL gates, TASK-641) of scripts/check-backlog.sh in ONE process (the shell loop spawned ~15 processes per Done task).
Usage: check-backlog-done.py FILE...   (env STEM_PLAN_CHECK_SINCE, STEM_XL_COUNT=0 skips running XL counters, STEM_XL_TIMEOUT seconds, STEM_CHECK_INDEX=1 reads dependencies from the index; run from the repository root)
Prints problem lines as the shell did. Exit 1 when a problem was printed."""
import os, pathlib, re, subprocess, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import stem_status
import user_checks
ST = stem_status.load()   # TASK-484: status names

since_pc = os.environ.get("STEM_PLAN_CHECK_SINCE", "2026-11-30")
OPEN = re.compile(r"^- \[ \] #", re.M)


def field(text, key):   # awk -F': ' '/^key:/{print $2; exit}'
    m = re.search(r"^" + key + r":.*$", text, re.M)
    return m.group(0).split(": ", 1)[1].strip("'\"\r") if m and ": " in m.group(0) else ""


def stamp(text, key, n):   # awk -F"'" '/^key:/{print substr($2,1,n); exit}'
    m = re.search(r"^" + key + r":.*$", text, re.M)
    parts = m.group(0).split("'") if m else []
    return parts[1].replace("T", " ", 1)[:n] if len(parts) > 1 else ""   # backlog.md >= 1.57 writes 'YYYY-MM-DDTHH:MM:SSZ'


def is_xl(text):
    fm = re.match(r"---\s*\n(.*?)^---", text, re.S | re.M)
    m = re.search(r"^labels:(.*(?:\n[ \t]*-.*)*)", fm.group(1), re.M) if fm else None
    return bool(m) and "size-xl" in [x.strip(" \t\r'\"[]").lower() for x in re.split(r",|\n[ \t]*-", m.group(1))]


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True, text=True, errors="replace")
    return r.stdout if r.returncode == 0 else ""


def committed_versions(path):
    """Texts of this task in HEAD and in the branch being merged (found by its ID, a retitled task gets a new file name)."""
    prefix = os.path.basename(path).split(" - ")[0] + " - "   # completed/archive: a Done task moved back to backlog/tasks was accepted before
    old = [f"{ref}:{p}" for ref in ("HEAD", "MERGE_HEAD")
           for p in git("ls-tree", "-r", "-z", "--name-only", ref, "backlog/tasks", "backlog/completed", "backlog/archive/tasks").split("\0")
           if os.path.basename(p).startswith(prefix)]
    return [git("show", p) for p in old]


def was_done(path):
    """True when HEAD, or the branch being merged, already holds this task as Done."""
    return any(field(t, "status") == ST.done for t in committed_versions(path))


def guide_problem(path, text, tid):
    """(line, refuse) when only user checks are open and a guide is missing (R-LIFECYCLE 1.5, TASK-674). Refuses the commit that reaches this state;
    a task that was there before (tools edit its labels) and a Tron run only get a notice."""
    lacks = lambda t: user_checks.missing_guides(t, tid, field(t, "status"), ST)
    nums = lacks(text)
    if not nums:
        return "", False
    line = (f"{tid}: only user checks are open, but {', '.join('AC#' + n for n in nums)} has no guide. First check it yourself or with an independent agent if any can; "
            "otherwise add the notes block: line 'User check AC#n: <why no agent can>' (these words stay English), directly below it the steps '1. ...' (R-LIFECYCLE 1.5)")
    old = bool(os.environ.get("STEM_TRON_RUN")) or any(lacks(t) for t in committed_versions(path))
    return ("notice: " if old else "") + line, not old


def xl_counter(tid):
    """Problem with the remainder counter of an XL task, or '' when it reports 0."""
    script = f"scripts/local/remaining-{tid.lower()}.sh"
    if not os.path.isfile(script) or not git("ls-files", "--", script):
        return f"the counter {script} is missing or not in git"
    if git("diff", "--name-only", "--", script):
        return f"the counter {script} has unstaged changes (stage the version that counts)"
    if os.environ.get("STEM_XL_COUNT") == "0":
        return ""
    limit = int(os.environ.get("STEM_XL_TIMEOUT", "600"))
    try:
        r = subprocess.run(["bash", script], capture_output=True, text=True, errors="replace", timeout=limit, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"the counter {script} did not finish within {limit} s"
    if r.returncode != 0:
        return f"the counter {script} failed (exit {r.returncode})"
    last = (r.stdout.strip().splitlines() or [""])[-1].strip()
    if not re.fullmatch(r"[0-9]+", last):
        return f"the last output line of {script} is not a number"
    return "" if int(last) == 0 else f"the counter {script} reports {int(last)} open item(s)"


TEXT = re.compile(r"^(backlog|docs/agent)/|\.(md|txt|rst|adoc)$", re.I)   # no rework in the sense of R-XL
NOT_TEXT = re.compile(r"(^|/)((requirements|constraints)[^/]*|CMakeLists)\.txt$", re.I)


def changed_by(commit):
    """Files a commit changed; for a merge only what was resolved by hand (Git before 2.35: every file that differs from all parents)."""
    r = subprocess.run(["git", "show", "--remerge-diff", "--no-renames", "--format=", "--name-only", "-z", commit], capture_output=True, text=True, errors="replace")
    return (r.stdout if r.returncode == 0 else git("diff-tree", "--cc", "--no-commit-id", "--name-only", "-r", "-z", commit)).split("\0")


def xl_review(lines, tid):
    """Problems of the 'XL review:' lines (lines also holds the 'Scope change:' lines between them): sample size and failures, and code of this task changed after the reviewed commit."""
    out = []
    scope = max([i for i, l in enumerate(lines) if l.startswith("Scope change:")], default=-1)
    recent = len([1 for l in lines[scope + 1:] for _ in re.findall(r"sample [0-9]{1,9}/[0-9]{1,9}, [0-9]{1,9} failed", l)])   # samples since the last scope change
    lines = [l for l in lines if l.startswith("XL review:")]
    samples = [s for l in lines for s in re.findall(r"sample ([0-9]{1,9})/([0-9]{1,9}), ([0-9]{1,9}) failed", l)]
    if not samples:
        out.append("no 'XL review:' line names its 'sample <checked>/<total>, <failed> failed'")
    else:
        checked, total, failed = map(int, samples[-1])
        most = [max(int(s[i]) for s in samples[-recent:]) for i in range(3)]
        need = min(total, max(10, (total + 9) // 10))
        if checked > total or failed > checked:
            out.append(f"the review sample {checked}/{total}, {failed} failed is impossible")
        elif recent and [checked, total, failed] != most:
            out.append(f"the last review sample {checked}/{total}, {failed} failed is smaller than an earlier one: count everything checked so far, failed items stay counted (rework only: 'sample unchanged')")
        elif checked < need:
            out.append(f"the review sample {checked}/{total} is too small (at least {need})")
        elif checked < total and failed * 20 >= checked:
            out.append(f"{failed} of {checked} sampled items failed (5 % or more): extend the sample or check every item")
    commits = re.findall(r"up to ([0-9a-f]{7,40})(?![0-9A-Za-z])", lines[-1])
    if not commits:
        return out + ["the last 'XL review:' line names no reviewed commit ('up to <commit>')"]
    sha = commits[-1]
    if subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True).returncode:
        return out + [f"the reviewed commit {sha} is not in the history of this branch (after a rebase the reviewer confirms the new commit in a new line, then the user accepts; shallow clone: git fetch --unshallow)"]
    names = git("diff", "--cached", "--no-renames", "--name-only", "-z").split("\0")
    own = re.compile(r"(^|[^A-Za-z0-9-])" + re.escape(tid) + r"([^0-9.]|$)", re.I)   # only the IDs before the colon; a subtask is a task of its own
    for l in git("log", "--format=%H %s", f"{sha}..HEAD").splitlines():
        commit, _, subject = l.partition(" ")
        if own.search(subject.split(":")[0]):
            names += changed_by(commit)
    code = sorted({n for n in names if n and (not TEXT.search(n) or NOT_TEXT.search(n))}, key=os.fsencode)
    if code:
        more = f" and {len(code) - 1} more" if len(code) > 1 else ""
        out.append(f"code changed after the reviewed commit {sha}: {code[0]}{more} (review these changes, then add a new 'XL review:' line)")
    return out


def xl_problems(path, text, tid):
    """R-XL gates: In Progress needs the alignment line; the change to Done needs counter 0, the independent review (sample, no code changed after it) and then the user's acceptance."""
    m = re.search(r"<!-- SECTION:NOTES:BEGIN -->(.*?)<!-- SECTION:NOTES:END -->", text, re.S)
    notes = m.group(1) if m else ""
    if field(text, "status") == ST.active:   # with only two status names 'active' is the to-do status: no start gate possible
        return [] if ST.active == ST.todo or re.search(r"^[ \t]*Alignment:[ \t]*\d{4}-\d{2}-\d{2}", notes, re.M) else ["size-XL task In Progress without an 'Alignment: <date>, ...' notes line (align with the user first)"]
    if was_done(path):
        return []
    out = [p for p in [xl_counter(tid)] if p]
    review = [x.start() for x in re.finditer(r"^[ \t]*XL review:[ \t]*[^<\s]", notes, re.M)]
    if not review:
        out.append("no 'XL review: <who>, <scope>, <result>' notes line (independent review)")
    else:
        out += xl_review(re.findall(r"^[ \t]*((?:XL review|Scope change):[ \t]*[^<\s].*)$", notes, re.M), tid)
    if not re.search(r"^[ \t]*user-accepted:[ \t]*[^<\s]", notes[review[-1]:] if review else notes, re.M):
        out.append("no 'user-accepted: <what>' notes line" + (" after the last 'XL review:' line" if review else "") + " (only the user accepts)")
    return ["size-XL task Done but " + p for p in out]


def task_key(path):
    """(lowercase prefix, number without leading zeros) of a task file name, or None."""
    name = os.path.basename(path)
    m = re.match(r"^(.*)-0*([^-]*)$", name.split(" - ")[0].lower()) if " - " in name else None
    return (m.group(1), m.group(2)) if m else None


def main(files):
    texts = {}
    for f in files:
        if os.path.isfile(f):
            texts[f] = open(f, errors="replace").read()
    # dependency lookup over every task file: task_key -> status
    status_by_key = {}
    for p in pathlib.Path("backlog/tasks").glob("*.md"):
        key = task_key(p.name)
        if key and key not in status_by_key:
            t = texts.get(str(p)) or texts.get("./" + str(p))
            if t is None:
                t = p.read_text(errors="replace")
            status_by_key[key] = field(t, "status")
    # TASK-659: the commit hook judges a dependency by what is committed; a file only in the work folder is not Done there
    index = bool(os.environ.get("STEM_CHECK_INDEX"))
    committed = {task_key(p): p for p in git("ls-files", "-z", "--", ":(glob)backlog/tasks/*.md").split("\0") if task_key(p)} if index else {}

    def dep_status(key):   # None: no such task
        if not index:
            return status_by_key.get(key)
        if key in committed:
            return field(git("show", ":" + committed[key]), "status")
        return "" if key in status_by_key else None
    bad = 0
    for f in files:
        text = texts.get(f)
        if text is None:
            continue
        tid = field(text, "id")
        if index:   # only in the commit hook; a scan of all tasks stays silent
            line, refuse = guide_problem(f, text, tid)
            if line:
                print(line); bad = 1 if refuse else bad
        if field(text, "status") not in (ST.done, ST.active):
            continue
        if is_xl(text):
            for p in xl_problems(f, text, tid):
                print(f"{tid}: {p}; R-XL, docs/agent/XL.md"); bad = 1
        if field(text, "status") != ST.done:
            continue
        opn = len(OPEN.findall(text))
        ac = re.search(r"<!-- AC:BEGIN -->.*?<!-- AC:END -->", text, re.S)
        for ln in (ac.group(0).splitlines() if ac else []):
            if not ln.startswith("- [ ] #"):
                continue
            n = ln[len("- [ ] #"):].split(" ")[0]
            if not ln.endswith(f"[probe: {tid}#{n}]"):
                continue
            g = subprocess.run(["git", "grep", "--cached", "-h", "-F", f"probe.py fire {tid}#{n} ", "--", ".", ":!backlog", ":!docs", ":!.github"],
                               capture_output=True, text=True, errors="replace").stdout
            if len(g.splitlines()) == 1:
                opn -= 1
        if opn > 0:
            print(f"{tid}: Done with {opn} unchecked box(es) (an AC only later real use can prove: usage probe, docs/agent/PROBES.md)"); bad = 1
        upd_d = stamp(text, "updated_date", 10)
        if upd_d and not upd_d < since_pc:
            if re.search(r"^  - size-(?:[ML]|XL)$", text, re.M) and not re.search(r"^Plan check:", text, re.M):
                print(f"{tid}: size-M/L/XL task Done without a 'Plan check:' line (adjacent states, defect class, search for sibling copies; R-LIFECYCLE plan rules)"); bad = 1
        m = re.search(r"^dependencies:[ \t]*\n((?:  - .*\n?)*)", text, re.M)
        for dl in (m.group(1).splitlines() if m else []):
            dep = dl.split()[1] if len(dl.split()) > 1 else ""
            if not dep or "-" not in dep:
                continue
            pre, num = dep.lower().rsplit("-", 1)
            st = dep_status((pre, num.lstrip("0")))
            if st is not None and st != ST.done:
                print(f"{tid}: Done but depends on {dep} which is not Done" + (" in this commit" if index else "")); bad = 1
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
