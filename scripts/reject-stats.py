#!/usr/bin/env python3
"""TASK-646: how often the commit hooks and the backlog CLI turned work back, from Claude Code transcripts; prints numbers only.
Usage: reject-stats.py SINCE [--until T] [--tasks N] [--all-projects]   (called by retro-metrics.sh)
  --tasks N        accepted tasks in the period, for the rate per task
  --all-projects   every project on this machine instead of this one (rate per commit command only)
Counts a message only at the start of an output line and only in results of commands that run "git commit" (hooks) or "backlog" (CLI),
so reading the hook source or test output does not count. One count per kind and command; copies of a session count once.
Limits: output that a command hides (>/dev/null, tail) is not seen; a log printed in the same command as a commit counts;
quoted text that is no option value (rg '(git commit)') can count as a call, "timeout 20 backlog ..." and "xargs backlog ..." do not."""
import argparse, collections, glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import transcripts

ARG = r"""(?:'[^']*'|"(?:\\.|[^"\\])*"|[^\s'";&|])+"""
START = (r"""(?:^|[;&|({!]|\b(?:do|then|else|if|while|until|time|env|exec|command|npx)\s|\s-l?c\s+['"]|run\.sh\s+""" + ARG + r"""\s)[ \t]*"""
         r"(?:\w+=(?:" + ARG + r")?\s+)*")  # where a shell command begins, also after VAR=x
COMMIT = re.compile(START + r"git(?:\s+-[cC]\s+" + ARG + r"|\s+(?!-[cC]\s)-[\w-]+(?:=" + ARG + r")?)*\s+commit(?![\w-])", re.M)
BACKLOG = re.compile(START + r"backlog\s", re.M)
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2\b", re.S | re.M)
OPTION_TEXT = re.compile(r"""(\s(?!-l?c\b)--?[\w-]+[ =]?)(?:\$'(?:\\.|[^'\\])*'|\$?'[^']*'|\$?"(?:\\.|[^"\\])*")""")
HOOK_KINDS = [
    ("no evidence line", r"pre-commit: task set to Done without verify evidence"),
    ("open boxes", r"\S+: Done with \d+ unchecked box"),
    ("commit first line", r"commit-msg: first line must start"),
    ("XS commit refused", r"commit-msg: (no .XS:. commits in a Tron run|cannot measure the .XS:. change|too large for .XS:.)"),
    ("no Plan check", r"\S+: size-\S+ task Done without a 'Plan check:' line"),
]
HOOK_OTHER = r"pre-commit: (?:backlog check failed|refusing|an unattended run|a new script is staged|cannot|generated hook files|possible secrets)"
CLI_BOXES = r"(?:error: )?Unchecked (?:acceptance criteria|definition of done)"
CLI_ERROR = (r"(?:No changes were applied|error: (?:unknown (?:option|command)|missing required argument|too many arguments|option )|Invalid (?:status|priority|index)\b"
             r"|Cannot (?:combine|use) --|(?:Task|Document|Decision|Milestone|Draft|Acceptance criterion|Definition of Done item) \S+ not found|Dependencies not found)")  # Backlog.md 2.0.5
KINDS = [k for k, _ in HOOK_KINDS] + ["other hook check", "backlog CLI error"]


def hit(pattern, text): return re.search(r"^[ \t]*" + pattern, text, re.M | re.I) is not None


def calls(command):
    """(runs git commit, runs backlog); message texts and here-documents are not commands."""
    shell = OPTION_TEXT.sub(r"\1''", HEREDOC.sub(r"\3", command))
    return COMMIT.search(shell) is not None, BACKLOG.search(shell) is not None


def kinds(command, text):
    """The kinds of rejection in one command's output."""
    found = set()
    commit, cli = calls(command)
    if commit:
        found = {k for k, p in HOOK_KINDS if hit(p, text)}
        if hit(HOOK_OTHER, text) and not found & {"open boxes", "no Plan check"}: found.add("other hook check")
    if cli:
        if hit(CLI_BOXES, text): found.add("open boxes")
        elif hit(CLI_ERROR, text): found.add("backlog CLI error")
    return found


def scan(files, since, until):
    """(count per kind, commit commands, backlog commands)"""
    count, commits, clis, seen = collections.Counter(), 0, 0, set()
    for path in files:
        commands = {}
        try: fh = open(path, encoding="utf-8", errors="replace")
        except OSError: continue
        with fh:
            for line in fh:
                if '"tool_use"' not in line and '"tool_result"' not in line: continue
                try: rec = json.loads(line)
                except ValueError: continue
                content = (rec.get("message") or {}).get("content") if isinstance(rec, dict) else None
                if not isinstance(content, list): continue
                for b in content:
                    if not isinstance(b, dict): continue
                    if b.get("type") == "tool_use":
                        cmd = (b.get("input") or {}).get("command")
                        if isinstance(cmd, str) and any(calls(cmd)): commands[b.get("id")] = cmd
                    elif b.get("type") == "tool_result" and b.get("tool_use_id") in commands:
                        uid, ts = b["tool_use_id"], str(rec.get("timestamp", ""))[:19]
                        if uid in seen or ts < since or (until and ts >= until): continue
                        seen.add(uid)
                        cmd, c = commands[uid], b.get("content")
                        text = c if isinstance(c, str) else "\n".join(x.get("text") or "" for x in c or [] if isinstance(x, dict))
                        text = re.sub(r"^(?:<tool_use_error>)?Exit code \d+\n?", "", text)
                        commit, cli = calls(cmd); commits += commit; clis += cli
                        count.update(kinds(cmd, text))
    return count, commits, clis


def main():
    p = argparse.ArgumentParser()
    p.add_argument("since"); p.add_argument("--until"); p.add_argument("--tasks", type=int, default=0); p.add_argument("--all-projects", action="store_true")
    a = p.parse_args()
    dirs = glob.glob(os.path.expanduser("~/.claude/projects/*")) if a.all_projects else transcripts.project_dirs()
    files = sorted(f for d in dirs for f in glob.glob(glob.escape(d) + "/**/*.jsonl", recursive=True))
    count, commits, clis = scan(files, transcripts.utc_since(a.since, "reject-stats"), a.until and transcripts.utc_since(a.until, "reject-stats"))
    if not commits and not clis: return
    total = sum(count.values())
    rate = f", {total / a.tasks:.1f} per accepted task" if a.tasks else ""
    print(f"work turned back by commit hooks and backlog CLI: {total}{rate} ({commits} commit commands, {clis} backlog commands)")
    for k in KINDS:
        per = f", {count[k] / a.tasks:.2f} per accepted task" if a.tasks else ""
        print(f"  {k}: {count[k]}{per}")


if __name__ == "__main__": main()
