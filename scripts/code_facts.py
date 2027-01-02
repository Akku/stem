#!/usr/bin/env python3
"""Counts a project's own code and finds its linters, module map and README age, for the linter and documentation signals of retro-topics.py.
Usage: scripts/code_facts.py [--root DIR]   (read-only, prints JSON)
Own code = files tracked by git with a code extension, without: vendored folders (SKIP_DIRS), minified and generated files, files marked
linguist-vendored or linguist-generated in .gitattributes, dot folders, docs/agent/, STEM's own scripts (STEM_SCRIPTS) and the paths in the
fact `ignore_code`. Facts are the answers stored by `retro-topics.py --set NAME=VALUE` (FACTS below lists them)."""
import argparse, datetime as dt, json, os, pathlib, re, subprocess

FACTS = {"external_readers": "yes or no: do people outside the project team read its README or docs?",
         "module_map": "path of the module map when it is not found by name",
         "linter": "languages covered by a linter this script does not find, comma-separated (e.g. py,js), or all",
         "ignore_code": "path prefixes that are not own code, comma-separated"}
LANG = {"py": "py", "sh": "sh", "bash": "sh", "zsh": "sh", "js": "js", "mjs": "js", "cjs": "js", "jsx": "js", "ts": "js", "tsx": "js", "mts": "js", "cts": "js",
        "vue": "js", "svelte": "js", "php": "php", "rb": "rb", "go": "go", "rs": "rs", "java": "java", "kt": "kt", "swift": "swift", "cs": "cs",
        "c": "c", "h": "c", "cc": "c", "cpp": "c", "hpp": "c"}
SKIP_DIRS = {"vendor", "vendors", "vendored", "node_modules", "bower_components", "third_party", "third-party", "upstream", "external", "dist", "build", "out",
             "coverage", "generated", "__generated__", "__pycache__", "venv", "site-packages", "Pods"}
GENERATED = re.compile(r"\.min\.|\.bundle\.|[.-]generated\.|\.gen\.|_pb2\.py$|\.pb\.go$|\.d\.ts$")
GENERATED_HEAD = re.compile(rb"@generated\b|generated\b[^\n]{0,80}\bdo not edit", re.I)
# File names STEM installs under scripts/ (a test keeps the list complete); other files there are the project's own.
STEM_SCRIPTS = frozenset("""agent-logs.py check-backlog-done.py check-backlog.sh check-deviations.sh code_facts.py context-check.py context-report.py deny-guard.py dependencies
dependency-check.sh dependency-updates.py detach-reminder.py done-since.sh done_since.py handoff-leftovers.py hooklib.py
hooks-sync.py large-read-warn.py memory-report.py metrics-explorer.html metrics-explorer.py module.py probe.py promote-check.sh proof-block.py
reject-stats.py retro-meta-split.py retro-metrics.sh retro-multi-ids.py retro-run.py retro-task-metrics.py retro-topics.py review-lite.py run.sh run_stats.py
sandbox.sh session-start.sh start-context.py stem-update-classify.py task-links.py task_derived.py transcripts.py tron.py user-waits.py wait-check.py xl-chain.sh xl-watch.py""".split())
STEM_DIRS = ("scripts/hooks/", "scripts/githooks/", "scripts/lib/")

# language -> file name patterns of a linter configuration, anywhere in the project's own files
CONFIGS = {"js": r"\.?eslint(rc(\.\w+)?|\.config\.\w+)|biome\.jsonc?|\.?oxlintrc\.json|tslint\.json|\.jshintrc", "py": r"\.?ruff\.toml|\.?pylintrc|\.flake8",
           "php": r"\.?phpcs[\w.-]*\.xml(\.dist)?|phpstan[\w.-]*\.neon(\.dist)?|psalm\.xml(\.dist)?|\.php-cs-fixer(\.dist)?\.php", "sh": r"\.?shellcheckrc",
           "go": r"\.golangci\.(ya?ml|toml|json)", "rb": r"\.rubocop\.yml", "swift": r"\.swiftlint\.yml", "rs": r"\.?clippy\.toml", "kt": r"detekt\.yml",
           "java": r"checkstyle\.xml", "c": r"\.clang-tidy", "cs": r"\.globalconfig"}
