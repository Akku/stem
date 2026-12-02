#!/usr/bin/env python3
"""MessageDisplay hook (Claude Code): turns TASK-n, TASK-n.m, DRAFT-n, doc-n and decision-n in the agent's shown reply into clickable links,
so the user can open any mentioned task without relying on the agent to write the link. Display only: the transcript and
the model keep the original text.

Link target per ID (only IDs whose file exists in backlog/tasks, backlog/completed, backlog/archive/tasks or backlog/drafts are linked):
  task, Backlog.md browser for this project reachable  -> http://localhost:<port>/tasks/task-n
  otherwise, and every draft (the browser has no draft page) -> relative link to the task file
Port: env STEM_BACKLOG_PORT, else the line "<project folder name>=<port>" in .backlog-ports in the project's parent folder
(one browser per project on a fixed port), else default_port in backlog/config.yml, else 6420. "Reachable" means
/api/config on that port answers with this project's project_name; the answer is cached for 60 seconds.
File paths (TASK-474): a token with a slash or a file extension, in plain text or as a whole inline-code span, optionally
with :line, becomes a relative link when it names an existing file (relative to the project, ../ allowed; absolute only
inside the project); TASK-n.md and
DRAFT-n.md link to the task. Trailing punctuation stays outside the link.
Left alone: fenced code blocks, other inline code (ID-only spans like `TASK-1/TASK-2` become linked code pieces),
IDs and paths already inside a markdown link or URL. Any error shows the original text.
Diagnostic log (TASK-524, off by default): with env STEM_TASK_LINKS_LOG=<file> every call appends one line
"<UTC time> mid=<message_id> len=<delta length> final=<0|1> result=<linked|unchanged|no-input|skipped|error:<type>: <msg>> ms=<duration> browser=<yes|no|not-probed|cached-yes|cached-no>".
Never the reply text. Set it for a session via "env" in .claude/settings.local.json, then read the file."""
import json, os, re, sys, tempfile, time, urllib.parse, urllib.request, zlib
import hooklib

ID = re.compile(r"(?<![\w\-\[.])(TASK|DRAFT|doc|decision)-(\d+(?:\.\d+)?)(?!\w|-\d|\.\d|\.[A-Za-z]{1,5}\b|\]\()")
# inline code made only of IDs and separators (`TASK-1/TASK-2`) is linked piece by piece as code
CODE_IDS = re.compile(r"`((?:TASK|DRAFT|doc|decision)-\d+(?:\.\d+)?(?:[\s/,;+&|]+(?:TASK|DRAFT|doc|decision)-\d+(?:\.\d+)?)*)`")
# path candidates; kept only with a slash or an extension and when the file exists
PATH = re.compile(r"(?<![\w/.\-\[`~@:\\])((?:\.{1,2}/|/)?[\w\-][\w.\-]*(?:/[\w.\-]+)*)(:\d+)?")
TASK_FILE = re.compile(r"(TASK|DRAFT|doc|decision)-(\d+(?:\.\d+)?)\.md")
# spans that must stay untouched: inline code, markdown links/images, bare URLs
SKIP = re.compile(r"`[^`\n]*`|!?\[[^\]\n]{0,300}\][(\[][^)\]\n]{0,500}[)\]]|<?https?://[^\s>)]+>?")
CACHE_SECONDS = 60
BROWSER_PAGE = {"TASK": "tasks", "doc": "documentation", "decision": "decisions"}  # Backlog.md browser routes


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


PROBE = ["not-probed"]  # how the Backlog.md browser was found in this run (for the diagnostic log)


def browser_base(root):
    """http://localhost:<port> when this project's Backlog.md browser answers, else None (cached per project)."""
    name, default_port = project_name(root)
    if not name: return None
    port = browser_port(root, default_port)
    cache = os.path.join(tempfile.gettempdir(), "stem-task-links-%08x.json" % zlib.crc32(root.encode()))
    try:
        with open(cache, encoding="utf-8") as f: c = json.load(f)
        if c.get("root") == root and c.get("port") == port and time.time() - c.get("at", 0) < CACHE_SECONDS:
            PROBE[0] = "cached-yes" if c.get("base") else "cached-no"
            return c.get("base")
    except (OSError, ValueError): pass
    base = None
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/config" % port, timeout=0.4) as r:
            if json.loads(r.read().decode("utf-8", "replace")).get("projectName") == name: base = "http://localhost:%d" % port
    except Exception: pass
    PROBE[0] = "yes" if base else "no"
    try:
        with open(cache, "w", encoding="utf-8") as f: json.dump({"root": root, "port": port, "base": base, "at": time.time()}, f)
    except OSError: pass
    return base


