#!/usr/bin/env python3
"""TASK-486: full retro dependency update check. Changes nothing except the declined-versions file.
  dependency-updates.py check               one line per dependency: name installed latest status (update|current|declined|unknown)
  dependency-updates.py changelog NAME      release notes of the latest version of NAME (the agent reads them before proposing update or skip)
  dependency-updates.py decline NAME VER [reason...]   record a declined version in docs/agent/dependency-decisions.md
Declined versions: one line per dependency and version, 'name version declined DATE reason'. Exactly that version (v1.2, 1.2 and 1.2.0 are one) is never proposed
again; a newer one is. Test hooks: STEM_DEP_INSTALLED / STEM_DEP_LATEST ('name=ver,name=ver') replace the commands (no network);
STEM_DEP_DECISIONS replaces the decisions file path.
Applying an approved update is a separate step (the project's verify command afterwards)."""
import datetime, os, pathlib, re, shlex, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
DECISIONS = pathlib.Path(os.environ.get("STEM_DEP_DECISIONS") or ROOT / "docs/agent/dependency-decisions.md")
VER = re.compile(r"v?\d+\.\d+(?:\.\d+)?")
STABLE = "--paginate -q '.[].name'"  # all tag names; latest() picks the highest stable vX.Y.Z
# The dependency list (one place): name -> (installed-version command, latest-version command, changelog command; {v} = latest version)
DEPS = {
    "backlog.md": ("backlog --version", "npm view backlog.md version",
                   "gh release view v{v} --repo MrLesk/Backlog.md --json body -q .body"),
    "gh": ("gh --version", "gh api repos/cli/cli/releases/latest -q .tag_name",
           "gh release view v{v} --repo cli/cli --json body -q .body"),
    "git": ("git --version", "gh api repos/git/git/tags?per_page=100 " + STABLE,
            "gh api repos/git/git/contents/Documentation/RelNotes/{v}.adoc -H 'Accept: application/vnd.github.raw'"),
    "python3": ("python3 --version", "gh api repos/python/cpython/tags?per_page=100 " + STABLE,
                "echo 'https://docs.python.org/3/whatsnew/ (release notes: https://www.python.org/downloads/release/python-{vc}/)'"),
}


def fire(cmd):  # usage probe (docs/agent/PROBES.md); never fails the caller, silent in tests and Tron runs
    try:
        subprocess.run(shlex.split(cmd), cwd=ROOT, capture_output=True, timeout=10)
    except Exception:
        pass


def run(cmd):
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def version_of(text):
    m = VER.search(text or "")
    return m.group(0) if m else ""


def injected(var):
    v = os.environ.get(var)
    return None if v is None else dict(p.split("=", 1) for p in v.split(",") if "=" in p)


def pins():  # TASK-551: tools pinned in scripts/dependencies -> their installed-version command (the pin file is the source)
    out = {}
    f = ROOT / "scripts/dependencies"
    for line in (f.read_text().splitlines() if f.exists() else []):
        p = line.split("#")[0].split(None, 2)
        if len(p) == 3 and ":" not in p[0]:
            out[p[0]] = p[2].strip()
    return out


def installed_cmd(name):
    return pins().get(name) or DEPS[name][0]


def installed(name):
    inj = injected("STEM_DEP_INSTALLED")
    return (inj.get(name, "") if inj is not None else version_of(run(installed_cmd(name))))


def latest(name):
    inj = injected("STEM_DEP_LATEST")
    if inj is not None:
        return inj.get(name, "")
    out = run(DEPS[name][1])
    tags = [t[1:] for t in out.split() if re.fullmatch(r"v\d+\.\d+\.\d+", t)]  # stable tags only (no rc)
    if tags:
        return max(tags, key=lambda v: tuple(map(int, v.split("."))))
    return version_of(out)


def norm(v):  # TASK-552: 'v1.2', '1.2' and '1.2.0' are the same version
    return ".".join(str(x) for x in (tuple(int(x) for x in v.lstrip("vV").split(".")) + (0, 0))[:3])


def declined():
    out = set()
    if DECISIONS.exists():
        for line in DECISIONS.read_text().splitlines():
            p = line.split()
            if len(p) >= 3 and p[2] == "declined":
                if VER.fullmatch(p[1]):
                    out.add((p[0], norm(p[1])))
    return out


def newer(a, b):
    key = lambda v: tuple(int(x) for x in norm(v).split("."))
    return key(a) > key(b)


def status(name, have, want, dec):
    if not have or not want:
        return "unknown"
    if not newer(want, have):
        return "current"
    return "declined" if (name, norm(want)) in dec else "update"


HEADER = ("# Declined dependency versions (TASK-486). One line per dependency and version: name version declined DATE reason.\n"
          "# A declined version is not proposed again by the full retro; a newer one is.\n")


def ensure_ledger():  # the ledger exists (header only) from the first use on, not only after a first decline
    if not DECISIONS.exists():
        DECISIONS.parent.mkdir(parents=True, exist_ok=True)
        DECISIONS.write_text(HEADER)


def check():
    ensure_ledger()
    fire("python3 scripts/probe.py fire TASK-486#1 --at scripts/dependency-updates.py:check")
    dec = declined()
    for name in DEPS:
        have, want = installed(name), latest(name)
        st = status(name, have, want, dec)
        note = ""
        if st == "unknown":
            what = "latest-version lookup" if not want else "installed-version lookup"
            note = f"  (notice: {what} skipped or failed, offline or no access? not checked)"
        print(f"{name} installed={have or '?'} latest={want or '?'} {st}{note}")
    return 0


def changelog(name):
    if name not in DEPS:
        print(f"unknown dependency {name}", file=sys.stderr)
        return 2
    fire("python3 scripts/probe.py fire TASK-486#2 --at scripts/dependency-updates.py:changelog")
    want = latest(name)
    if not want:
        print(f"latest version of {name} unknown (offline?)")
        return 1
    vc = want.rsplit(".", 1)[0] if want.count(".") == 2 else want
    notes = run(DEPS[name][2].replace("{v}", want).replace("{vc}", vc))
    if not notes and name == "git":
        notes = run(DEPS[name][2].replace("{v}", want).replace(".adoc", ".txt"))
    print(notes or f"no release notes found for {name} {want}")
    return 0


def decline(name, ver, reason):
    if name not in DEPS or not VER.fullmatch(ver):
        print("usage: decline NAME VERSION [reason...] (NAME from the dependency list)", file=sys.stderr)
        return 2
    if (name, norm(ver)) in declined():
        return 0
    ensure_ledger()
    with open(DECISIONS, "a") as f:
        f.write(f"{name} {ver} declined {datetime.date.today()} {' '.join(reason).replace(chr(10), ' ')}".rstrip() + "\n")
    return 0


def main(a):
    if a[:1] == ["check"]:
        return check()
    if a[:1] == ["changelog"] and len(a) == 2:
        return changelog(a[1])
    if a[:1] == ["decline"] and len(a) >= 3:
        return decline(a[1], a[2], a[3:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
