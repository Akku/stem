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
    if indexed != rules: err(f"{f}: index mismatch: {sorted(indexed ^ rules)}")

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

# skills listed in AGENTS.md exist
agents = (root / "AGENTS.md").read_text()
for d in (root / ".claude/skills").iterdir():
    if f"`{d.name}`" not in agents: err(f"AGENTS.md does not mention skill {d.name}")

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

# hook wiring: agent config files and docs/agent/HOOKS.md come from scripts/hooks/manifest.json (TASK-232)
hs = subprocess.run([sys.executable, str(root / "scripts/hooks-sync.py"), "--check", "--root", str(root)], capture_output=True, text=True)
if hs.returncode: err(hs.stdout.strip() or "hooks-sync --check failed")

# every rule is named outside the rule files (.github/rule-reach.py, TASK-210)
rr = subprocess.run([sys.executable, str(root / ".github/rule-reach.py"), str(root)], capture_output=True, text=True)
if rr.returncode: err(rr.stdout.strip())

# fixture tests (.github/tests): shards of all test files run in parallel (TASK-308); each shard is one process
import os
sys.path.insert(0, str(root / ".github"))
import check_select
def changed_files():
    """Working-tree paths differing from origin/main plus untracked paths, or None on Git failure."""
    out = []
    # Treat a rename as deletion plus addition so both paths select their consumers.
    for cmd in (["diff", "--no-renames", "--name-only", "-z", "origin/main", "--"],
                ["ls-files", "-z", "--others", "--exclude-standard"]):
        r = subprocess.run(["git", "-C", str(root)] + cmd, capture_output=True)
        if r.returncode: return None
        out.extend(os.fsdecode(path) for path in r.stdout.split(b"\0") if path)
    return out
full = bool(os.environ.get("CI") or os.environ.get("STEM_CHECK_ALL"))
selected = None if full else check_select.select(changed_files())  # None = run everything
if selected is not None: print("stem-check: scoped run, fixture tests: " + (", ".join(sorted(selected)) or "none (text-only change)") + " (CI or STEM_CHECK_ALL=1 runs all)")
SHARDS = (("test_scripts.py", "script fixture tests", 3), ("test_retro_run.py", "retro-run fixture tests", 1), ("test_tron.py", "tron fixture tests", 4))
jobs = []
for fname, label, n in SHARDS:
    if (selected is not None and fname not in selected) or (fname == "test_tron.py" and "- tron: on - " not in _idx): continue
    for i in range(n):
        env = dict(os.environ, STEM_TEST_SHARD=f"{i}/{n}")
        jobs.append((label, subprocess.Popen([sys.executable, str(root / ".github/tests" / fname)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)))
for label, proc in jobs:
    se = proc.communicate()[1]
    if proc.returncode: err(f"{label} failed:\n" + "\n".join(se.strip().splitlines()[-15:]))

print("\n".join(errors) if errors else f"stem-check OK (version {v})")
sys.exit(1 if errors else 0)
