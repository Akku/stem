#!/usr/bin/env python3
"""Per-file classifier for the stem-update skill (TASK-564): three-way compare, module aware, optional apply.

  scripts/stem-update-classify.py --theirs DIR [--base DIR] [--project DIR] [--apply] [--table] [--json]

  --theirs DIR      clone (or checkout) of the newest STEM release tag ("theirs")
  --base DIR      checkout of the project's current STEM version ("base"); without it nothing can be told apart from a local change
  --project DIR  the project (default: the folder above scripts/)
  --apply        write the safe classes (CLEAN, NEW, TAKE-THEIRS, MERGED, ARCHIVE); CONFLICT, KEEP and REMOVED are never touched
  --table        print every file (default: counts plus the lines that need a look)
  --json         the full table as JSON

Classes: SAME, CLEAN (project never changed it: copy), MERGED (three-way merge is clean), ADOPTED (conflict only where the project's added words are already in the new version: theirs taken, listed for a look), CONFLICT (markers; by hand),
TAKE-THEIRS (the project's change is already in the new version: copy), KEEP (only the project changed it), NEW, REMOVED
(in the old version, gone in the new one: list, delete only after the user's yes), GENERATED (written by hooks-sync.py, never
copied), SYMLINK (recreate), ARCHIVE (file of a module that is off or new: refresh docs/agent/modules/<name>/files/..., never the
active place), SKIPPED-ADAPTER (an instruction file the project does not have). Mixed and project-owned files are listed once
as MIXED so nobody copies them. After --apply run: python3 scripts/module.py disable <name> for every off module, then
python3 scripts/hooks-sync.py. Stdlib only; every module file list comes from the new version's MODULE.md."""
import argparse, collections, json, pathlib, re, shutil, subprocess, sys, tempfile

OWNED_DIRS = ("scripts/", ".claude/skills/", ".claude/agents/", "docs/agent/stacks/")
OWNED_FILES = {"docs/agent/OPERATING_MODEL.md", "docs/agent/ADVANCED.md", "docs/agent/XL.md", "docs/agent/XL_CHAIN.md", "docs/agent/AC_PROFILES.md", "docs/agent/CODEX.md",
               "docs/agent/PORT_CHECK.md", "docs/agent/PROBES.md", "docs/agent/AGENT_NOTICES.md", "docs/agent/retro-steps.json", "docs/agent/retro-topics.json",
               "docs/agent/RETRO_TOPICS.md", "docs/agent/model-classes.json", "docs/agent/DGPT-COWORK.md", "dgpt.md", ".deutschlandgpt/settings.json", ".gitattributes"}
MIXED = {"AGENTS.md", "CLAUDE.md", ".claude/settings.json", ".gitignore"}
GENERATED = {"docs/agent/HOOKS.md", ".codex/hooks.json", "dgpt.md", ".deutschlandgpt/settings.json"}
SYMLINKS = {".agents/skills", ".deutschlandgpt/skills"}
ADAPTERS = {"dgpt.md": "dgpt.md", ".deutschlandgpt/settings.json": "dgpt.md"}  # opt-in instruction files: a project without one skipped that adapter (TASK-565)
PROJECT_OWNED_UNDER_SCRIPTS = ("scripts/local/",)


def owned(rel):
    if rel.startswith(PROJECT_OWNED_UNDER_SCRIPTS) or "__pycache__" in rel or rel.endswith(".pyc") or rel.endswith(".DS_Store"): return False
    return rel in OWNED_FILES or rel.startswith(OWNED_DIRS)


def walk(root):
    out = {}
    if not root: return out
    for p in pathlib.Path(root).rglob("*"):
        if p.is_symlink() or not p.is_file(): continue
        rel = p.relative_to(root).as_posix()
        m = re.match(r"docs/agent/modules/[\w-]+/files/(.+)$", rel)
        if m: rel = m.group(1)  # a version that ships a module off: its archived file counts as the target path
        if owned(rel) or rel.startswith("docs/agent/modules/"): out[rel] = p
    return out


def read(p): return p.read_bytes() if p and p.exists() else None


def parse_module(text):
    """name and files of a MODULE.md (only the two fields this tool needs)."""
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    name, files, key = None, [], None
    for raw in (m.group(1) if m else "").split("\n"):
        if raw.startswith("  - ") and key == "files": files.append(raw[4:].strip().strip('"'))
        elif not raw.startswith(" "):
            kv = re.match(r"(\w+):\s*(.*)$", raw); key = kv.group(1) if kv else None
            if key == "name": name = kv.group(2).strip('"')
    return name, files


def module_status(project):
    idx = project / "docs/agent/modules/INDEX.md"
    st = {}
    for ln in idx.read_text().splitlines() if idx.exists() else []:
        m = re.match(r"- ([\w-]+): (on|off) - ", ln)
        if m: st[m.group(1)] = m.group(2)
    return st


