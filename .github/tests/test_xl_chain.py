"""xl-chain.sh and xl-watch.py: limits, stop, fences, account and restart after usage limits, without a real claude."""
import contextlib
import importlib.util
import itertools
import json
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import shard

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SCRIPT = SCRIPTS / "xl-chain.sh"
spec = importlib.util.spec_from_file_location("xl_watch", SCRIPTS / "xl-watch.py")
xl_watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xl_watch)


class XlChain(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.root, self.repo, self.wt, self.calls = root, root / "repo", root / "wt", root / "calls"
        fake = root / "bin" / "claude"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\n[ -e "{root}/fail" ] && exit 1\nprintf "%s\\n" "$@" >>"{self.calls}"\n')
        fake.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{fake.parent}{os.pathsep}{os.environ['PATH']}"}
        self.sessions = itertools.count()
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", "--allow-empty")
        self.git("worktree", "add", "-q", str(self.wt), "-b", "c")
        (self.wt / "BRIEF.md").write_text("brief\n")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True)

    def chain(self, *args, cwd=None, session=None):
        """Each call is its own claude session unless one is named."""
        env = {**self.env, "CLAUDE_CODE_SESSION_ID": session or f"s{next(self.sessions)}"}
        return subprocess.run(["bash", str(SCRIPT), *args], cwd=cwd or self.wt, env=env,
                              capture_output=True, text=True)

    def starts(self):
        return self.calls.read_text().splitlines().count("--bg") if self.calls.exists() else 0

    def test_maximum_is_fixed_and_enforced(self):
        self.assertEqual(self.chain("init", "TASK-1", "2", "BRIEF.md").returncode, 0)
        self.assertNotEqual(self.chain("init", "TASK-1", "9", "BRIEF.md").returncode, 0)
        self.assertEqual(self.chain("next", "TASK-1").returncode, 0)
        self.assertEqual(self.chain("next", "TASK-1").returncode, 0)
        third = self.chain("next", "TASK-1")
        self.assertIn("maximum of 2", third.stderr)
        self.assertEqual(self.starts(), 2)

    def test_one_session_starts_only_one_successor(self):
        self.chain("init", "TASK-1", "3", "BRIEF.md")
        self.assertEqual(self.chain("next", "TASK-1", session="a").returncode, 0)
        self.assertIn("already started", self.chain("next", "TASK-1", session="a").stderr)
        self.assertEqual(self.starts(), 1)

    def test_stop_from_the_main_checkout_blocks_the_next_start(self):
        self.chain("init", "TASK-1", "3", "BRIEF.md")
        self.chain("next", "TASK-1")
        self.assertEqual(self.chain("stop", "TASK-1", "push refused", cwd=self.repo).returncode, 0)
        after = self.chain("next", "TASK-1")
        self.assertNotEqual(after.returncode, 0)
        self.assertIn("push refused", after.stderr)
        self.assertIn("push refused", self.chain("status", "TASK-1", cwd=self.repo).stdout)
        self.assertEqual(self.starts(), 1)

    def test_a_second_worktree_cannot_reset_the_chain(self):
        other = self.root / "other"
        self.git("worktree", "add", "-q", str(other), "-b", "d")
        (other / "BRIEF.md").write_text("brief\n")
        self.chain("init", "TASK-1", "1", "BRIEF.md")
        self.assertNotEqual(self.chain("init", "TASK-1", "5", "BRIEF.md", cwd=other).returncode, 0)
        self.assertIn("belongs to", self.chain("next", "TASK-1", cwd=other).stderr)
        self.assertEqual(self.starts(), 0)

    def test_failed_start_gives_the_session_back(self):
        self.chain("init", "TASK-1", "1", "BRIEF.md")
        (self.root / "fail").write_text("")
        self.assertIn("did not start", self.chain("next", "TASK-1", session="a").stderr)
        (self.root / "fail").unlink()
        self.assertEqual(self.chain("next", "TASK-1", session="a").returncode, 0)

    def test_sessions_get_auto_mode_and_deny_rules(self):
        self.chain("init", "TASK-1", "1", "BRIEF.md")
        self.chain("next", "TASK-1")
        args = self.calls.read_text().splitlines()
        self.assertEqual(args[args.index("--permission-mode") + 1], "auto")
        for rule in ("Bash(git push:*)", "Bash(git -C * merge *)",
                     "Bash(*xl-chain.sh init*)", "Bash(claude --bg*)"):
            self.assertIn(rule, args)

    def test_a_project_hook_adds_folders_rules_and_text(self):
        self.chain("init", "TASK-1", "3", "BRIEF.md")
        self.chain("next", "TASK-1")
        self.assertNotIn("HOOK", self.calls.read_text())
        (self.wt / "scripts/local").mkdir(parents=True)
        (self.wt / "scripts/local/xl-chain-hook.sh").write_text(
            'dirs+=(--add-dir "$main/extra"); deny+=("Bash(*HOOKRULE*)"); note="HOOKNOTE"\n')
        r = self.chain("next", "TASK-1")
        self.assertEqual(r.returncode, 0, r.stderr)
        args = self.calls.read_text().splitlines()
        self.assertIn(f"{self.repo}/extra", args)
        self.assertIn("Bash(*HOOKRULE*)", args)
        self.assertIn("HOOKNOTE", args)

    def test_a_failing_hook_is_named_and_uses_up_no_session(self):
        self.chain("init", "TASK-1", "1", "BRIEF.md")
        (self.wt / "scripts/local").mkdir(parents=True, exist_ok=True)
        hook = self.wt / "scripts/local/xl-chain-hook.sh"
        for body in ('[ -d /nonexistent ] && note=x\n', 'note=$UNSET_NAME\n'):
            hook.write_text(body)
            r = self.chain("next", "TASK-1", session="a")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("xl-chain-hook.sh failed", r.stderr)
        hook.write_text("note=ok\n")
        self.assertEqual(self.chain("next", "TASK-1", session="a").returncode, 0)
        self.assertEqual(self.starts(), 1)

    def test_refuses_main_checkout_and_bad_input(self):
        (self.repo / "BRIEF.md").write_text("brief\n")
        self.assertIn("worktree", self.chain("init", "TASK-1", "2", "BRIEF.md", cwd=self.repo).stderr)
        self.assertNotEqual(self.chain("init", "TASK-1", "11", "BRIEF.md").returncode, 0)
        self.assertNotEqual(self.chain("next", "TASK-1").returncode, 0)
        self.assertEqual(self.starts(), 0)


