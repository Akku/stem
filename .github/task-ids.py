#!/usr/bin/env python3
"""STEM self-check part (STEM maintenance only; run by stem-check.py or directly: python3 .github/task-ids.py [ROOT]).
Fails with a file:line list when text a STEM project reads names a task of STEM's own backlog, which that project cannot open.
Checked: instruction files (Markdown and JSON) and texts scripts print. Free to name IDs: CHANGELOG.md, READMEs, tests, comments, docstrings.
Examples use a one-digit ID (TASK-7) or a placeholder (TASK-<n>).
Catch metric: a new ID in these files. Expires 2027-06-30 without a catch (R-LEARNING)."""
import ast, pathlib, re, sys

ID = re.compile(r"\bTASK-\d{2,}(?:\.\d+)?")
SKIP = ("CHANGELOG.md", "README", ".github/", "backlog/", ".git/", ".agent-logs/", "node_modules/")
SHELL_COMMENT = re.compile(r"(?:^|\s)#.*")


def texts(p, rel):
    """(line number, text) pairs a user or agent gets to read."""
    if p.suffix == ".md" or (p.suffix == ".json" and rel.startswith(("docs/", "scripts/", ".claude/", ".codex/"))):
        yield from enumerate(p.read_text().splitlines(), 1)
    elif rel.startswith(("scripts/", ".claude/")) and p.suffix == ".py":
        tree = ast.parse(p.read_text())
        docs = {id(n.body[0].value) for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body and isinstance(n.body[0], ast.Expr)}
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs: yield n.lineno, n.value
    elif rel.startswith("scripts/") and (p.suffix == ".sh" or "githooks/" in rel):
        for i, line in enumerate(p.read_text().splitlines(), 1): yield i, SHELL_COMMENT.sub("", line)


def hits(root):
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if rel.startswith(SKIP) or not p.is_file() or p.is_symlink(): continue
        try: found = [(i, m) for i, t in texts(p, rel) for m in ID.findall(t)]
        except (UnicodeDecodeError, SyntaxError): continue
        out += [f"{rel}:{i}: {m}" for i, m in found]
    return out


if __name__ == "__main__":
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
    found = hits(root)
    print("\n".join(["task IDs of STEM's own backlog in texts for projects (state the reason instead):"] + found) if found else "task IDs in texts for projects: none")
    sys.exit(1 if found else 0)
