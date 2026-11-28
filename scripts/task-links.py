#!/usr/bin/env python3
"""MessageDisplay hook (Claude Code): turns TASK-n, TASK-n.m and DRAFT-n in the agent's shown reply into clickable links,
so the user can open any mentioned task without relying on the agent to write the link. Display only: the transcript and
the model keep the original text.

Link target per ID (only IDs whose file exists in backlog/tasks, backlog/completed or backlog/drafts are linked):
  task, Backlog.md browser for this project reachable  -> http://localhost:<port>/tasks/task-n
  otherwise, and every draft (the browser has no draft page) -> relative link to the task file
Port: env STEM_BACKLOG_PORT, else the line "<project folder name>=<port>" in .backlog-ports in the project's parent folder
(one browser per project on a fixed port), else default_port in backlog/config.yml, else 6420. "Reachable" means
/api/config on that port answers with this project's project_name; the answer is cached for 60 seconds.
Left alone: fenced code blocks, inline code other than ID-only spans (`TASK-1/TASK-2` becomes linked code pieces),
file names like TASK-1.md, IDs already inside a markdown link or URL. Any error shows the original text."""
import json, os, re, sys, tempfile, time, urllib.parse, urllib.request, zlib
import hooklib

ID = re.compile(r"(?<![\w\-\[.])(TASK|DRAFT)-(\d+(?:\.\d+)?)(?!\w|-\d|\.\d|\.[A-Za-z]{1,5}\b|\]\()")
# inline code made only of IDs and separators (`TASK-1/TASK-2`) is linked piece by piece as code
CODE_IDS = re.compile(r"`((?:TASK|DRAFT)-\d+(?:\.\d+)?(?:[\s/,;+&|]+(?:TASK|DRAFT)-\d+(?:\.\d+)?)*)`")
# spans that must stay untouched: inline code, markdown links/images, bare URLs
SKIP = re.compile(r"`[^`\n]*`|!?\[[^\]\n]*\]\([^)\n]*\)|<?https?://[^\s>)]+>?")
CACHE_SECONDS = 60


def project_name(root):
    try:
        with open(os.path.join(root, "backlog", "config.yml"), encoding="utf-8") as f: text = f.read()
    except OSError: return None, None
    name = re.search(r"""^project_name:\s*["']?([^"'\n]*)["']?\s*$""", text, re.M)
    port = re.search(r"^default_port:\s*(\d+)", text, re.M)
    return (name.group(1).strip() if name else None), (int(port.group(1)) if port else None)


def browser_port(root, default_port):
    env = os.environ.get("STEM_BACKLOG_PORT", "")
    if env.isdigit(): return int(env)
    folder = os.path.basename(os.path.normpath(root))
    try:
        with open(os.path.join(os.path.dirname(os.path.normpath(root)), ".backlog-ports"), encoding="utf-8") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k == folder and v.strip().isdigit(): return int(v)
    except OSError: pass
    return default_port or 6420


def browser_base(root):
    """http://localhost:<port> when this project's Backlog.md browser answers, else None (cached per project)."""
    name, default_port = project_name(root)
    if not name: return None
    port = browser_port(root, default_port)
    cache = os.path.join(tempfile.gettempdir(), "stem-task-links-%08x.json" % zlib.crc32(root.encode()))
    try:
        with open(cache, encoding="utf-8") as f: c = json.load(f)
        if c.get("root") == root and c.get("port") == port and time.time() - c.get("at", 0) < CACHE_SECONDS:
            return c.get("base")
    except (OSError, ValueError): pass
    base = None
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/config" % port, timeout=0.4) as r:
            if json.loads(r.read().decode("utf-8", "replace")).get("projectName") == name: base = "http://localhost:%d" % port
    except Exception: pass
    try:
        with open(cache, "w", encoding="utf-8") as f: json.dump({"root": root, "port": port, "base": base, "at": time.time()}, f)
    except OSError: pass
    return base


def find_file(root, kind, num):
    prefix = ("task-" if kind == "TASK" else "draft-") + num + " - "
    for sub in (("tasks", "completed") if kind == "TASK" else ("drafts",)):
        try:
            for fn in os.listdir(os.path.join(root, "backlog", sub)):
                if fn.startswith(prefix) and fn.endswith(".md"): return "backlog/%s/%s" % (sub, fn)
        except OSError: pass
    return None


def linkify(text, root, base_fn):
    files, base = {}, []

    def target(kind, num):
        key = (kind, num)
        if key not in files: files[key] = find_file(root, kind, num)
        path = files[key]
        if not path: return None
        if kind == "TASK":
            if not base: base.append(base_fn(root))
            if base[0]: return "%s/tasks/task-%s" % (base[0], num)
        return urllib.parse.quote(path)

    def plain(segment):
        def sub(m):
            url = target(m.group(1), m.group(2))
            return "[%s](%s)" % (m.group(0), url) if url else m.group(0)
        return ID.sub(sub, segment)

    out, pos = [], 0
    def code(span):
        m = CODE_IDS.fullmatch(span)
        if not m: return span
        parts = re.split(r"((?:TASK|DRAFT)-\d+(?:\.\d+)?)", m.group(1))
        if not all(target(*re.match(r"(TASK|DRAFT)-(.+)", p).groups()) for p in parts[1::2]): return span
        return "".join("[`%s`](%s)" % (p, target(*re.match(r"(TASK|DRAFT)-(.+)", p).groups())) if i % 2 else p for i, p in enumerate(parts))

    for m in SKIP.finditer(text):
        out.append(plain(text[pos:m.start()])); out.append(code(m.group(0))); pos = m.end()
    out.append(plain(text[pos:]))
    return "".join(out)


FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")


def transform(delta, root, state, base_fn=browser_base):
    """Link IDs outside fenced code; state['fence'] holds the open fence marker across batches of one message.
    A fence opens on ``` or ~~~ (a backtick opener's info string has no backtick) and closes only on a line of the same
    character, at least as long, with nothing after it."""
    out = []
    for line in delta.split("\n"):
        m, fence = FENCE.match(line.rstrip("\r")), state.get("fence") or ""
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip(): state["fence"] = ""
            out.append(line); continue
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            state["fence"] = m.group(1); out.append(line); continue
        out.append(linkify(line, root, base_fn))
    return "\n".join(out)


def main():
    data = hooklib.read_input()
    delta = data.get("delta")
    if not isinstance(delta, str) or "`" not in delta and "~~~" not in delta and not ID.search(delta): return
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    if not os.path.isdir(os.path.join(root, "backlog")): return
    mid = re.sub(r"\W", "", str(data.get("message_id") or ""))[:64]
    state_file = os.path.join(tempfile.gettempdir(), "stem-task-links-fence-" + mid) if mid else None
    state = {"fence": ""}
    if state_file:
        try:
            with open(state_file, encoding="utf-8") as f: state["fence"] = f.read().strip()
        except OSError: pass
    shown = transform(delta, root, state)
    if state_file:
        try:
            if state["fence"] and not data.get("final"):
                with open(state_file, "w", encoding="utf-8") as f: f.write(state["fence"])
            elif os.path.exists(state_file): os.remove(state_file)
        except OSError: pass
    if shown != delta:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "MessageDisplay", "displayContent": shown}}))


if __name__ == "__main__":
    try: main()
    except Exception: pass