FAKE = r"""#!/bin/sh
case "$1 $2" in
  "auth status") cat "$CLAUDE_CONFIG_DIR/who" ;;
  "agents --json") cat "ROOT/agents" ;;
  "stop "*) echo "$2" >>"ROOT/stopped"; [ -e "ROOT/stuck" ] || echo "[]" >"ROOT/agents" ;;
  --bg*) [ -e "ROOT/fail" ] && exit 1
    n=$(($(cat "ROOT/n" 2>/dev/null || echo 0) + 1)); echo $n >"ROOT/n"
    printf "%s\\n" "$@" >>"ROOT/calls"; env >"ROOT/env"
    printf "backgrounded \\033[1m0000000%s\\033[0m\\n" $n ;;
esac
"""


class OpenChain(XlChain):
    """Open mode; inherits the fenced tests so that both modes keep the same fences."""

    def setUp(self):
        super().setUp()
        fake = self.root / "bin" / "claude"
        fake.write_text(FAKE.replace("ROOT", str(self.root)))
        (self.wt / "scripts/local").mkdir(parents=True)
        (self.wt / "scripts/local/remaining-task-1.sh").write_text('cat "$(dirname "$0")/left"\n')
        self.left(50)
        self.state = self.repo / ".git/xl-chain/TASK-1"
        launchctl = self.root / "bin" / "launchctl"  # never the real one; "starts" a process that looks like the watcher
        launchctl.write_text(f"""#!/bin/bash
echo "$1" >>"{self.root}/launchctl"
[ "$1" = bootstrap ] && [ ! -e "{self.root}/nolaunch" ] || exit 1
(exec -a xl-watch sleep 30) >/dev/null 2>&1 &
echo $! >"{self.state}/watch.pid"
""")
        launchctl.chmod(0o755)
        self.addCleanup(self.kill_watcher)

    test_failed_start_gives_the_session_back = None  # other fake
    test_a_project_hook_adds_folders_rules_and_text = None
    test_a_failing_hook_is_named_and_uses_up_no_session = None
    test_maximum_is_fixed_and_enforced = None  # here a session id is recorded: only the current session continues

    def kill_watcher(self):
        pid = self.state / "watch.pid"
        if pid.exists():
            subprocess.run(["kill", pid.read_text().strip()], capture_output=True)
            pid.unlink()

    def launches(self):
        f = self.root / "launchctl"
        return f.read_text().split().count("bootstrap") if f.exists() else 0

    def left(self, n):
        (self.wt / "scripts/local/left").write_text(f"{n}\n")

    def open(self, **env):
        self.env.update(env)
        r = self.chain("init", "TASK-1", "open", "BRIEF.md")
        self.assertEqual(r.returncode, 0, r.stderr)

    def go(self, k):
        """Session k continues the chain."""
        return self.chain("next", "TASK-1", session=f"0000000{k}-aaaa" if k else None)

    def test_open_runs_past_ten_sessions_and_ends_at_zero(self):
        self.open()
        for k in range(9):
            self.left(50 - k)
            self.assertEqual(self.go(k).returncode, 0)
        self.left(0)
        r = self.go(9)
        self.assertEqual((r.returncode, self.starts()), (0, 9))
        self.assertTrue((self.state / "finished").exists())

    def test_three_sessions_without_progress_stop_the_chain(self):
        self.open()
        self.go(0)
        self.left(40)
        for k in (1, 2, 3):
            self.assertEqual(self.go(k).returncode, 0)
        self.assertIn("no progress", self.go(4).stderr)
        self.assertEqual(self.starts(), 4)
        self.left(30)
        self.assertNotEqual(self.go(4).returncode, 0)

    def test_sessions_cut_by_a_limit_count_softer(self):
        self.open()
        for k in range(5):
            self.assertEqual(self.go(k).returncode, 0, k)
            (self.state / f"started-{k + 1}/limit").write_text("1")
        self.assertIn("no progress", self.go(5).stderr)

    def test_a_count_that_goes_up_and_down_is_no_progress(self):
        self.open()
        codes = []
        for k in range(6):
            self.left(55 if k % 2 else 50)
            codes.append(self.go(k).returncode)
        self.assertEqual((codes[:3], self.starts()), ([0, 0, 0], 3))

    def test_without_a_session_id_only_an_explicit_replacement_starts(self):
        self.open()
        self.go(0)
        env = {k: v for k, v in self.env.items() if k != "CLAUDE_CODE_SESSION_ID"}
        r = subprocess.run(["bash", str(SCRIPT), "next", "TASK-1"], cwd=self.wt, env=env, capture_output=True, text=True)
        self.assertIn("XL_CHAIN_AFTER=1", r.stderr)
        self.assertEqual(self.starts(), 1)

    def test_finished_is_final(self):
        self.open()
        self.left(0)
        self.go(0)
        self.left(5)
        self.assertIn("finished", self.go(0).stderr)
        self.assertEqual(self.starts(), 0)

    def test_open_needs_a_counter(self):
        self.left("many")
        self.assertIn("open count", self.chain("init", "TASK-1", "open", "BRIEF.md").stderr)

    def test_replaced_session_cannot_start_another(self):
        self.open()
        self.go(0)
        self.env["XL_CHAIN_AFTER"] = "1"
        self.assertEqual(self.go(0).returncode, 0)
        self.assertNotIn("XL_CHAIN_AFTER", (self.root / "env").read_text())
        self.assertIn("newest", self.go(0).stderr)
        del self.env["XL_CHAIN_AFTER"]
        self.assertIn("only the current session", self.go(1).stderr)

    def test_account_is_pinned_and_parent_login_removed(self):
        config = self.root / "config"
        config.mkdir()
        self.env["ANTHROPIC_API_KEY"] = "parent"
        who = config / "who"
        who.write_text('{"loggedIn": false}')
        self.env["XL_CHAIN_CONFIG_DIR"] = str(config)
        self.assertIn("claude auth login", self.chain("init", "TASK-1", "open", "BRIEF.md").stderr)
        who.write_text('{"loggedIn": true, "email": "a@example.org", "orgId": "1"}')
        self.open()
        self.assertEqual(self.go(0).returncode, 0)
        env = (self.root / "env").read_text()
        self.assertIn(f"CLAUDE_CONFIG_DIR={config}", env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", env)
        self.assertNotIn("a@example.org", "".join(f.read_text() for f in self.state.iterdir() if f.is_file()))
        who.write_text('{"loggedIn": true, "email": "b@example.org", "orgId": "1"}')
        self.assertIn("not the one", self.go(1).stderr)
        self.assertEqual(self.starts(), 1)

    def test_main_checkout_only_on_its_own_branch(self):
        (self.repo / "BRIEF.md").write_text("brief\n")
        self.env["XL_CHAIN_IN_CHECKOUT"] = "1"
        self.git("branch", "-M", "main")
        self.assertIn("branch of its own", self.chain("init", "TASK-1", "2", "BRIEF.md", cwd=self.repo).stderr)
        self.git("switch", "-qc", "chain")
        self.env["XL_CHAIN_CONTEXT"] = "90000"
        self.assertEqual(self.chain("init", "TASK-1", "2", "BRIEF.md", cwd=self.repo).returncode, 0)
        del self.env["XL_CHAIN_IN_CHECKOUT"]
        self.assertEqual(self.chain("next", "TASK-1", cwd=self.repo).returncode, 0)
        self.assertIn('{"worktree":{"bgIsolation":"none"},"env":{"CONTEXT_WARN_TOKENS":"90000"}}', (self.root / "calls").read_text())
        self.git("switch", "-q", "main")
        self.assertNotEqual(self.chain("next", "TASK-1", cwd=self.repo).returncode, 0)
        self.assertEqual(self.starts(), 1)

    # watcher

    LIMIT = {"type": "assistant", "isSidechain": False, "error": "rate_limit", "timestamp": "2026-12-28T01:45:56.149Z",
             "quotaLimits": {"status": "rejected", "resetsAt": 2_000_000_000, "rateLimitType": "five_hour"}}

    def watch(self, *rows, state="blocked", simulate=None):
        self.open()
        self.go(0)
        config = self.root / "home"
        self.log = config / "projects/p/00000001-aaaa.jsonl"
        self.log.parent.mkdir(parents=True)
        self.write(*rows)
        (self.root / "agents").write_text(json.dumps([{"sessionId": "00000001-aaaa", "state": state}]))
        return xl_watch.Watch("TASK-1", self.wt, self.state, {**self.env, "CLAUDE_CONFIG_DIR": str(config)}, simulate)

    def write(self, *rows):
        self.log.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def test_limit_waits_for_the_reset_then_starts_one_session(self):
        w = self.watch({"type": "user"}, self.LIMIT, {"type": "last-prompt"})
        for now in (1_999_990_000, 2_000_000_200):
            self.assertIsNone(w.step(now))
        self.assertEqual(self.starts(), 1)
        self.assertIsNone(w.step(2_000_000_301))
        self.assertEqual(self.starts(), 2)
        self.assertEqual((self.root / "stopped").read_text().split(), ["00000001"])

    def test_session_that_went_on_by_itself_is_left_alone(self):
        w = self.watch(self.LIMIT)
        w.step(1_999_990_000)
        self.write(self.LIMIT, {"type": "user"}, {"type": "assistant"})
        os.utime(self.log, (2_000_000_200, 2_000_000_200))
        self.assertIsNone(w.step(2_000_000_301))
        self.assertEqual(self.starts(), 1)
        self.assertFalse((self.state / "started-1/limit").exists())

    def test_a_subagent_limit_is_not_the_sessions_limit(self):
        self.watch({**self.LIMIT, "isSidechain": True})
        self.assertIsNone(xl_watch.limit_reset(self.log))

    def test_lost_session_is_replaced_and_a_working_one_is_not(self):
        w = self.watch({"type": "assistant"}, state="working")
        later = self.log.stat().st_mtime + 901
        self.assertIsNone(w.step(later))
        self.assertEqual(self.starts(), 1)
        (self.root / "agents").write_text("[]")
        self.assertIsNone(w.step(later - 60))
        self.assertEqual(self.starts(), 1)
        w.step(later)
        self.assertEqual(self.starts(), 2)

    def test_session_waiting_for_an_answer_stops_the_chain(self):
        w = self.watch({"type": "assistant"}, state="blocked")
        self.assertIn("waits for an answer", w.step(self.log.stat().st_mtime + 901))
        self.assertTrue((self.state / "stop").exists())

    def test_hung_session_is_replaced_after_hours(self):
        w = self.watch({"type": "assistant"}, state="working")
        w.step(self.log.stat().st_mtime + xl_watch.HUNG + 1)
        self.assertEqual(self.starts(), 2)

    def test_no_second_session_while_the_old_one_does_not_stop(self):
        w = self.watch(self.LIMIT, state="working")
        (self.root / "stuck").write_text("")
        w.step(2_000_000_301)
        self.assertEqual(self.starts(), 1)
        (self.root / "stuck").unlink()
        w.step(2_000_000_361)
        self.assertEqual(self.starts(), 2)

    def test_limit_without_reset_time_is_retried_after_an_hour(self):
        w = self.watch({**self.LIMIT, "quotaLimits": None})
        self.assertEqual(xl_watch.limit_reset(self.log), 1798422356.149 + 3600)
        self.assertIsNone(w.step(1798422356 + 3000))
        self.assertEqual(self.starts(), 1)

    def test_failed_start_is_retried_before_the_chain_stops(self):
        w = self.watch(self.LIMIT)
        (self.root / "fail").write_text("")
        now = 2_000_000_301
        self.assertIsNone(w.step(now))
        self.assertFalse((self.state / "stop").exists())
        (self.root / "fail").unlink()
        self.assertIsNone(w.step(now + 30))
        self.assertEqual(self.starts(), 1)
        w.step(now + 61)
        self.assertEqual(self.starts(), 2)

    def test_start_that_keeps_failing_stops_the_chain(self):
        w = self.watch(self.LIMIT)
        (self.root / "fail").write_text("")
        ends = [w.step(2_000_000_301 + 3601 * i) for i in range(len(xl_watch.RETRY) + 1)]
        self.assertEqual(ends[:-1], [None] * len(xl_watch.RETRY))
        self.assertIn("did not start", ends[-1])

    def test_simulated_limit(self):
        w = self.watch({"type": "assistant"}, state="working", simulate=120)
        now = self.log.stat().st_mtime
        w.step(now)
        self.assertIsNone(w.step(now + 60))
        self.assertEqual(self.starts(), 1)
        w.step(now + 121)
        self.assertEqual(self.starts(), 2)

    def test_next_starts_the_watcher_once_and_again_after_it_died(self):
        self.open()
        self.go(0)
        self.assertEqual(self.launches(), 1)
        self.assertIn("watcher: running", self.chain("status", "TASK-1").stdout)
        plist = plistlib.loads((self.state / "watcher.plist").read_bytes())
        self.assertEqual(plist["ProgramArguments"][-1], "TASK-1")
        self.assertEqual(plist["WorkingDirectory"], str(self.wt))
        self.go(1)
        self.assertEqual(self.launches(), 1)
        self.kill_watcher()
        self.assertIn("NOT RUNNING", self.chain("status", "TASK-1").stdout)
        self.go(2)
        self.assertEqual(self.launches(), 2)

    def test_watch_starts_it_by_hand_and_not_after_the_end(self):
        self.open()
        self.assertEqual(self.chain("watch", "TASK-1").returncode, 0)
        self.assertIn("already running", self.chain("watch", "TASK-1").stdout)
        self.assertEqual(self.launches(), 1)
        self.kill_watcher()
        self.chain("stop", "TASK-1", "user pause")
        self.assertNotEqual(self.chain("watch", "TASK-1").returncode, 0)

    def test_a_watcher_that_does_not_start_is_reported(self):
        self.open()
        (self.root / "nolaunch").touch()
        r = self.go(0)
        self.assertEqual(r.returncode, 0)
        self.assertIn("WARNING, the watcher did not start", r.stderr)
        self.assertEqual(self.starts(), 1)

    def test_pause_lets_the_session_finish_and_resume_goes_on_once(self):
        self.open()
        self.assertNotEqual(self.chain("pause", "TASK-1").returncode, 0)  # nothing started yet
        self.go(0)
        self.chain("pause", "TASK-1")
        r = self.go(1)
        self.assertEqual((r.returncode, self.starts()), (0, 1))
        self.assertIn("paused by the user", r.stdout)
        self.assertIn("PAUSED", self.chain("status", "TASK-1").stdout)
        self.kill_watcher()  # it ends itself in a pause
        self.assertNotEqual(self.chain("watch", "TASK-1").returncode, 0)
        r = self.chain("resume", "TASK-1", cwd=self.repo, session="typist")
        self.assertEqual((r.returncode, self.starts(), self.launches()), (0, 2, 2), r.stderr)
        self.assertNotEqual(self.chain("resume", "TASK-1").returncode, 0)
        self.assertNotIn("typist", (self.state / "callers").read_text() if (self.state / "callers").exists() else "")
        self.assertEqual(self.go(2).returncode, 0)
        self.assertEqual(self.starts(), 3)

    def test_resume_while_the_session_still_works_starts_only_the_watcher(self):
        self.open()
        self.go(0)
        self.chain("pause", "TASK-1")
        self.kill_watcher()
        self.assertEqual(self.chain("resume", "TASK-1").returncode, 0)
        self.assertEqual((self.starts(), self.launches()), (1, 2))
        self.go(1)
        self.assertEqual(self.starts(), 2)

    def test_resume_that_cannot_start_stays_paused(self):
        self.open()
        self.go(0)
        self.chain("pause", "TASK-1")
        self.go(1)
        (self.wt / "scripts/local/left").write_text("broken")
        self.assertNotEqual(self.chain("resume", "TASK-1").returncode, 0)
        self.assertTrue((self.state / "paused").exists())

    def test_watcher_ends_in_a_pause(self):
        w = self.watch({"type": "assistant"}, state="stopped")
        self.chain("pause", "TASK-1")
        self.assertIn("paused", w.step(self.log.stat().st_mtime + 9999))
        self.assertEqual(self.starts(), 1)

    def test_notes_are_kept_and_named_in_the_prompt(self):
        self.open()
        self.chain("note", "TASK-1", "first WP19")
        self.assertIn("first WP19", self.chain("status", "TASK-1").stdout)
        self.go(0)
        self.assertIn(f"{self.state}/notes", self.calls.read_text())

    def test_watcher_ends_with_the_chain(self):
        w = self.watch({"type": "assistant"})
        self.chain("stop", "TASK-1", "user pause")
        self.assertIn("user pause", w.step(0))


class WithoutLaunchctl(unittest.TestCase):
    """Linux: no launchd, xl-watch.py runs as a plain detached process and xl-chain.sh says so."""

    def test_watch_starts_a_detached_process_and_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            tools = root / "bin"
            tools.mkdir()
            for name in ("bash", "git", "ps", "find", "wc", "tr", "cat", "date", "grep", "sleep", "cksum", "cut",
                         "dirname", "basename", "mkdir", "rm", "id", "uname", "head", "tail", "sed", "touch", "mv", "rmdir", "caffeinate"):
                if shutil.which(name):  # caffeinate: macOS only
                    (tools / name).symlink_to(shutil.which(name))
            (tools / "python3").symlink_to(sys.executable)
            repo, wt = root / "repo", root / "wt"
            repo.mkdir()
            env = {**os.environ, "PATH": str(tools)}
            for args in (("init", "-q"), ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i",
                                          "--allow-empty"), ("worktree", "add", "-q", str(wt), "-b", "c")):
                subprocess.run(["git", "-C", str(repo), *args], check=True)
            (wt / "scripts/local").mkdir(parents=True)
            (wt / "scripts/local/remaining-task-1.sh").write_text("echo 3\n")
            (wt / "BRIEF.md").write_text("brief\n")

            def chain(*args):
                return subprocess.run(["bash", str(SCRIPT), *args], cwd=wt, env=env, capture_output=True, text=True,
                                      timeout=60)

            self.assertEqual(chain("init", "TASK-1", "open", "BRIEF.md").returncode, 0)
            r = chain("watch", "TASK-1")
            pid = repo / ".git/xl-chain/TASK-1/watch.pid"
            try:
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("no launchctl", r.stderr)
                self.assertIn("watcher: running", chain("status", "TASK-1").stdout)
            finally:
                if pid.exists():
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(int(pid.read_text()), signal.SIGKILL)


if __name__ == "__main__":
    shard.main()
