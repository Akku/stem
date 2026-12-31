#!/usr/bin/env python3
"""Context watchdog for Claude Code and Codex (UserPromptSubmit and PostToolUse hooks, TASK-408, TASK-582). Prints a short notice into the agent's context when the
current context exceeds a threshold: one notice, and one urgent notice at max(200k, 1.5x the threshold), each once per session and again after a compaction (TASK-203, TASK-413, TASK-672).
Threshold = larger of 130k (env CONTEXT_WARN_TOKENS) and first-turn context of the session + 50k (the fixed floor of system prompt,
tools and instructions is not session growth); with a known window (Claude: model from the transcript; Codex: model_context_window
from the session log) at most 90 % of it.
After a tool call (PostToolUse) the notice reaches the model as JSON additionalContext, so it also arrives during long work without a new prompt; the same once-per-level state applies. Reads the hook JSON from stdin through hooklib.py (transcript_path, session_id); manual use: --transcript FILE; task-end check: --auto finds the current
session log itself (Codex: CODEX_THREAD_ID; Claude: CLAUDE_CODE_SESSION_ID's own transcript in any project folder, else the newest of this directory) and also prints one line below the threshold;
--auto --notice-only (used by scripts/run.sh, so agents without a prompt hook get the notice too) stays silent below it.
Task end (TASK-634): when a git commit of this session just set a task file to Done and the context is above the threshold, one short
line asks to consider the handoff; once per task and session, also after the urgent notice. It only informs, it never blocks.
Switched off per project with "context_warning": false in docs/agent/stem-config.json (the hook entry stays).
Silent and exit 0 on any problem or below the threshold (hook mode). Numbers only, no transcript content is printed."""
import glob, json, os, re, subprocess, sys, time
import hooklib, transcripts

BASE = int(os.environ.get("CONTEXT_WARN_TOKENS", "130000"))  # first notice: fixed floor (TASK-413)
URGENT = 200000  # second notice no earlier than this (TASK-413)
GROWTH = 50000
WINDOW = 200000  # older claude-* models without a "[1m]" marker; other models: unknown
FRESH = 300  # seconds: an older HEAD was not made by the command that just ran (e.g. a rejected commit)

def claude_window(model):
    """1M for Claude 5.x and Opus 4.7+ (1M by default, no [1m] marker; TASK-418) or a "[1m]" marker, else 200k."""
    if "[1m]" in model: return 1000000
    m = re.match(r"claude-(opus|sonnet|haiku)-(\d+)-(\d+)", model)
    if m and (int(m.group(2)) >= 5 or (m.group(1) == "opus" and (int(m.group(2)), int(m.group(3))) >= (4, 7))): return 1000000
    return WINDOW

def usage_of(r):
    """(context tokens, model or window marker) of a Claude assistant record or a Codex token_count event, else None."""
    p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
    if p.get("type") == "token_count":  # Codex: input_tokens includes cached ones; desktop logs only fill total_tokens
        info = p.get("info") if isinstance(p.get("info"), dict) else {}
        u = info.get("last_token_usage") or {}
        n = u.get("input_tokens") or u.get("total_tokens")
        return (n, "codex:%s" % (info.get("model_context_window") or "")) if n else None
    u = (r.get("message") or {}).get("usage") if r.get("type") == "assistant" and not r.get("isSidechain") else None
    return (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0), str(r["message"].get("model", ""))) if u else None

def is_compaction(r):
    """Record a log gets when the main conversation was summarized: Claude compact_boundary, Codex compacted."""
    return isinstance(r, dict) and not r.get("isSidechain") and (r.get("type") == "compacted" or r.get("type") == "system" and r.get("subtype") == "compact_boundary")

def scan(path):
    """(current context = last usage record, first-turn context = first usage record, model of the last one, number of compactions).
    TASK-672: the whole log is streamed, because the first usage record lies about 0.5 MB behind the start of the session and up to 4 MB
    behind a compaction; only candidate lines are parsed (about 0.1 s for 100 MB). A usage record before the last compaction is out of date."""
    first, compactions, start = None, 0, 0
    with open(path, "rb") as f:
        for line in f:
            compact = b"compact_boundary" in line or b'"compacted"' in line
            if not compact and (first is not None or b"usage" not in line): continue
            try: r = json.loads(line); u = usage_of(r) if first is None else None
            except (ValueError, AttributeError): continue
            if u: first = u[0]
            if compact and is_compaction(r): compactions += 1; start = f.tell()
        f.seek(0, 2); f.seek(max(start, f.tell() - 400000))
        tail = f.read().decode("utf-8", "replace").splitlines()
    last, model = None, ""
    for line in reversed(tail):
        try: u = usage_of(json.loads(line))
        except (ValueError, AttributeError): continue
        if u: last, model = u; break
    return last or 0, first, model, compactions