def find_file(root, kind, num):
    prefix = kind.lower() + "-" + num + " - "
    subs = {"TASK": ("tasks", "completed", "archive/tasks"), "DRAFT": ("drafts",), "doc": ("docs",), "decision": ("decisions",)}[kind]  # archive/tasks: backlog.md 1.57+ (TASK-488)
    for sub in subs:
        try:
            for fn in os.listdir(os.path.join(root, "backlog", sub)):
                if fn.startswith(prefix) and fn.endswith(".md"): return "backlog/%s/%s" % (sub, fn)
        except OSError: pass
    return None


_FILES = {}  # ID -> task file, shared by all lines of one hook run


def linkify(text, root, base_fn):
    files, base = _FILES, []

    def target(kind, num):
        key = (kind, num)
        if key not in files: files[key] = find_file(root, kind, num)
        path = files[key]
        if not path: return None
        page = BROWSER_PAGE.get(kind)  # drafts have no browser page
        if page:
            if not base: base.append(base_fn(root))
            if base[0]: return "%s/%s/%s-%s" % (base[0], page, kind.lower(), num)
        return urllib.parse.quote(path)

    def path_url(token, line=""):
        tf = TASK_FILE.fullmatch(token)
        if tf: return target(tf.group(1), tf.group(2))
        if "/" not in token and not re.search(r"\.[A-Za-z0-9]{1,8}$", token): return None
        full = os.path.normpath(token if os.path.isabs(token) else os.path.join(root, token))
        if not os.path.isfile(full): return None
        rel = os.path.relpath(full, root)
        if os.path.isabs(token) and rel.startswith(".."): return None  # absolute paths only inside the project
        rel = rel.replace(os.sep, "/")
        return urllib.parse.quote(rel if "/" in rel else "./" + rel) + (line or "")  # ./ keeps "a.md:3" from reading as a URL scheme

    def ids(run):
        def sub(m):
            url = target(m.group(1), m.group(2))
            return "[%s](%s)" % (m.group(0), url) if url else m.group(0)
        return ID.sub(sub, run)

    def plain(segment):
        out, run, pos = [], "", 0
        for m in PATH.finditer(segment):
            token, line = m.group(1), m.group(2) or ""
            stripped = token.rstrip(".-")
            tail = token[len(stripped):]
            if tail: line = ""  # "file.md.:3" is not a line reference
            url = path_url(stripped, line) if stripped else None
            if not url:
                continue
            run += segment[pos:m.start()]
            out.append(ids(run)); run = ""
            out.append("[%s%s](%s)%s" % (stripped, line, url, tail)); pos = m.end()
        out.append(ids(run + segment[pos:]))
        return "".join(out)

    def code(span):
        m = CODE_IDS.fullmatch(span)
        if not m:
            pm = re.fullmatch(r"`([^`\s]+?)(:\d+)?`", span)
            url = pm and path_url(pm.group(1), pm.group(2) or "")
            return "[`%s%s`](%s)" % (pm.group(1), pm.group(2) or "", url) if url else span
        parts = re.split(r"((?:TASK|DRAFT|doc|decision)-\d+(?:\.\d+)?)", m.group(1))
        urls = [target(*re.match(r"(TASK|DRAFT|doc|decision)-(.+)", p).groups()) for p in parts[1::2]]
        if not all(urls): return span
        return "".join("[`%s`](%s)" % (p, urls[i // 2]) if i % 2 else p for i, p in enumerate(parts))

    out, pos = [], 0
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


def log_line(path, data, delta, result, started):
    """One diagnostic line, numbers only. Never raises."""
    try:
        mid = re.sub(r"\W", "", str(data.get("message_id") or ""))[:64] or "-"
        n = len(delta) if isinstance(delta, str) else -1
        line = "%s mid=%s len=%d final=%d result=%s ms=%d browser=%s\n" % (
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), mid, n, 1 if data.get("final") else 0,
            result.replace("\n", " ")[:160], int((time.time() - started) * 1000), PROBE[0])
        with open(path, "a", encoding="utf-8") as f: f.write(line)
    except Exception: pass


def run(data):
    """Returns (result label, text to print or None)."""
    delta = data.get("delta")
    if not isinstance(delta, str): return "no-input", None
    if not re.search(r"[`~./]|TASK-|DRAFT-|doc-|decision-", delta): return "skipped", None
    root = os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or os.getcwd()
    if not os.path.isdir(os.path.join(root, "backlog")): return "skipped", None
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
        return "linked", json.dumps({"hookSpecificOutput": {"hookEventName": "MessageDisplay", "displayContent": shown}})
    return "unchanged", None


def main():
    started, data, result, out = time.time(), {}, "error:", None
    log = os.environ.get("STEM_TASK_LINKS_LOG")
    try:
        data = hooklib.read_input()
        result, out = run(data)
    except Exception as e:
        result, out = "error:%s: %s" % (type(e).__name__, e), None
    if log: log_line(log, data, data.get("delta"), result, started)
    if out: print(out)


if __name__ == "__main__":
    try: main()
    except Exception: pass