# language -> a linter named in a file that runs tools (RUNNERS) or in a shared configuration file
COMMANDS = {"js": r"eslint|biome|oxlint|jshint", "py": r"ruff|pylint|flake8", "php": r"phpcs|phpstan|psalm|php-cs-fixer|php_codesniffer", "sh": r"shellcheck",
            "go": r"golangci-lint|staticcheck", "rb": r"rubocop", "swift": r"swiftlint", "rs": r"clippy", "kt": r"ktlint|detekt", "java": r"checkstyle", "c": r"clang-tidy|cppcheck"}
DIRECTIVES = re.compile(r"(eslint|oxlint|jshint|shellcheck|phpcs|php-cs-fixer|golangci-lint|rubocop|swiftlint|ktlint|checkstyle|cppcheck)[-:](disable|enable|ignore)\S*"
                        r"|shellcheck (disable|enable|source|shell)=|biome-ignore\S*|@?(phpstan|psalm)-[a-z]\S*|(pylint|ruff|flake8|phpcs|rubocop|swiftlint|staticcheck)\s?:\s?\w\S*")
RUNNERS = re.compile(r"(^|/)(package\.json|composer\.json|pyproject\.toml|setup\.cfg|tox\.ini|\.pre-commit-config\.ya?ml|Makefile|justfile|noxfile\.py|lefthook\.ya?ml)$"
                     r"|^\.github/workflows/|^\.gitlab-ci\.yml$|^scripts/local/|^\.husky/")
MAP_NAME = re.compile(r"^(docs/|docs/agent/|doc/)?(architecture|code[-_]?map|module[-_]?map|modules)\.md$", re.I)
README_NAME = re.compile(r"^readme[\w.-]*$", re.I)
UPKEEP = ("backlog/", "docs/agent/", ".", "scripts/", "AGENTS.md", "CLAUDE.md", "STEM_VERSION")   # changes here say nothing about what a reader sees


def git(root, *args, stdin=None):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", "-c", "log.showSignature=false", *args], cwd=root, capture_output=True, text=True, errors="replace", timeout=30, input=stdin, env=env)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def words(value):
    return [w.strip() for w in str(value or "").split(",") if w.strip()]


def read(path, size=None):
    try:
        with open(path, "rb") as fh:
            return fh.read() if size is None else fh.read(size)
    except OSError:
        return b""


def ignored(path, ignore):
    return any(path == i.rstrip("/") or path.startswith(i.rstrip("/") + "/") for i in ignore)


def is_own(path, ignore):
    """Path rules only; content and .gitattributes are checked in Facts."""
    parts = path.split("/")
    if parts[0] == "scripts" and (path.startswith(STEM_DIRS) or path[8:] in STEM_SCRIPTS):
        return False
    return not (any(p in SKIP_DIRS or p.startswith(".") for p in parts[:-1]) or path.startswith("docs/agent/") or GENERATED.search(parts[-1])
                or ignored(path, ignore))


def lang(path):
    return LANG.get(path.rsplit(".", 1)[-1].lower()) if "." in path else None


