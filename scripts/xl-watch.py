#!/usr/bin/env python3
"""Keep an open terminal chain (xl-chain.sh, MAX=open) running across usage limits and lost sessions (module xl-chain).

Usage: python3 scripts/xl-watch.py TASK-n [--simulate-limit SECONDS]
Started as a service by `xl-chain.sh next` or `watch`; directly only to look on, in the chain's folder. It uses no model: it polls the session state and the
transcript. Usage limit: wait for the recorded reset time, then replace the session unless it went on by itself.
Session gone, quiet without a successor or silent for hours: replace it. Waiting for an answer: stop the chain. xl-chain.sh `next`
decides whether a successor may start (count 0, no progress, stop, account).
--simulate-limit: trial only, treats the running session as cut off once by a limit that resets in SECONDS.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

CHAIN = Path(__file__).resolve().with_name("xl-chain.sh")
POLL, AFTER_RESET = 60, 300  # seconds
QUIET = {"blocked": 900, "stopped": 900, "failed": 900, None: 900, "done": 1800}  # without activity, by state
HUNG = 3 * 3600  # any other state, such as working
RETRY = (60, 300, 900, 1800, 3600)  # a start that failed; after the last one the chain stops


def read(path):
    return path.read_text().strip() if path.is_file() else ""


def log(text):
    print(f"{datetime.now():%F %T} {text}", flush=True)


def transcript(config, sid):
    files = list((config / "projects").glob(f"*/{sid}*.jsonl"))
    return max(files, key=lambda f: f.stat().st_mtime) if files else None


def last_activity(path):
    """Newest write of the session or one of its subagents."""
    sub = path.with_suffix("")
    return max(f.stat().st_mtime for f in [path, *sub.rglob("*.jsonl")])


def limit_reset(path):
    """Reset time (epoch) if the newest main-thread message is a usage limit error, else None."""
    hit = None
    for line in path.read_text(errors="replace").splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("isSidechain") or d.get("type") not in ("assistant", "user"):
            continue
        if d.get("error") == "rate_limit":
            reset = (d.get("quotaLimits") or {}).get("resetsAt")
            if not reset:  # unknown: look again an hour after the error
                reset = datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp() + 3600
            hit = reset
        elif d["type"] == "assistant":
            hit = None
    return hit


class Watch:
    def __init__(self, task, root, state, env, simulate=None):
        self.task, self.root, self.state, self.env, self.simulate = task, root, state, env, simulate
        self.config = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        self.waiting, self.fails, self.retry_at = None, 0, 0

    def run(self, *cmd, **extra):
        return subprocess.run(cmd, cwd=self.root, env={**self.env, **extra}, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=180)

    def session(self, sid):
        r = self.run("claude", "agents", "--json", "--all")
        if r.returncode:
            raise RuntimeError(r.stderr.strip() or "claude agents failed")
        return next((a for a in json.loads(r.stdout) if str(a.get("sessionId", "")).startswith(sid)), {})

    def stop_chain(self, reason):
        self.run("bash", str(CHAIN), "stop", self.task, reason)
        return f"stopped: {reason}"

    def replace(self, k, sid, why, now):
        if now < self.retry_at:
            return None
        log(f"session {k} ({sid}): {why}; starting the next one")
        self.run("claude", "stop", sid)
        state = self.session(sid).get("state")
        if state not in ("stopped", "failed", None):  # never two sessions at once
            log(f"session {k} ({sid}) is still '{state}' after claude stop; trying again")
            return None
        r = self.run("bash", str(CHAIN), "next", self.task, XL_CHAIN_AFTER=str(k))
        log((r.stdout + r.stderr).strip())
        if r.returncode and not (self.state / "stop").exists() and len(list(self.state.glob("started-*"))) == k:
            if self.fails == len(RETRY):
                return self.stop_chain("the next session did not start: " + r.stderr.strip()[-300:])
            self.retry_at = now + RETRY[self.fails]
            self.fails += 1
            return None
        self.fails, self.retry_at = 0, 0
        return None

    def step(self, now):
        """One look at the chain; returns the end message or None."""
        if (self.state / "stop").exists():
            return "stopped: " + read(self.state / "stop")
        if (self.state / "finished").exists():
            return "finished: " + read(self.state / "finished")
        if (self.state / "paused").exists():
            return "paused: `xl-chain.sh resume` starts the watcher again"
        k = len(list(self.state.glob("started-*")))
        here = self.state / f"started-{k}"
        if not k or (not (here / "id").exists() and now - here.stat().st_mtime < 120):
            return None  # not started yet, or `next` is running right now
        sid = read(here / "id")
        if not re.fullmatch(r"[0-9a-f]{8}", sid):
            return self.stop_chain(f"no session id recorded for session {k}")
        state, path = self.session(sid).get("state"), transcript(self.config, sid)
        if self.simulate is not None and path:
            (here / "simulated").write_text(str(int(now + self.simulate)))
            self.simulate = None
            self.run("claude", "stop", sid)
        reset = float(read(here / "simulated") or 0) or (limit_reset(path) if path else None)
        if reset:
            (here / "limit").write_text(f"{int(reset)}\n")
            due = reset + (0 if (here / "simulated").exists() else AFTER_RESET)
            if now >= due:
                return self.replace(k, sid, "usage limit has reset", now)
            if self.waiting != due:
                self.waiting = due
                log(f"session {k} ({sid}): usage limit, next start {datetime.fromtimestamp(due):%F %H:%M}")
            return None
        (here / "limit").unlink(missing_ok=True)  # it went on by itself
        quiet = now - (last_activity(path) if path else here.stat().st_mtime)
        if quiet < QUIET.get(state, HUNG):
            return None
        if state == "blocked":
            return self.stop_chain(f"session {k} ({sid}) waits for an answer")
        return self.replace(k, sid, f"no activity and no successor ({state})", now)


def killed(number, _frame):
    log(f"watcher ended by {signal.Signals(number).name}; the chain itself goes on")
    sys.exit(128 + number)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("task")
    p.add_argument("--simulate-limit", type=int, metavar="SECONDS")
    a = p.parse_args()
    if not re.fullmatch(r"TASK-\d+(\.\d+)?", a.task):
        sys.exit("xl-watch: TASK-n expected")
    common = subprocess.check_output(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip()
    state = Path(common) / "xl-chain" / a.task
    if read(state / "max") != "open":
        sys.exit(f"xl-watch: {a.task} is not an open chain (xl-chain.sh init {a.task} open BRIEF)")
    pid = read(state / "watch.pid")
    if pid and subprocess.run(["ps", "-p", pid, "-o", "command="], capture_output=True, text=True).stdout.count("xl-watch"):
        sys.exit(f"xl-watch: already running ({pid})")
    (state / "watch.pid").write_text(str(os.getpid()))
    config = read(state / "config")
    env = {k: v for k, v in os.environ.items() if not (config and re.match("CLAUDE|ANTHROPIC", k))}
    env.pop("CLAUDE_CODE_SESSION_ID", None)
    if config:
        env["CLAUDE_CONFIG_DIR"] = config
    if sys.platform == "darwin":  # no idle sleep while this runs; a closed lid still sleeps
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    watch = Watch(a.task, read(state / "worktree"), state, env, a.simulate_limit)
    for number in (signal.SIGTERM, signal.SIGHUP):  # leave a trace: a watcher once vanished without one
        signal.signal(number, killed)
    log(f"watching {a.task}; Ctrl+C ends only the watcher")
    end = None
    try:
        while not end:
            try:
                end = watch.step(time.time())
            except Exception as e:  # a watcher that dies unnoticed is worse than one that tries again
                log(f"look failed, trying again: {type(e).__name__}: {e}")
            if not end:
                time.sleep(POLL)
    except KeyboardInterrupt:
        log("watcher ended; the chain itself goes on")
        return
    finally:
        (state / "watch.pid").unlink(missing_ok=True)
    log(end)
    notify = read(state / "notify")
    if notify and not end.startswith("paused"):
        word = "is finished" if end.startswith("finished") else "has stopped"
        if subprocess.run([notify, f"Chain {a.task}", f"The terminal chain {word}. Please take a look."]).returncode:
            log("the notification was not sent")
    label = os.environ.get("XL_WATCH_LABEL")
    if label:  # last: removes the service, which ends this process
        signal.signal(signal.SIGTERM, signal.SIG_DFL)  # expected here, no log line
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)


if __name__ == "__main__":
    main()
