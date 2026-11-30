"""Maps changed files to the fixture test files stem-check must run (TASK-374). Imported by stem-check.py.
select(changed) returns the fixture files affected by the listed paths."""
import fnmatch, os, tempfile

ALL = ("test_scripts.py", "test_retro_run.py", "test_tron.py")
TRON = ("scripts/tron.py", "scripts/session-start.sh", "scripts/githooks/pre-commit", "scripts/githooks/commit-msg",
        ".github/tests/test_tron.py", ".claude/agents/", ".claude/skills/tron/",
        "docs/agent/DECISION_FRAME.md", "docs/agent/INVARIANTS.md", "docs/agent/PRECEDENTS.md", "docs/agent/TRON.md")
RETRO = ("scripts/retro-run.py", ".github/tests/test_retro_run.py", "docs/agent/retro-topics",
         "docs/agent/retro-steps.json", ".claude/skills/retro/", ".claude/skills/stem-update/SKILL.md")
SCRIPTS = ("scripts/", ".github/tests/test_scripts.py", ".github/rule-reach.py", ".github/retired-names.py", ".github/module-pointers.py", ".github/bump-version.sh",
           ".claude/settings.json", ".claude/hooks/", "docs/agent/modules/", "docs/agent/stem-config.json", "docs/agent/model-classes.json", "docker/")
EVERYTHING = (".github/stem-check.py", ".github/check_select.py", ".github/tests/shard.py", ".github/workflows/")


def select(changed):
    tests = set()
    for f in changed:
        if f.startswith(EVERYTHING): return set(ALL)
        if f.startswith(TRON): tests.add("test_tron.py")
        if f.startswith(RETRO): tests.add("test_retro_run.py")
        if f.startswith(SCRIPTS): tests.add("test_scripts.py")
        if fnmatch.fnmatch(f, ".claude/skills/*/SKILL.md") and not f.startswith(".claude/skills/tron/"): tests.add("test_scripts.py")
    return tests


def strict_git_env(env):
    """TASK-386: env for test shards where git never guesses an identity (CI has none, macOS auto-detects one):
    a raw commit without user.name/email or GIT_AUTHOR_*/GIT_COMMITTER_* fails locally as it does in CI."""
    cfg = os.path.join(tempfile.mkdtemp(prefix="stem-gitcfg-"), "gitconfig")
    with open(cfg, "w") as f:
        f.write("[user]\n\tuseConfigOnly = true\n")
    return dict(env, GIT_CONFIG_GLOBAL=cfg, GIT_CONFIG_NOSYSTEM="1")