class Facts:
    def __init__(self, root, facts=None):
        self.root, self.facts = pathlib.Path(root), facts or {}
        self.ignore = [w[2:] if w.startswith("./") else w for w in words(self.facts.get("ignore_code"))]
        self.files = [f for f in git(root, "ls-files", "-z").split("\0") if f]
        self.code = self._own_code(self.files)
        self.map = self._map()

    def _own_code(self, paths):
        """The own code files among the paths (deleted ones too, as far as path and .gitattributes tell)."""
        code = [f for f in paths if lang(f) and is_own(f, self.ignore)]
        marked = self._marked(code)
        return [f for f in code if f not in marked and not GENERATED_HEAD.search(read(self.root / f, 400))]

    def _marked(self, paths):
        """Files marked vendored or generated in .gitattributes."""
        if not paths:
            return set()
        out = git(self.root, "check-attr", "-z", "--stdin", "linguist-vendored", "linguist-generated", stdin="\0".join(paths) + "\0").split("\0")
        return {out[i] for i in range(0, len(out) - 2, 3) if out[i + 2] in ("set", "true")}

    def by_lang(self):
        n = {}
        for f in self.code:
            n[lang(f)] = n.get(lang(f), 0) + 1
        return n

    def linted(self):
        """Languages for which a linter configuration or a linter call exists."""
        told = words(self.facts.get("linter"))
        if "all" in told:
            return set(LANG.values())
        found, text = set(told), []
        tools = [f for f in self.files if RUNNERS.search(f) or any(re.fullmatch(rx, f.rsplit("/", 1)[-1]) for rx in CONFIGS.values())]
        marked = self._marked(tools)
        for f in tools:
            parts = f.split("/")
            if f in marked or any(p in SKIP_DIRS for p in parts[:-1]) or ignored(f, self.ignore):
                continue
            found |= {k for k, rx in CONFIGS.items() if re.fullmatch(rx, parts[-1])}
            if RUNNERS.search(f):
                text.append(DIRECTIVES.sub("", read(self.root / f).decode(errors="replace")))
        text = "\n".join(text)
        found |= {k for k, rx in COMMANDS.items() if re.search(rf"(?<![\w-])({rx})(?![\w])", text)}
        return found

    def unlinted(self):
        """Own code files per language without a linter."""
        done = self.linted()
        return {k: n for k, n in self.by_lang().items() if k not in done}

    def _map(self):
        told = self.facts.get("module_map")
        if told and (self.root / told).is_file():
            return told
        return next(iter(sorted((f for f in self.files if MAP_NAME.match(f)), key=len)), None)

    def _since(self, paths):
        """Commit that last changed one of the paths."""
        return git(self.root, "log", "-1", "--format=%H", "--", *paths).strip()

    def map_drift(self):
        """Own code files added, deleted or renamed since the module map last changed (0 without a committed map)."""
        at = self._since([self.map]) if self.map else ""
        names = git(self.root, "log", "--relative", "--diff-filter=ADR", "--name-only", "-z", "--format=", f"{at}..HEAD").replace("\n", "\0").split("\0") if at else []
        return len(self._own_code(sorted({f for f in names if f})))

    def readmes(self):
        return [f for f in self.files if "/" not in f and README_NAME.match(f)]

    def readme_age(self, now):
        """(days since a README last changed, commits since then that changed more than tasks, rules and scripts); None without a README."""
        at = self._since(self.readmes()) if self.readmes() else ""
        if not at:
            return None
        try:
            days = (now - dt.date.fromisoformat(git(self.root, "log", "-1", "--format=%cs", at).strip())).days
        except ValueError:
            return None
        log = git(self.root, "log", "--relative", "--name-only", "-z", "--format=%x01", f"{at}..HEAD").split("\x01")
        return days, sum(1 for c in log if any(f and not f.startswith(UPKEEP) for f in c.replace("\n", "\0").split("\0")))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parent.parent))
    a = ap.parse_args()
    state = pathlib.Path(a.root) / "docs/agent/retro-topics-state.json"
    try:
        facts = json.loads(state.read_text()).get("facts", {})
    except (OSError, ValueError, AttributeError):
        facts = {}
    f = Facts(a.root, facts)
    print(json.dumps({"own_code": len(f.code), "by_language": f.by_lang(), "linted": sorted(f.linted()), "unlinted": f.unlinted(), "module_map": f.map,
                      "map_drift": f.map_drift(), "readme_days_commits": f.readme_age(dt.date.today()), "facts": facts}))


if __name__ == "__main__":
    main()