def threshold(first, model):
    """max(130k, first-turn + 50k) (TASK-413); with a known window at most 90 % of it."""
    t = max(BASE, (first or 0) + GROWTH)
    if model.startswith("codex:"): window = int(model[6:]) if model[6:].isdigit() else 0
    elif "[1m]" in model or model.startswith("claude-"): window = claude_window(model)
    else: window = 0  # unknown model: window unknown, no cap
    return min(t, window * 9 // 10) if window else t

def current_log():
    """Session log of the running agent: Codex by CODEX_THREAD_ID, Claude by CLAUDE_CODE_SESSION_ID, else the newest Claude transcript of this directory."""
    tid = os.environ.get("CODEX_THREAD_ID", "")
    if tid:
        home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
        hits = glob.glob(os.path.join(home, "sessions", "**", "*%s*.jsonl" % tid), recursive=True)
        return max(hits, key=os.path.getmtime) if hits else None  # never use another agent’s log
    projects = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "projects")
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")  # the session's own transcript, whatever the cwd (product worktree) and parallel sessions (TASK-422)
    if re.fullmatch(r"[A-Za-z0-9-]+", sid):
        own = glob.glob(os.path.join(glob.escape(projects), "*", sid + ".jsonl"))
        if own: return max(own, key=os.path.getmtime)
    hits = glob.glob(os.path.join(glob.escape(projects), transcripts.slug(os.getcwd()), "*.jsonl"))
    return max(hits, key=os.path.getmtime) if hits else ""

def state_path(sid):
    return os.path.join(os.environ.get("TMPDIR", "/tmp"), "agent-logs", "ctx-" + "".join(c for c in sid if c.isalnum())[:40])

def read_state(sid):
    """Each level has its own marker so simultaneous tool completions cannot overwrite an urgent notice."""
    for level in (2, 1):
        if os.path.isfile(state_path(sid) + "." + str(level)): return level
    # A running session may already have emitted a notice before upgrading from 2.6.0.
    try:
        with open(state_path(sid)) as old: value = old.read(2)
        return int(value) if value in ("1", "2") else 0
    except (OSError, UnicodeError): return 0

def claim(sid, level):
    path = state_path(sid) + "." + str(level)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "x"): pass  # exclusive even across concurrent hook processes
    except FileExistsError: return False
    except OSError: pass  # an unwritable temp directory must not hide a warning
    return True

def commit_dirs(command, cwd):
    """Folders in which the command runs `git commit` (follows `cd` and `git -C`); [] when it commits nothing."""
    here, out = cwd or os.getcwd(), []
    def move(base, to):
        d = os.path.join(base, os.path.expanduser(to))
        return d if os.path.isdir(d) else base  # the hook's cwd may already be the target of a relative cd
    for words, _ in hooklib.steps(command):
        if words[:1] == ["cd"] and len(words) > 1: here = move(here, words[1]); continue
        if "git" not in words: continue
        d, i = here, words.index("git") + 1
        while i < len(words) and words[i].startswith("-"):
            if words[i] == "-C" and i + 1 < len(words): d = move(d, words[i + 1])
            i += 2 if words[i] in ("-C", "-c") else 1
        if words[i:i + 1] == ["commit"] and d not in out: out.append(d)
    return out

def git(d, *args):
    r = subprocess.run(["git", "-C", d, "-c", "core.quotePath=false", *args], capture_output=True, encoding="utf-8", errors="replace", timeout=5)
    return r.stdout if r.returncode == 0 else ""

def is_done(text):
    head = text.split("\n---", 1)[0]
    return bool(re.search(r"^status:\s*['\"]?Done['\"]?\s*$", head, re.M))

def closed_tasks(d):
    """IDs of tasks that a commit of the last few minutes in d newly set to Done."""
    out = []
    for line in git(d, "log", "-n", "5", "--format=%H %ct").splitlines():
        commit, when = line.split()
        if time.time() - int(when) > FRESH: continue
        changes = git(d, "diff-tree", "--root", "-r", "-M", "--no-commit-id", "--name-status", commit, "--", "backlog/tasks", "backlog/completed")
        for change in changes.splitlines():
            status, *paths = change.split("\t")
            m = re.match(r"task-([\d.]+) ", os.path.basename(paths[-1]))
            if not m or status == "D" or not is_done(git(d, "show", "%s:%s" % (commit, paths[-1]))): continue
            if status != "A" and is_done(git(d, "show", "%s^:%s" % (commit, paths[0]))): continue
            out.append("TASK-" + m.group(1))
    return out

