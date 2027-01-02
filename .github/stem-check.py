#!/usr/bin/env python3
"""STEM self-check (STEM maintenance only; removed from projects by SETUP.md).
Checks rule markers, rule index, script syntax, script fixture tests, skill frontmatter, JSON and version consistency."""
import json, re, subprocess, sys, pathlib
root = pathlib.Path(__file__).resolve().parent.parent
errors = []
def err(m): errors.append(m)

# rules: markers balanced, index covers rules
for f in ("docs/agent/OPERATING_MODEL.md", "docs/agent/ADVANCED.md"):
    t = (root / f).read_text()
    starts = re.findall(r"<!-- RULE:(R-[A-Z-]+):START -->", t)
    ends = re.findall(r"<!-- RULE:(R-[A-Z-]+):END -->", t)
    if starts != ends: err(f"{f}: START/END markers differ")
    if len(set(starts)) != len(starts): err(f"{f}: duplicate rule IDs")
    idx = re.search(r"<!-- RULE:R-INDEX:START -->(.*?)<!-- RULE:R-INDEX:END -->", t, re.S)
    table = idx.group(1) if idx else re.search(r"\| Rule ID.*?\n\n", t, re.S).group(0)
    indexed = set(re.findall(r"\| `(R-[A-Z-]+)` \|", table))
    rules = set(starts) - {"R-INDEX"}
    if f.endswith("ADVANCED.md"): indexed -= {"R-TRON"}  # pointer row of the tron module (rule lives in TRON.md)
    if f.endswith("OPERATING_MODEL.md"):  # pointer row: R-XL lives in its own file, loaded only for size-XL
        if "R-XL" not in indexed: err(f"{f}: index row for R-XL missing")
        indexed -= {"R-XL"}
    if indexed != rules: err(f"{f}: index mismatch: {sorted(indexed ^ rules)}")

if re.findall(r"<!-- RULE:R-XL:(START|END) -->", (root / "docs/agent/XL.md").read_text()) != ["START", "END"]: err("XL.md: R-XL markers missing")

# shell scripts parse
for s in list((root / "scripts").glob("*.sh")) + [root / "scripts/githooks/pre-commit", root / "scripts/githooks/pre-push", root / "scripts/githooks/commit-msg", root / ".github/bump-version.sh"]:
    if subprocess.run(["bash", "-n", str(s)]).returncode: err(f"{s.name}: bash syntax error")

for s in (root / "scripts").glob("*.py"):
    if subprocess.run([sys.executable, "-m", "py_compile", str(s)]).returncode: err(f"{s.name}: python syntax error")

# JSON
for j in (root / ".claude/settings.json",):
    try: json.loads(j.read_text())
    except Exception as e: err(f"{j.name}: {e}")

# skills/agents frontmatter
for d in (root / ".claude/skills").iterdir():
    m = re.match(r"---\nname: (.+)\ndescription: .+\n---", (d / "SKILL.md").read_text())
    if not m or m.group(1) != d.name: err(f"skill {d.name}: bad frontmatter/name")
for a in (root / ".claude/agents").glob("*.md"):
    if not re.match(r"---\n(?:.*\n)*?name: " + a.stem, a.read_text()): err(f"agent {a.name}: bad frontmatter/name")

# version consistency
v = re.search(r"^version: (\S+)", (root / "STEM_VERSION").read_text(), re.M).group(1)
for f in ("README.md", "README.de.md", "START_HERE.md", "STARTE_HIER.md"):
    if f"**Version {v}**" not in (root / f).read_text(): err(f"{f}: version != {v}")
if not re.search(r"^## " + re.escape(v) + r"$", (root / "CHANGELOG.md").read_text(), re.M): err(f"CHANGELOG.md: no entry for {v}")

# SETUP.md exists and the hidden paths it checks are really in STEM
if not (root / "SETUP.md").exists(): err("SETUP.md missing")
else:  # step 8: the setup commit comes after every final change, so the starting state is fully committed
    s8 = re.search(r"^## 8\..*?(?=^## )", (root / "SETUP.md").read_text(), re.S | re.M)
    s8 = s8.group(0) if s8 else ""
    pos = lambda p: s8.find(p) if p in s8 else -1
    commit = pos('Commit "Set up agentic harness"')
    for p in ("`Model:` line", "to `DONE`", "delete `SETUP.md`"):
        if pos(p) < 0 or commit < 0 or pos(p) > commit: err(f"SETUP.md step 8: '{p}' must come before the setup commit")
for f in ("docs/agent/EXPERIMENTS.md", "docs/agent/NEXT_RETRO.md"):
    if not (root / f).exists(): err(f"{f} missing")
for pth in (".claude/skills", ".claude/settings.json", ".github", ".gitignore", "scripts/githooks/pre-commit", "scripts/githooks/commit-msg"):
    if not (root / pth).exists(): err(f"{pth} missing (SETUP.md step 0 expects it)")

