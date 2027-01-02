"""Maps changed files to the fixture test files stem-check must run (TASK-374). Imported by stem-check.py.
select(changed) returns the fixture files affected by the listed paths.
classes(root, fname, changed, base) narrows one of those files to test classes (TASK-643); None means the whole file."""
import ast, fnmatch, os, pathlib, re, subprocess, tempfile

ALL = ("test_scripts.py", "test_retro_run.py", "test_tron.py", "test_xl_chain.py")
TRON = ("scripts/tron.py", "scripts/session-start.sh", "scripts/githooks/pre-commit", "scripts/githooks/commit-msg",
        ".github/tests/test_tron.py", ".claude/agents/", ".claude/skills/tron/",
        "docs/agent/DECISION_FRAME.md", "docs/agent/INVARIANTS.md", "docs/agent/PRECEDENTS.md", "docs/agent/TRON.md")
XL_CHAIN = ("scripts/xl-chain.sh", "scripts/xl-watch.py", ".github/tests/test_xl_chain.py")
RETRO = ("scripts/retro-run.py", ".github/tests/test_retro_run.py", "docs/agent/retro-topics",
         "docs/agent/retro-steps.json", ".claude/skills/retro/", ".claude/skills/stem-update/SKILL.md")
SCRIPTS = ("scripts/", ".github/tests/test_scripts.py", ".github/rule-reach.py", ".github/retired-names.py", ".github/task-ids.py", ".github/module-pointers.py", ".github/bump-version.sh",
           ".claude/settings.json", ".claude/hooks/", "docs/agent/modules/", "docs/agent/stem-config.json", "docs/agent/model-classes.json", "docker/")
EVERYTHING = (".github/stem-check.py", ".github/check_select.py", ".github/tests/shard.py", ".github/workflows/")


def select(changed):
    tests = set()
    for f in changed:
        if f.startswith(EVERYTHING): return set(ALL)
        if f.startswith(TRON): tests.add("test_tron.py")
        if f.startswith(RETRO): tests.add("test_retro_run.py")
        if f.startswith(XL_CHAIN): tests.add("test_xl_chain.py")
        if f.startswith(SCRIPTS): tests.add("test_scripts.py")
        if fnmatch.fnmatch(f, ".claude/skills/*/SKILL.md") and not f.startswith(".claude/skills/tron/"): tests.add("test_scripts.py")
    return tests


# Used by too many scripts to be attributed to test classes by name: always the whole file.
CENTRAL = ("scripts/hooklib.py", "scripts/lib/", "scripts/hooks/", "scripts/dependencies")
SCANS = re.compile(r"SCRIPTS\.r?glob\(|copytree\(ROOT,")  # classes that check every script


def _nodes(source):
    """Top-level definitions of a test file: name -> (first line, last line, source, referenced top-level names)."""
    tree, lines = ast.parse(source), source.splitlines(True)
    nodes = {}
    for n in tree.body:
        if isinstance(n, (ast.ClassDef, ast.FunctionDef)):
            names = [n.name]
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            names = [t.id for t in getattr(n, "targets", [getattr(n, "target", None)]) if isinstance(t, ast.Name)]
        else:
            continue
        first = min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])])
        refs = {x.id for x in ast.walk(n) if isinstance(x, ast.Name)}
        for name in names:
            nodes[name] = (first, n.end_lineno, "".join(lines[first - 1:n.end_lineno]), refs, isinstance(n, ast.ClassDef))
    return nodes


def _closure(nodes, name):
    seen, todo = {name}, [name]
    while todo:
        for ref in nodes[todo.pop()][3]:
            if ref in nodes and ref not in seen:
                seen.add(ref)
                todo.append(ref)
    return seen


def _changed_names(root, path, nodes, source, base):
    """Top-level names whose lines differ from base; None if a change cannot be attributed to one."""
    diff = subprocess.run(["git", "-C", str(root), "diff", "--no-renames", "-U0", base, "--", path],
                          capture_output=True, text=True)
    hunks = re.findall(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", diff.stdout, re.M)
    if diff.returncode or not hunks:  # untracked or unreadable
        return None
    lines, names = source.splitlines(), set()
    for start, count in hunks:
        start, count = int(start), 1 if count == "" else int(count)
        for no in range(start, start + max(count, 1)):  # count 0: lines removed after line `start`
            hit = [k for k, v in nodes.items() if v[0] <= no <= v[1]]
            names.update(hit)
            text = lines[no - 1].strip() if 0 < no <= len(lines) else ""
            if not hit and count and text and not text.startswith("#"):
                return None
    return names


def classes(root, fname, changed, base):
    """Test classes of fname affected by the changed paths, or None for the whole file."""
    root, own = pathlib.Path(root), ".github/tests/" + fname
    source = (root / own).read_text()
    nodes = _nodes(source)
    # a test class: it, or a base class or helper class it uses, defines tests
    tests = {k: _closure(nodes, k) for k, v in nodes.items() if v[4]}
    tests = {k: c for k, c in tests.items() if any("def test" in nodes[x][2] for x in c if nodes[x][4])}
    text = {k: "".join(nodes[x][2] for x in c) for k, c in tests.items()}
    picked = set()
    for f in changed:
        if fname not in select([f]):
            continue
        if f.startswith(EVERYTHING + CENTRAL):
            return None
        if f == own:
            names = _changed_names(root, own, nodes, source, base)
            if names is None:
                return None
            hit = {k for k, c in tests.items() if c & names}
        elif f.startswith("scripts/"):
            p = pathlib.PurePosixPath(f)
            pattern = r"(?<![\w.-])" + re.escape(p.name) + r"(?![\w-])"
            if p.suffix == ".py":
                pattern += r"|\b(?:import|from)\s+" + re.escape(p.stem) + r"\b"
            hit = {k for k, t in text.items() if re.search(pattern, t)}
            if hit:
                hit |= {k for k, t in text.items() if SCANS.search(t)}
        else:
            return None
        if not hit:
            return None
        picked |= hit
    return picked or None


def strict_git_env(env):
    """TASK-386: env for test shards where git never guesses an identity (CI has none, macOS auto-detects one):
    a raw commit without user.name/email or GIT_AUTHOR_*/GIT_COMMITTER_* fails locally as it does in CI."""
    cfg = os.path.join(tempfile.mkdtemp(prefix="stem-gitcfg-"), "gitconfig")
    with open(cfg, "w") as f:
        f.write("[user]\n\tuseConfigOnly = true\n")
    return dict(env, GIT_CONFIG_GLOBAL=cfg, GIT_CONFIG_NOSYSTEM="1")