def module_map(new):
    """target path -> module name, from the new version's manifests."""
    mp, names = {}, []
    for man in sorted(pathlib.Path(new).glob("docs/agent/modules/*/MODULE.md")):
        name, files = parse_module(man.read_text())
        if not name: continue
        names.append(name)
        for f in files: mp[f] = name
    return mp, names


def merge(mine, base, theirs):
    """(merged bytes, conflicts) by git merge-file."""
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        for n, b in (("mine", mine), ("base", base), ("theirs", theirs)): (d / n).write_bytes(b)
        r = subprocess.run(["git", "merge-file", "-p", str(d / "mine"), str(d / "base"), str(d / "theirs")], capture_output=True)
        return r.stdout, (r.returncode if r.returncode < 128 else 99)


def resolve_adopted(mine, base, theirs):
    """Merge with diff3 markers; a conflict hunk whose project side adds only words the new version's side already has is taken from
    the new version (the project's change was adopted upstream, in its own wording). Returns (bytes, None) or (None, hunks left)."""
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        for n, b in (("mine", mine), ("base", base), ("theirs", theirs)): (d / n).write_bytes(b)
        r = subprocess.run(["git", "merge-file", "-p", "--diff3", str(d / "mine"), str(d / "base"), str(d / "theirs")], capture_output=True)
    try: text = r.stdout.decode()
    except UnicodeDecodeError: return None, 99
    out, left, state, buf = [], 0, 0, {"m": [], "b": [], "t": []}
    for ln in text.splitlines(keepends=True):
        if state == 0 and ln.startswith("<<<<<<< "): state, buf = 1, {"m": [], "b": [], "t": []}
        elif state == 1 and ln.startswith("||||||| "): state = 2
        elif state == 2 and ln.startswith("=======") : state = 3
        elif state == 3 and ln.startswith(">>>>>>> "):
            words = lambda ls: set(re.findall(r"\w+", "".join(ls)))
            if words(buf["m"]) - words(buf["b"]) <= words(buf["t"]): out += buf["t"]
            else: left += 1; out += ["<<<<<<< mine\n"] + buf["m"] + ["=======\n"] + buf["t"] + [">>>>>>> theirs\n"]
            state = 0
        elif state == 0: out.append(ln)
        else: buf[{1: "m", 2: "b", 3: "t"}[state]].append(ln)
    return ("".join(out).encode() if not left else None), left


def adopted(mine, base, theirs):
    """True when every line the project added or changed is already a line of the new version (upstream took the project's change)."""
    try: m, b, t = (x.decode() for x in (mine, base, theirs))
    except UnicodeDecodeError: return False
    added = [l for l in m.splitlines() if l not in set(b.splitlines())]
    return bool(added) and all(l in set(t.splitlines()) for l in added)


def classify(new, old, project):
    """List of dicts: path, class, note, and (for apply) action data."""
    mp, mod_names = module_map(new)
    st = module_status(project)
    nf, of = walk(new), walk(old)
    rows = []
    deviations = set()
    dev = project / "scripts/check-deviations.sh"
    if (project / "scripts/local/deviations.txt").exists() and dev.exists():
        r = subprocess.run(["bash", str(dev), "--files"], cwd=project, capture_output=True, text=True)
        deviations = {l.strip() for l in r.stdout.splitlines() if l.strip()}
    for rel in sorted(set(nf) | set(of)):
        theirs, base = read(nf.get(rel)), read(of.get(rel))
        mod = mp.get(rel)
        if rel.startswith("docs/agent/modules/"):
            parts = rel.split("/")
            mod = parts[3] if len(parts) > 3 else None
            if rel.endswith("/MODULE.md"): pass
            elif rel.endswith("INDEX.md"): rows.append(dict(path=rel, cls="MIXED", note="project's module status")); continue
            else: continue
        if rel in ADAPTERS and not (project / ADAPTERS[rel]).exists():
            rows.append(dict(path=rel, cls="SKIPPED-ADAPTER", note="project has none; hooks-sync leaves it out")); continue
        if rel in GENERATED:
            rows.append(dict(path=rel, cls="GENERATED", note="written by scripts/hooks-sync.py")); continue
        if rel in mp or rel.endswith("/MODULE.md") and mod:
            state = st.get(mod)
            if state == "on" and rel in mp: pass  # active module: classified like any file below
            else:
                dest = pathlib.PurePosixPath("docs/agent/modules", mod, "files", rel).as_posix() if rel in mp else rel
                mine = read(project / dest)
                cls = "SAME" if mine == theirs and theirs is not None else "ARCHIVE"
                if theirs is None: cls = "REMOVED"
                rows.append(dict(path=rel, cls=cls, dest=dest, module=mod, state=state, note=("module %s (%s)" % (mod, state or "new, not in INDEX"))))
                continue
        mine = read(project / rel)
        if theirs is None:
            rows.append(dict(path=rel, cls="REMOVED" if mine is not None else "SAME", note="gone in the new version")); continue
        if mine is None: rows.append(dict(path=rel, cls="NEW", note="")); continue
        if mine == theirs: rows.append(dict(path=rel, cls="SAME", note="")); continue
        if base is None:
            rows.append(dict(path=rel, cls="CONFLICT", note="no old version given: compare by hand" if not old else "new upstream, the project has its own file")); continue
        if mine == base and rel not in deviations: rows.append(dict(path=rel, cls="CLEAN", note="")); continue
        if theirs == base: rows.append(dict(path=rel, cls="KEEP", note="only the project changed it")); continue
        if adopted(mine, base, theirs): rows.append(dict(path=rel, cls="TAKE-THEIRS", note="upstream already has the project's change")); continue
        merged, n = merge(mine, base, theirs)
        dnote = "deviation: merge, never copy; " if rel in deviations else ""
        if n:
            auto, left = resolve_adopted(mine, base, theirs)
            if auto is not None: rows.append(dict(path=rel, cls="ADOPTED", note=dnote + "%d hunk(s): the project's words are all in upstream; theirs taken, look at the diff" % n, merged=auto)); continue
        rows.append(dict(path=rel, cls="MERGED" if n == 0 else "CONFLICT", note=dnote + ("" if n == 0 else "%d conflict(s)" % n), merged=merged if n == 0 else None))
    for rel in sorted(MIXED):
        if not (new / rel).exists(): continue
        if rel == ".gitignore" and (project / rel).exists():  # TASK-570: only ever additive, so a line union needs no hand merge
            merged = union_lines((project / rel).read_bytes(), (new / rel).read_bytes())
            rows.append(dict(path=rel, cls="SAME" if merged == (project / rel).read_bytes() else "MERGED", note="line union: missing STEM lines appended, project lines untouched", merged=merged)); continue
        rows.append(dict(path=rel, cls="MIXED", note="merge by hand; project specifics stay"))
    for rel in sorted(SYMLINKS):
        if (new / rel).is_symlink() or (project / rel).is_symlink() or (project / rel).exists():
            rows.append(dict(path=rel, cls="SYMLINK", note="recreate as a link, never copy files into it"))
    rows.append(dict(path="(modules)", cls="INFO", note="; ".join("%s=%s" % (n, st.get(n, "new")) for n in mod_names)))
    return rows