def newly_closed(f, sid):
    """Closed tasks of this tool call not seen before in this session; marked at once, so a later commit cannot repeat them."""
    try:
        found = [t for d in commit_dirs(f["command"], f["cwd"]) for t in closed_tasks(d)]
        return [t for t in dict.fromkeys(found) if claim(sid, "done-" + t)]
    except Exception:
        return []

def main():
    args = sys.argv[1:]
    quiet = "--notice-only" in args  # scripts/run.sh: like the hook (silent below the threshold, one notice and one urgent per session), log found like --auto
    event, closed = "", []
    manual = ("--transcript" in args or "--auto" in args) and not quiet
    if "--transcript" not in args and hooklib.config("context_warning", True) is False: return 0  # module switched off at setup
    try:
        if "--transcript" in args:
            path, sid = args[args.index("--transcript") + 1], "manual"
        elif "--auto" in args:
            path = current_log()
            sid = os.environ.get("CODEX_THREAD_ID") or os.path.splitext(os.path.basename(path))[0]
        else:
            f = hooklib.fields(hooklib.read_input()); path, sid = f["transcript"], f["session"] or "x"; event = f["event"]
            if f["subagent"]: return 0  # the log is the main session's: a notice here would tell the subagent to hand off and be missing in the main session
            if event == "PostToolUse":
                if f["tool"] == "Bash": closed = newly_closed(f, sid)
        tokens, first, model, compactions = scan(path)
        THRESHOLD = threshold(first, model)
    except Exception:
        return 0
    if tokens < THRESHOLD:
        if "--auto" in args and tokens and not quiet: print("context check: about %dk tokens, threshold %dk: continue." % (tokens // 1000, THRESHOLD // 1000))
        return 0
    level = 2 if tokens >= max(URGENT, THRESHOLD * 3 // 2) else 1
    msgs = []
    if manual or first_time(path, sid, level, compactions): msgs.append(notice(level, tokens, first, THRESHOLD, quiet))
    if closed:
        msgs.append("TASK CLOSED (%s) with a large context (about %dk tokens, threshold %dk): consider the handoff skill before proposing or starting the next task. "
                    "Continuing is fine for closely related tasks; nothing is blocked." % (", ".join(closed), tokens // 1000, THRESHOLD // 1000))
    if not msgs: return 0
    msg = "\n".join(msgs)
    if event == "PostToolUse": hooklib.emit_context(event, msg)  # JSON additionalContext: plain stdout does not reach the model after a tool call
    else: print(msg)
    return 0

def first_time(path, sid, level, compactions=0):
    if compactions:  # own markers per compaction: the context shrank, so each level may be reported again
        sid = "%sc%d" % ("".join(c for c in sid if c.isalnum())[:34], compactions)  # state_path keeps 40 characters
        return level > read_state(sid) and claim(sid, level)
    if level <= read_state(sid): return False
    # Older Codex wrappers keyed the notice by the rollout filename instead of the thread ID.
    stem = os.path.splitext(os.path.basename(path))[0]
    if stem.startswith("rollout-") and stem.endswith("-" + sid) and level <= read_state(stem): return False
    return claim(sid, level)

def notice(level, tokens, first, THRESHOLD, quiet):
    urgent = level == 2
    advice = "A coordinator of an approved batch does not hand off: keep the task notes current and continue (R-BATCHING). Otherwise: " + ("Do not wait for the task end: interrupt your work at the next sensible point and run the handoff skill for the rest, even inside closely related work. Finish first only if very little is left." if urgent else
              "If at least ~5 turns of the current task remain, interrupt it at a sensible point and run the handoff skill for the rest. Otherwise finish it, then hand off only if at least ~5 turns of unrelated work are ahead. Continue in this session if the rest is short, closely related (batch) or needs hard-won context.")
    msg = "CONTEXT NOTICE (%s): the context holds about %dk tokens (threshold %dk, session started at %dk). %s %s" % ("run.sh" if quiet else "hook", tokens // 1000, THRESHOLD // 1000, (first or 0) // 1000, advice,
          "Hand-off (R-BATCHING): a switch is the whole handoff skill, never a bare start_session: checkpoint, then one fresh session (this notice authorizes the start: do not ask the user), then detach_session from it, clean up leftovers and push (skill step 5) and, when nothing waits for the user here, archive_session on this session as the last call, also without asking. Only if the host refuses the start, give the ready prompt. Do not continue unfinished work past an urgent checkpoint.")
    return msg

if __name__ == "__main__":
    sys.exit(main())