# Codex skill path: link to the Claude skills (one source for skill text); symlink or git's text-file fallback
for rel in (".agents/skills", ".deutschlandgpt/skills"):  # Codex, DeutschlandGPT Code
    link = root / rel
    ok_link = link.is_symlink() and link.resolve() == (root / ".claude/skills").resolve()
    ok_fallback = link.is_file() and link.read_text().strip() == "../.claude/skills"  # git on Windows without symlink support writes the target as text
    if not (ok_link or ok_fallback): err(f"{rel} must be a symlink to ../.claude/skills")
# DeutschlandGPT Code adapter: read every turn, so it stays a pointer to AGENTS.md
dg = root / "dgpt.md"
if not dg.exists() or "`AGENTS.md`" not in dg.read_text() or len(dg.read_bytes()) > 1536: err("dgpt.md must exist, point to AGENTS.md and stay under 1.5 KB")

# AGENTS.md is loaded in every session: keep it within budget; settings deny secrets
if len((root / "AGENTS.md").read_bytes()) > 7680: err("AGENTS.md exceeds the 7.5 KB budget (move rules to OPERATING_MODEL.md)")
# the template ships no project state: a new project would read it as its own (a stale handoff was printed at session start)
for rel in ("docs/agent/HANDOFF.md", "backlog"):
    if (root / rel).exists(): err(f"{rel} must not exist in the STEM template (project state)")
tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True).stdout.split("\0")
for rel in tracked:
    if not rel or rel.startswith(".github/tests/") or not (root / rel).is_file(): continue
    try: body = (root / rel).read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError): continue
    if re.search(r"/Users/[A-Za-z0-9._-]+/", body): err(f"{rel}: absolute home path (machine-specific text in the template)")
st = json.loads((root / ".claude/settings.json").read_text())
if "Read(./.env)" not in st.get("permissions", {}).get("deny", []): err("settings.json: deny rule for .env missing")
for rule in ("Bash(git reset --hard:*)", "Bash(git clean *-f*)", "Bash(git commit *--no-verify*)", "Bash(git push *--no-verify*)"):
    if rule not in st.get("permissions", {}).get("deny", []): err(f"settings.json: deny rule {rule} missing")

# every skill says when to use it on its description line: session start prints that sentence outside Claude Code
for d in (root / ".claude/skills").iterdir():
    if d.is_dir() and not re.search(r"^description: .*Use (when|for|before|after) ", (d / "SKILL.md").read_text(), re.M): err(f"skill {d.name}: description needs a sentence 'Use when|for|before|after ...'")

# Tron mode module (module.py): when on, all its files ship together and the rule file carries its markers (TASK-352)
_idx = (root / "docs/agent/modules/INDEX.md").read_text() if (root / "docs/agent/modules/INDEX.md").exists() else ""
if "- tron: on - " in _idx:
    for rel in ("scripts/tron.py", ".claude/agents/evaluator.md", ".claude/agents/doctor.md", ".claude/agents/retro-analyst.md", ".claude/skills/tron/SKILL.md", "docs/agent/DECISION_FRAME.md", "docs/agent/INVARIANTS.md", "docs/agent/PRECEDENTS.md", ".claude/agents/planner.md", "docs/agent/TRON.md"):
        if not (root / rel).is_file(): err(f"Tron mode file missing: {rel}")
    if "<!-- RULE:R-TRON:START -->" not in (root / "docs/agent/TRON.md").read_text(): err("TRON.md: R-TRON rule missing")
    if len((root / ".claude/skills/tron/SKILL.md").read_text().splitlines()) >= 60: err("tron skill must stay under 60 lines")

# README inventories list exactly the shipped skills and agents
shipped = {"skills": {d.name for d in (root / ".claude/skills").glob("*") if d.is_dir()},
           "agents": {a.stem for a in (root / ".claude/agents").glob("*.md")}}
for _m in (root / "docs/agent/modules").glob("*/files/.claude"):  # archived (off) modules stay listed
    shipped["skills"] |= {d.name for d in (_m / "skills").glob("*") if d.is_dir()}
    shipped["agents"] |= {a.stem for a in (_m / "agents").glob("*.md")}
for f in ("README.md", "README.de.md"):
    t = (root / f).read_text()
    for kind, names in shipped.items():
        row = re.search(r"^\| `\.claude/" + kind + r"/` \|(.*)$", t, re.M)
        listed = set(re.findall(r"`([a-z0-9-]+)`", row.group(1))) if row else set()
        if listed != names: err(f"{f}: .claude/{kind}/ row differs from shipped files: {sorted(listed ^ names)}")

# retired names (.github/retired-names.py): a rename leaves no old references behind
rn = subprocess.run([sys.executable, str(root / ".github/retired-names.py"), str(root)], capture_output=True, text=True)
if rn.returncode: err(rn.stdout.strip())

