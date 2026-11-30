#!/usr/bin/env python3
"""TASK-484: the one source of the three status names STEM scripts depend on (default To Do / In Progress / Done).
A project with other names (e.g. translated ones) configures them; no STEM script needs a local edit (R-INSTRUCTIONS: one source).
Resolution, first hit wins per role:
  1. env STEM_STATUS_TODO / STEM_STATUS_ACTIVE / STEM_STATUS_DONE
  2. scripts/local/status.conf (project-owned, lines 'todo=...', 'active=...', 'done=...'; '#' comments)
  3. backlog/config.yml 'statuses': first = todo, second = active (when 3+ statuses; with 2 the active role is the todo status), last = done
  4. the defaults To Do / In Progress / Done
Use from Python: sys.path.insert(0, <scripts>/lib); import stem_status; st = stem_status.load()  (st.todo, st.active, st.done)
Use from shell:  python3 scripts/lib/stem_status.py --shell   prints ST_TODO=... ST_ACTIVE=... ST_DONE=... (sourced by scripts/lib/status.sh)"""
import os, re, shlex, sys
from collections import namedtuple
from pathlib import Path

Statuses = namedtuple("Statuses", "todo active done")
DEFAULTS = Statuses("To Do", "In Progress", "Done")


def _unq(s):
    return s.strip().strip("'\"").strip()


def _config_statuses(root):
    p = Path(root) / "backlog" / "config.yml"
    try:
        text = p.read_text(errors="replace")
    except OSError:
        return []
    text = re.sub(r"[ \t]+#.*$", "", text, flags=re.M)   # inline comments (a status name with ' #' must be quoted in the file anyway)
    m = re.search(r"^statuses:[ \t]*\[(.*)\][ \t]*$", text, re.M)
    if m:
        return [_unq(x) for x in m.group(1).split(",") if _unq(x)]
    m = re.search(r"^statuses:[ \t]*\n((?:[ \t]+-[ \t]*.*\n?)+)", text, re.M)
    return [_unq(re.sub(r"^[ \t]*-", "", l)) for l in m.group(1).splitlines() if _unq(re.sub(r"^[ \t]*-", "", l))] if m else []


def _conf_file(root):
    out = {}
    try:
        lines = (Path(root) / "scripts" / "local" / "status.conf").read_text(errors="replace").splitlines()
    except OSError:
        return out
    for l in lines:
        l = l.split("#", 1)[0].strip()
        if "=" in l:
            k, v = l.split("=", 1)
            if k.strip() in ("todo", "active", "done") and _unq(v):
                out[k.strip()] = _unq(v)
    return out


def load(root=None):
    root = Path(root) if root else Path(__file__).resolve().parents[2]
    cfg = _config_statuses(root)
    from_cfg = {}
    if cfg:
        from_cfg = {"todo": cfg[0], "done": cfg[-1] if len(cfg) > 1 else DEFAULTS.done, "active": cfg[1] if len(cfg) > 2 else cfg[0]}
    conf = _conf_file(root)
    vals = {}
    for role in ("todo", "active", "done"):
        vals[role] = _unq(os.environ.get("STEM_STATUS_" + role.upper(), "")) or conf.get(role) or from_cfg.get(role) or getattr(DEFAULTS, role)
    return Statuses(**vals)


def ere(name):
    """NAME escaped for a POSIX extended regex (git -G, grep -E): only the special characters, so no stray backslashes."""
    return re.sub(r"([][\\.*^$(){}?+|/])", r"\\\1", name)


def line_re(name):
    """Compiled regex (re.M) for a task file's 'status:' line holding NAME (quotes tolerated)."""
    return re.compile(r"^status: [\"']?" + re.escape(name) + r"[\"']?[ \t]*$", re.M)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--shell"]
    st = load(args[0] if args else None)
    if "--shell" in sys.argv[1:]:
        print(f"ST_TODO={shlex.quote(st.todo)} ST_ACTIVE={shlex.quote(st.active)} ST_DONE={shlex.quote(st.done)}")
    else:
        print(f"todo={st.todo}\nactive={st.active}\ndone={st.done}")
