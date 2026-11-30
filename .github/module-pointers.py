#!/usr/bin/env python3
"""STEM self-check part (run by stem-check.py or directly: python3 .github/module-pointers.py [ROOT]); also usable in a project.
Fails with a file:line list when an active file still points at a module that is archived (off): a reference row
from the module's `refs` that module.py should have removed, or a path of an archived module file named in
AGENTS.md, CLAUDE.md, docs/agent/ADVANCED.md (prose in rules may name an optional agent). Catches stale rows left by a plain copy
update (R-TRON row stayed in ADVANCED.md, TASK-356). User docs (README, SETUP, CHANGELOG) may name modules."""
import pathlib, re, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import module  # noqa: E402

SCAN_POINTERS = ("AGENTS.md", "CLAUDE.md", "docs/agent/ADVANCED.md")  # index files: a path there is a pointer, not prose
SCAN_ROWS = ("docs/agent", ".claude")  # reference rows are exact-line matches, safe everywhere


def scan_files(root):
    seen = set()
    for p in _scan(root):
        if p not in seen:
            seen.add(p)
            yield p


def _scan(root):
    for f in SCAN_POINTERS:
        if (root / f).is_file():
            yield root / f
    for d in SCAN_ROWS:
        for p in sorted((root / d).rglob("*")):
            rel = p.relative_to(root).as_posix()
            if p.is_file() and not p.is_symlink() and not rel.startswith("docs/agent/modules/") and "__pycache__" not in rel:
                yield p


def hits(root):
    mods = module.Mods(root)
    off = []
    for mf in sorted(mods.dir.glob("*/MODULE.md")):
        man = module.parse(mf.read_text())
        if mods.actual(man) == "off":  # no file active: the module is archived (or never had)
            off.append(man)
    out = []
    for p in scan_files(root):
        rel = p.relative_to(root).as_posix()
        try:
            lines = p.read_text().splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        for man in off:
            refs = {r["line"]: r["file"] for r in man.get("refs", [])}
            for i, line in enumerate(lines, 1):
                if refs.get(line) == rel:
                    out.append(f"{rel}:{i}: reference row of off module {man['name']} (run module.py disable {man['name']})")
                    continue
                for f in man["files"] if rel in SCAN_POINTERS else []:
                    if f"`{f}`" in line or f"]({f})" in line:
                        out.append(f"{rel}:{i}: points to archived {man['name']} file {f}")
    return out


if __name__ == "__main__":
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
    found = hits(root)
    print("\n".join(["pointers to archived module files:"] + found) if found else "module pointers: none")
    sys.exit(1 if found else 0)