# no task ID of STEM's own backlog in texts a project reads (.github/task-ids.py, TASK-623)
ti = subprocess.run([sys.executable, str(root / ".github/task-ids.py"), str(root)], capture_output=True, text=True)
if ti.returncode: err((ti.stdout or ti.stderr).strip())

# no active file points at an archived (off) module file (.github/module-pointers.py, TASK-356)
mp = subprocess.run([sys.executable, str(root / ".github/module-pointers.py"), str(root)], capture_output=True, text=True)
if mp.returncode: err(mp.stdout.strip())

# hook wiring: agent config files and docs/agent/HOOKS.md come from scripts/hooks/manifest.json (TASK-232)
hs = subprocess.run([sys.executable, str(root / "scripts/hooks-sync.py"), "--check", "--root", str(root)], capture_output=True, text=True)
if hs.returncode: err(hs.stdout.strip() or "hooks-sync --check failed")

# every rule is named outside the rule files (.github/rule-reach.py, TASK-210)
rr = subprocess.run([sys.executable, str(root / ".github/rule-reach.py"), str(root)], capture_output=True, text=True)
if rr.returncode: err(rr.stdout.strip())

# Affected fixture suites run in parallel shards.
import os
sys.path.insert(0, str(root / ".github"))
import check_select


def changed_files(base):
    """Working-tree paths differing from the comparison base, plus untracked paths."""
    git = ["git", "-C", str(root)]
    rev = subprocess.run(git + ["rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}"],
                         capture_output=True, text=True)
    if rev.returncode:
        err(f"Cannot resolve comparison base {base!r}. Fetch the base commit or set STEM_CHECK_BASE to an available commit.")
        return None

    out = []
    # Treat a rename as deletion plus addition so both paths select their consumers.
    for cmd in (["diff", "--no-renames", "--name-only", "-z", rev.stdout.strip(), "--"],
                ["ls-files", "-z", "--others", "--exclude-standard"]):
        result = subprocess.run(git + cmd, capture_output=True)
        if result.returncode:
            err(f"Cannot read changed paths against comparison base {base!r}: "
                f"{os.fsdecode(result.stderr).strip() or 'Git command failed'}")
            return None
        out.extend(os.fsdecode(path) for path in result.stdout.split(b"\0") if path)
    return out


full = os.environ.get("STEM_CHECK_ALL") == "1"
base = os.environ.get("STEM_CHECK_BASE", "origin/main")
changed = [] if full else changed_files(base)
selected, narrowed = set(), {}
if changed is not None:
    selected = set(check_select.ALL) if full else check_select.select(changed)
    if "- tron: on - " not in _idx:
        selected.discard("test_tron.py")
    if "- xl-chain: on - " not in _idx:
        selected.discard("test_xl_chain.py")
    mode = "full" if full else "scoped"
    # TASK-643: a scoped run narrows each file to the affected test classes where that is safe.
    narrowed = {} if full else {t: check_select.classes(root, t, changed, base) for t in selected}
    print(f"stem-check: {mode} run, fixture tests: " + (", ".join(
        t + (f" (classes: {', '.join(sorted(narrowed[t]))})" if narrowed.get(t) else "") for t in sorted(selected)) or "none"))

SHARDS = (("test_scripts.py", 6), ("test_retro_run.py", 1), ("test_tron.py", 6), ("test_xl_chain.py", 4))
jobs = {}
for fname, n in SHARDS:
    if fname not in selected:
        continue
    jobs[fname] = []
    for i in range(n):
        env = dict(check_select.strict_git_env(os.environ), STEM_TEST_SHARD=f"{i}/{n}")  # TASK-386
        env.pop("STEM_TEST_CLASSES", None)
        if narrowed.get(fname):
            env["STEM_TEST_CLASSES"] = ",".join(sorted(narrowed[fname]))
        jobs[fname].append(subprocess.Popen(
            [sys.executable, str(root / ".github/tests" / fname)], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))

for fname, shards in jobs.items():
    stats = []
    for proc in shards:
        stdout, stderr = proc.communicate()
        if proc.returncode:
            err(f"{fname} failed:\n" + "\n".join(stderr.strip().splitlines()[-15:]))
        match = re.search(r"^STEM_TEST_SHARD_RESULT (\d+) (\d+) (\d+)$", stdout, re.M)
        if match:
            stats.append(tuple(map(int, match.groups())))
        elif not proc.returncode:
            err(f"{fname} exited without reporting its shard result")
    if stats:
        count = sum(count for count, _, _ in stats)
        elapsed = (max(end for _, _, end in stats) - min(start for _, start, _ in stats)) / 1_000_000_000
        print(f"Tests: {count} in {elapsed:.2f}s ({fname})")

print("\n".join(errors) if errors else f"stem-check OK (version {v})")
sys.exit(1 if errors else 0)