def union_lines(mine, theirs):
    """TASK-570: append the upstream .gitignore lines the project lacks (a comment line only together with the pattern it heads); never touch project lines."""
    have = {l.strip() for l in mine.decode().splitlines()}
    out, pending = [], []
    for l in theirs.decode().splitlines():
        t = l.strip()
        if t.startswith("#"): pending.append(l); continue
        if t and t not in have: out += pending + [l]; have.add(t)
        pending = []
    text = mine.decode()
    if not out: return mine
    return (text + ("" if text.endswith("\n") or not text else "\n") + "\n".join(out) + "\n").encode()


def apply(rows, new, project):
    done = 0
    for r in rows:
        c, rel = r["cls"], r["path"]
        if c in ("CLEAN", "NEW", "TAKE-THEIRS"): src, dst = new / rel, project / rel
        elif c == "ARCHIVE": src, dst = new / rel, project / r["dest"]
        elif c in ("MERGED", "ADOPTED"): dst = project / rel
        else: continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if c in ("MERGED", "ADOPTED"): dst.write_bytes(r["merged"])
        else: shutil.copy2(src, dst)
        done += 1
    return done


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--theirs", required=True); ap.add_argument("--base")
    ap.add_argument("--project", default=str(pathlib.Path(__file__).resolve().parent.parent))
    ap.add_argument("--apply", action="store_true"); ap.add_argument("--table", action="store_true"); ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    new, project = pathlib.Path(a.theirs), pathlib.Path(a.project)
    rows = classify(new, pathlib.Path(a.base) if a.base else None, project)
    n = apply(rows, new, project) if a.apply else 0
    if a.json:
        print(json.dumps([{k: v for k, v in r.items() if k not in ("merged", "state")} for r in rows], indent=1)); return 0
    cnt = collections.Counter(r["cls"] for r in rows if r["cls"] != "INFO")
    for r in rows:
        if a.table or r["cls"] in ("CONFLICT", "REMOVED", "INFO", "SKIPPED-ADAPTER", "ADOPTED"):
            print("%-14s %s%s" % (r["cls"], r["path"], "  (" + r["note"] + ")" if r["note"] else ""))
    print("classes: " + ", ".join("%s %d" % kv for kv in sorted(cnt.items())) + ("; applied %d file(s)" % n if a.apply else "; nothing written (use --apply)"))
    off = sorted({r["module"] for r in rows if r.get("module") and r.get("state") != "on" and r["cls"] in ("ARCHIVE", "SAME")})  # TASK-569: an active module needs no disable
    if a.apply and off: print("next: python3 scripts/module.py disable <name> for each off or new module (" + ", ".join(off) + "), then python3 scripts/hooks-sync.py")
    return 1 if cnt.get("CONFLICT") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
