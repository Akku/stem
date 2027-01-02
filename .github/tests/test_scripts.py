#!/usr/bin/env python3
"""Fixture tests for STEM scripts (STEM maintenance only; run by stem-check.py or directly: python3 .github/tests/test_scripts.py).
Each test builds its own sandbox repository or transcript folder in a temp dir, so nothing depends on the real project."""
import json, os, pathlib, re, runpy, shutil, socket, subprocess, sys, tempfile, time, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
SCRIPTS = ROOT / "scripts"
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def run(cmd, cwd, env=None, stdin=None):
    e = dict(os.environ, **GIT_ENV, **(env or {}))
    return subprocess.run(cmd, cwd=cwd, env=e, input=stdin, capture_output=True, text=True)


def assistant(model, tokens, sidechain=False, content=None, ts="2026-10-20T10:00:00Z"):
    return {"type": "assistant", "timestamp": ts, "isSidechain": sidechain,
            "message": {"model": model, "content": content or [], "usage": {"input_tokens": tokens, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 10}}}


def write_jsonl(path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class StrictGitIdentity(Sandbox):
    """TASK-386: shards run without an auto-detected git identity, as in CI."""
    def test_raw_commit_without_identity_fails_but_explicit_identity_works(self):
        sys.path.insert(0, str(ROOT / ".github")); import check_select
        base = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR", "GIT_COMMITTER", "GIT_CONFIG"))}
        env = check_select.strict_git_env(base)
        subprocess.run(["git", "init", "-q"], cwd=self.tmp, env=env, check=True)
        bad = subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "x"], cwd=self.tmp, env=env, capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0, "raw commit must fail without identity")
        ok = subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "x"], cwd=self.tmp, env=dict(env, **GIT_ENV), capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)


class ContextCheck(Sandbox):
    def check(self, records, env=None):
        t = self.tmp / "t.jsonl"; write_jsonl(t, records)
        return run([sys.executable, str(SCRIPTS / "context-check.py"), "--transcript", str(t)], self.tmp, {"TMPDIR": str(self.tmp), **(env or {})})

    def test_silent_below_threshold(self):
        r = self.check([assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 30000)])
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_notice_above_floor_relative_threshold(self):
        # first turn 10k -> threshold 130k (fixed floor beats first + 50k); current 140k
        self.assertEqual(self.check([assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 125000)]).stdout, "")
        r = self.check([assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 140000)])
        self.assertIn("CONTEXT NOTICE", r.stdout)
        self.assertIn("threshold 130k", r.stdout)
        self.assertIn("interrupt it at a sensible point", r.stdout)
        urgent = self.check([assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 205000)])
        self.assertIn("interrupt your work at the next sensible point", urgent.stdout)  # claude-*-5-x: 1M window (TASK-418)
        old = self.check([assistant("claude-sonnet-4-6", 150000), assistant("claude-sonnet-4-6", 185000)])
        self.assertIn("threshold 180k", old.stdout)  # older 200k model: at most 90 % of the window

    def test_subagent_records_are_ignored(self):
        r = self.check([assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 190000, sidechain=True)])
        self.assertEqual(r.stdout, "")

    def test_start_plus_growth_beats_floor_and_urgent_waits_for_200k(self):
        m = "claude-opus-5-5[1m]"
        self.assertIn("threshold 150k", self.check([assistant(m, 100000), assistant(m, 151000)]).stdout)
        self.assertNotIn("interrupt your work", self.check([assistant(m, 30000), assistant(m, 199000)]).stdout)  # 1.5x 130k = 195k < 200k
        self.assertIn("interrupt your work", self.check([assistant(m, 30000), assistant(m, 201000)]).stdout)

    def test_unknown_model_uses_floor(self):
        low = self.check([assistant("other-model", 40000), assistant("other-model", 120000)])
        high = self.check([assistant("other-model", 40000), assistant("other-model", 110000)], env={"CONTEXT_WARN_TOKENS": "100000"})
        self.assertEqual(low.stdout, "")
        self.assertIn("threshold 100k", high.stdout)

    def test_bad_input_is_silent(self):
        r = run([sys.executable, str(SCRIPTS / "context-check.py"), "--transcript", str(self.tmp / "missing.jsonl")], self.tmp, {"TMPDIR": str(self.tmp)})
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin="not json")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_hook_mode_notices_once(self):
        t = self.tmp / "t.jsonl"; write_jsonl(t, [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 140000)])
        hook = lambda: run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin=json.dumps({"transcript_path": str(t), "session_id": "s1"})).stdout
        self.assertIn("CONTEXT NOTICE", hook())
        self.assertEqual(hook(), "")  # same size: no second notice

    def test_silent_in_a_subagent_and_still_due_in_the_main_session(self):
        t = self.tmp / "t.jsonl"; write_jsonl(t, [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 210000)])
        data = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "transcript_path": str(t), "session_id": "sub"}
        hook = lambda **extra: run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin=json.dumps(dict(data, **extra))).stdout
        self.assertEqual(hook(agent_id="a1", agent_type="seeker"), ""); self.assertIn("CONTEXT NOTICE", hook())

    def test_post_tool_use_delivers_json_context_once_per_level(self):
        t = self.tmp / "t.jsonl"; write_jsonl(t, [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 140000)])
        hook = lambda: run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin=json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Bash", "transcript_path": str(t), "session_id": "pt"})).stdout
        out = json.loads(hook())["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse"); self.assertIn("CONTEXT NOTICE", out["additionalContext"])
        self.assertEqual(hook(), "")  # same level: silent
        write_jsonl(t, [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 210000)])
        self.assertIn("Do not wait", json.loads(hook())["hookSpecificOutput"]["additionalContext"])  # urgent level once more
        self.assertEqual(hook(), "")

    def test_post_tool_use_silent_below_threshold_and_on_bad_input(self):
        t = self.tmp / "t.jsonl"; write_jsonl(t, [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 60000)])
        r = run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin=json.dumps({"hook_event_name": "PostToolUse", "transcript_path": str(t), "session_id": "q"}))
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        r = run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin=json.dumps({"hook_event_name": "PostToolUse", "transcript_path": str(self.tmp / "none.jsonl"), "session_id": "q"}))
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_post_tool_context_wiring(self):
        c = json.loads((ROOT / ".claude/settings.json").read_text())["hooks"]; x = json.loads((ROOT / ".codex/hooks.json").read_text())["hooks"]
        self.assertTrue(any("context-check.py" in h["command"] for e in c["PostToolUse"] for h in e["hooks"]))
        self.assertEqual(len(x["PostToolUse"]), 1)
        group = x["PostToolUse"][0]
        self.assertEqual(group["matcher"], "^(Bash|apply_patch)$")
        self.assertIn("context-check.py", group["hooks"][0]["command"])

    def test_old_warning_marker_survives_update(self):
        old = self.tmp / "agent-logs" / "ctx-live"
        old.parent.mkdir(exist_ok=True)
        old.write_text("1")
        log = self.tmp / "live.jsonl"
        def hook(n):
            write_jsonl(log, [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", n)])
            return run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)},
                       stdin=json.dumps(dict(session_id="live", hook_event_name="PostToolUse", transcript_path=str(log)))).stdout
        self.assertEqual(hook(140000), "")
        self.assertIn("Do not wait", hook(210000))
        self.assertEqual(hook(210000), "")

    def test_codex_old_wrapper_marker_suppresses_duplicate_hook(self):
        old = self.tmp / "agent-logs" / "ctx-rolloutdatelive"
        old.parent.mkdir(exist_ok=True)
        old.write_text("2")
        log = self.tmp / "rollout-date-live.jsonl"
        write_jsonl(log, [{"payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": n}}}}
                          for n in (10000, 210000)])
        event = dict(session_id="live", hook_event_name="PostToolUse", transcript_path=str(log))
        p = run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin=json.dumps(event))
        self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_codex_parallel_hooks_and_wrapper_share_levels(self):
        log = self.tmp / "sessions" / "rollout-date-thread123.jsonl"
        log.parent.mkdir()
        env = dict(os.environ, TMPDIR=str(self.tmp), CODEX_HOME=str(self.tmp), CODEX_THREAD_ID="thread123")
        cmd = [sys.executable, str(SCRIPTS / "context-check.py")]
        tc = lambda n: {"payload": {"type": "token_count", "info": {"last_token_usage": {"total_tokens": n}}}}
        def start(tool):
            p = subprocess.Popen(cmd, cwd=self.tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            p.stdin.write(json.dumps(dict(session_id="thread123", hook_event_name="PostToolUse", tool_name=tool, transcript_path=str(log))))
            p.stdin.close()
            return p
        for n in (140000, 210000):
            write_jsonl(log, [tc(10000), tc(n)])
            jobs = [start(tool) for tool in ("Bash", "apply_patch", "Bash")]
            self.assertEqual([p.wait(timeout=10) for p in jobs], [0, 0, 0])
            replies = [p.stdout.read() for p in jobs]
            for p in jobs: p.stdout.close()
            self.assertEqual(sum(bool(x) for x in replies), 1)
            self.assertIn("CONTEXT NOTICE", json.loads("".join(replies))["hookSpecificOutput"]["additionalContext"])
            self.assertEqual(run(cmd + ["--auto", "--notice-only"], self.tmp, env).stdout, "")
        self.assertIn("Do not wait", run(cmd + ["--auto"], self.tmp, env).stdout)
        env["CODEX_THREAD_ID"] = "missing"
        self.assertEqual(run(cmd + ["--auto"], self.tmp, env).stdout, "")

    # TASK-672: the notice comes again after a compaction. Synthetic logs; sizes as measured in real ones (first usage record up to
    # 520 KB behind the start, next one 0.5 to 4 MB behind a compaction).
    FILLER = (json.dumps({"type": "attachment", "text": "x" * 1000}) + "\n") * 600
    CLAUDE = (lambda n: assistant("claude-opus-5-5", n), {"type": "system", "subtype": "compact_boundary"})
    CODEX = (lambda n: {"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": n}, "model_context_window": 400000}}},
             {"type": "compacted", "payload": {"message": ""}})

    def growing_log(self, sid):
        """step(records or raw text) appends to the session log, runs the hook and returns its notice."""
        log = self.tmp / (sid + ".jsonl"); log.touch()
        def step(*parts, event="PostToolUse"):
            with log.open("a") as f:
                for x in parts: f.write(x if isinstance(x, str) else json.dumps(x, separators=(",", ":")) + "\n")
            r = run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)},
                    stdin=json.dumps({"hook_event_name": event, "tool_name": "Read", "session_id": sid, "transcript_path": str(log)}))
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            return r.stdout
        return step

    def notices_again_after_compaction(self, use, compact):
        step = self.growing_log("11111111-1111-1111-1111-111111111111")
        self.assertIn("CONTEXT NOTICE", step(use(80000), use(140000)))
        self.assertIn("Do not wait", step(use(210000)))
        self.assertEqual(step(use(220000)), "")
        for n in (1, 2):
            with self.subTest(compaction=n):
                self.assertEqual(step(compact, event="UserPromptSubmit"), "", "usage from before the compaction is out of date")
                self.assertEqual(step(self.FILLER), "")
                self.assertEqual(step(use(115000)), "")
                self.assertIn("CONTEXT NOTICE", step(use(140000)))
                self.assertEqual(step(use(141000)), "", "one notice per level")
                self.assertIn("Do not wait", step(use(210000)))
                self.assertEqual(step(use(211000)), "", "one urgent notice")

    def test_claude_notices_again_after_compaction(self):
        self.notices_again_after_compaction(*self.CLAUDE)

    def test_codex_notices_again_after_compaction(self):
        self.notices_again_after_compaction(*self.CODEX)

    def test_only_a_real_compaction_of_the_main_session_counts(self):
        use, compact = self.CLAUDE
        step = self.growing_log("quoted")
        self.assertIn("CONTEXT NOTICE", step(use(80000), use(140000)))
        quoted = {"type": "user", "message": {"content": '"subtype":"compact_boundary" "type":"compacted"'}}
        self.assertEqual(step(quoted, dict(compact, isSidechain=True), use(141000)), "")

    def test_session_start_is_found_behind_400_kb(self):
        for name, (use, _) in (("claude", self.CLAUDE), ("codex", self.CODEX)):
            with self.subTest(name):
                self.assertIn("session started at 80k", self.growing_log("start" + name)(self.FILLER, use(80000), use(140000)))

    def test_codex_log_uses_window_from_log(self):
        tc = lambda n, w: {"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": n, "total_tokens": n + 5}, "model_context_window": w}}}
        low = self.check([tc(20000, 475000), tc(125000, 475000)])
        high = self.check([tc(20000, 475000), tc(135000, 475000)])
        small = self.check([tc(20000, 128000), tc(120000, 128000)])
        self.assertEqual(low.stdout, "")
        self.assertIn("threshold 130k", high.stdout)
        self.assertIn("threshold 115k", small.stdout)  # at most 90 % of a known window

    def test_codex_desktop_log_falls_back_to_total_tokens(self):
        tc = lambda n: {"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 0, "total_tokens": n}, "model_context_window": None}}}
        r = self.check([tc(20000), tc(140000)])
        self.assertIn("threshold 130k", r.stdout)

    def test_auto_finds_codex_log_and_reports_below_threshold(self):
        log = self.tmp / "codex" / "sessions" / "2026" / "rollout-x-abc123.jsonl"; log.parent.mkdir(parents=True)
        write_jsonl(log, [{"type": "event_msg", "payload": {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 30000}, "model_context_window": 475000}}}])
        r = run([sys.executable, str(SCRIPTS / "context-check.py"), "--auto"], self.tmp, {"TMPDIR": str(self.tmp), "CODEX_HOME": str(self.tmp / "codex"), "CODEX_THREAD_ID": "abc123"})
        self.assertIn("context check: about 30k tokens, threshold 130k", r.stdout)

    def test_auto_finds_claude_transcript_of_cwd(self):
        work = self.tmp / "my.proj"; work.mkdir()
        d = self.tmp / "claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(work.resolve())); d.mkdir(parents=True)
        write_jsonl(d / "s.jsonl", [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 140000)])
        r = run([sys.executable, str(SCRIPTS / "context-check.py"), "--auto"], work, {"TMPDIR": str(self.tmp), "CLAUDE_CONFIG_DIR": str(self.tmp / "claude"), "CODEX_THREAD_ID": "", "CLAUDE_CODE_SESSION_ID": ""})
        self.assertIn("CONTEXT NOTICE", r.stdout)
        self.assertIn("fresh session", r.stdout)
        self.assertIn("this notice authorizes the start", r.stdout)  # TASK-619
        self.assertIn("as the last call, also without asking", r.stdout)  # TASK-622
        self.assertNotIn("only if authorized", r.stdout)
        self.assertNotIn("Inside an approved batch do it without asking", r.stdout)

    def test_auto_notice_from_other_directory_uses_own_session_transcript(self):  # TASK-422 AC#1, AC#2
        home, other = self.tmp / "claude" / "projects", self.tmp / "wt"; other.mkdir()
        proj = home / "-proj"; proj.mkdir(parents=True)
        write_jsonl(proj / "mine-1.jsonl", [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 140000)])
        write_jsonl(proj / "other-2.jsonl", [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 20000)])
        os.utime(proj / "mine-1.jsonl", (1, 1))  # the parallel session's transcript is newer
        env = {"TMPDIR": str(self.tmp), "CLAUDE_CONFIG_DIR": str(self.tmp / "claude"), "CODEX_THREAD_ID": ""}
        r = run([sys.executable, str(SCRIPTS / "context-check.py"), "--auto", "--notice-only"], other, {**env, "CLAUDE_CODE_SESSION_ID": "mine-1"})
        self.assertIn("CONTEXT NOTICE", r.stdout)
        r = run([sys.executable, str(SCRIPTS / "context-check.py"), "--auto", "--notice-only"], other, {**env, "CLAUDE_CODE_SESSION_ID": "unknown-9"})
        self.assertEqual(r.stdout, "")  # no id match and no transcript for the cwd: silent

class ContextReport(Sandbox):
    def report(self, records, *args, cwd=None):
        d = self.tmp / "transcripts"; d.mkdir(exist_ok=True)
        write_jsonl(d / "abcdef12-session.jsonl", records)
        return run([sys.executable, str(SCRIPTS / "context-report.py"), *args, str(d)], cwd or self.tmp)

    def test_empty_folder_not_evaluable(self):
        d = self.tmp / "none"; d.mkdir()
        self.assertIn("not evaluable", run([sys.executable, str(SCRIPTS / "context-report.py"), str(d)], self.tmp).stdout)

    def test_brief_counts_turns_and_models(self):
        r = self.report([assistant("claude-sonnet-5-5", 1000), assistant("claude-sonnet-5-5", 2000)], "--brief")
        self.assertIn("sessions=1 turns=2", r.stdout)
        self.assertIn("models=claude-sonnet-5-5", r.stdout)

    def test_by_model_splits_tokens_prices_and_keeps_unknown(self):
        def rec(model, tok):
            r = assistant(model, tok); r["message"]["usage"]["output_tokens"] = 1000
            if model is None: del r["message"]["model"]
            return r
        r = self.report([rec("claude-sonnet-5-5", 100), rec("claude-opus-5-5", 100), rec("claude-fable-5-2", 100), rec(None, 100)], "--by-model", "--tasks", "2")
        for name in ("claude-sonnet-5-5:", "claude-opus-5-5:", "claude-fable-5-2:", "unknown:"):
            self.assertIn(name, r.stdout)
        self.assertIn("dated 2026-11-19", r.stdout)
        self.assertRegex(r.stdout, r"claude-fable-5-2: .*est cost n/a")
        self.assertRegex(r.stdout, r"unknown: .*est cost n/a")
        self.assertRegex(r.stdout, r"claude-sonnet-5-5: .*est cost \$0\.0[0-9] \| per accepted task: .*output 500")

    def test_since_filters_old_records(self):
        r = self.report([assistant("claude-sonnet-5-5", 1000, ts="2026-01-01T00:00:00Z")], "--brief", "--since", "2026-06-01")
        self.assertIn("not evaluable", r.stdout)

    def test_since_iso_utc_without_seconds_limits_totals_and_carried_results(self):
        late = [{"type": "tool_use", "id": "2", "name": "Bash", "input": {"command": "late cmd"}}]
        early = [{"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "early cmd"}}]
        res = lambda i: {"type": "user", "timestamp": "2026-11-03T15:%02d:30Z" % (9 if i == "1" else 11), "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": "x" * 4000}]}}
        recs = [assistant("m", 1, ts="2026-11-03T15:09:00Z", content=early), res("1"),
                assistant("m", 1, ts="2026-11-03T15:10:20Z", content=late), res("2"), assistant("m", 1, ts="2026-11-03T15:12:00Z")]
        r = self.report(recs, "--since", "2026-11-03T15:10Z")
        self.assertIn("window (UTC): 2026-11-03T15:10:00 .. now", r.stdout)
        self.assertIn("assistant turns: 2", r.stdout)
        self.assertIn("Bash:late cmd", r.stdout)
        self.assertNotIn("early", r.stdout)

    def test_brief_counts_typed_user_messages_only(self):
        typed = {"type": "user", "timestamp": "2026-11-03T15:09:00Z", "message": {"content": "hello"}}
        text = {"type": "user", "timestamp": "2026-11-03T15:09:01Z", "message": {"content": [{"type": "text", "text": "hi"}]}}
        res = {"type": "user", "timestamp": "2026-11-03T15:09:02Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "1", "content": "x"}]}}
        r = self.report([typed, text, res, assistant("m", 1)], "--brief")
        self.assertIn("user_msgs=2", r.stdout)

    def test_brief_notices_followed_and_not_followed(self):
        # TASK-593: a notice is followed when no later commit names a task outside the first post-notice commit's ids
        def commit(msg, i): return assistant("m", 1, content=[{"type": "tool_use", "id": i, "name": "Bash", "input": {"command": "git commit -m \"%s\"" % msg}}])
        notice = {"type": "user", "timestamp": "2026-10-20T10:00:00Z", "message": {"content": [{"type": "tool_result", "tool_use_id": "x",
                  "content": "CONTEXT NOTICE (run.sh): the context holds about 140k tokens (threshold 130k)"}]}}
        hook = {"type": "attachment", "timestamp": "2026-10-20T10:00:00Z", "attachment": {"content": "CONTEXT NOTICE (hook): the context holds about 150k tokens"}}
        d = self.tmp / "transcripts"; d.mkdir()
        write_jsonl(d / "a1.jsonl", [commit("TASK-1: a", "1"), notice, commit("TASK-2, TASK-3: b", "2"), commit("TASK-3: c", "3")])  # followed
        write_jsonl(d / "b2.jsonl", [hook, commit("TASK-4: a", "4"), commit("TASK-5: next task", "5")])  # not followed
        write_jsonl(d / "c3.jsonl", [assistant("m", 1, content=[{"type": "text", "text": "CONTEXT NOTICE (hook): the context holds about 1k"}])])  # quoted, no notice
        r = run([sys.executable, str(SCRIPTS / "context-report.py"), "--brief", str(d)], self.tmp)
        self.assertIn("notices=2 notices_followed=1", r.stdout)

    def test_brief_cache_read_median_and_largest_session_share(self):
        def sess(cr):
            a = assistant("m", 1); a["message"]["usage"]["cache_read_input_tokens"] = cr; return [a]
        d = self.tmp / "transcripts"; (d / "c3" / "subagents").mkdir(parents=True)
        for name, cr in (("a1", 100), ("b2", 300), ("c3", 600)): write_jsonl(d / (name + ".jsonl"), sess(cr))
        write_jsonl(d / "c3" / "subagents" / "agent.jsonl", sess(9000))  # subagents do not count as sessions here
        r = run([sys.executable, str(SCRIPTS / "context-report.py"), "--brief", str(d)], self.tmp)
        self.assertIn("cache_read_median_session=300 top_session_share=60 ", r.stdout)

    def test_since_unparsable_stops(self):
        r = self.report([assistant("m", 1)], "--since", "yesterday")
        self.assertNotEqual(0, r.returncode)
        self.assertIn("cannot parse time", r.stderr)

    def test_cost_counts_window_main_thread_tool_calls_and_utc_bounds(self):
        tool = [{"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "ls"}}, {"type": "tool_use", "id": "2", "name": "Read", "input": {}}]
        d = self.tmp / "transcripts"; (d / "abcdef12-session" / "subagents").mkdir(parents=True)
        write_jsonl(d / "abcdef12-session.jsonl", [assistant("m", 1, ts="2026-10-20T09:59:59.5Z", content=tool),
                                                   assistant("m", 1, ts="2026-10-20T10:00:00.1Z", content=tool),
                                                   assistant("m", 1, ts="2026-10-20T10:30:00Z"),
                                                   assistant("m", 1, ts="2026-10-20T10:31:00Z", sidechain=True, content=tool),
                                                   assistant("m", 1, ts="2026-10-20T11:00:01Z", content=tool)])
        write_jsonl(d / "abcdef12-session" / "subagents" / "agent-1.jsonl", [assistant("m", 1, ts="2026-10-20T10:10:00Z", content=tool)])
        r = run([sys.executable, str(SCRIPTS / "context-report.py"), "--cost", "--main-only", "--since", "2026-10-20T10:00:00Z", "--until", "2026-10-20T11:00:00Z", str(d)], self.tmp)
        self.assertTrue(r.stdout.strip().startswith("turns=2 tool_calls=2 cache_read=0 output=20 est_cost_usd="), r.stdout)
        self.assertRegex(r.stdout.strip(), r"est_cost_usd=(\d+\.\d\d|n/a)$")  # local-time --since would shift this window

    def test_cost_line_has_weighted_estimate_and_n_a_for_unknown_model(self):
        for model, want in (("claude-sonnet-5-5", "est_cost_usd=3.00"), ("mystery-model", "est_cost_usd=n/a")):
            d = self.tmp / model; d.mkdir()
            write_jsonl(d / "abcdef12-session.jsonl", [assistant(model, 1000000)])
            r = run([sys.executable, str(SCRIPTS / "context-report.py"), "--cost", "--main-only", str(d)], self.tmp)
            self.assertTrue(r.stdout.strip().endswith(want), r.stdout)

    def test_rule_load_via_sed_and_skill_read_are_detected(self):
        cmd = "ID=R-VERIFY; sed -n \"/<!-- RULE:${ID}:START -->/,/<!-- RULE:${ID}:END -->/p\" docs/agent/OPERATING_MODEL.md"
        sed_only = "sed -n '/<!-- RULE:R-REVIEW:START -->/,/<!-- RULE:R-REVIEW:END -->/p' docs/agent/OPERATING_MODEL.md"
        recs = [assistant("claude-sonnet-5-5", 1000, content=[
            {"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": cmd}},
            {"type": "tool_use", "id": "2", "name": "Bash", "input": {"command": sed_only}},
            {"type": "tool_use", "id": "3", "name": "Read", "input": {"file_path": "/p/.claude/skills/retro/SKILL.md"}}])]
        r = self.report(recs)
        self.assertIn("'R-VERIFY': 1", r.stdout)
        self.assertIn("'R-REVIEW': 1", r.stdout)
        self.assertIn("'retro': 1", r.stdout)


class MetricsExplorer(Sandbox):
    """TASK-311: data collection and the offline HTML file."""
    def build(self):
        root = self.tmp / "proj"; (root / "backlog/tasks").mkdir(parents=True); (root / "docs/agent/retro-runs").mkdir(parents=True)
        (root / "backlog/tasks/task-7 - x.md").write_text("---\nid: TASK-7\ntitle: >-\n  Do the\n  thing\nstatus: Done\ncreated_date: '2026-10-20 08:00'\nupdated_date: '2026-10-20 12:00'\nlabels:\n  - size-S\nmilestone: m-1\n---\n\n## Acceptance Criteria\n- [x] #1 a\n\n## Definition of Done\n- [x] #1 d\nAC#1: E2 log\nOutcome: corrections=1 rework=5min defects=0\nLearning: x\n")
        (root / "docs/agent/retro-runs/2026-10-21.json").write_text(json.dumps({"label": "2026-10-21", "stage": "light", "result": {"adopted": 1, "open_signals": 0}, "cost": {"turns": 9}}))
        run(["git", "init", "-q"], root); run(["git", "commit", "-q", "--allow-empty", "-m", "TASK-7: done", "--date", "2026-10-20T10:00:30Z"], root, {"GIT_COMMITTER_DATE": "2026-10-20T10:00:30Z"})
        d = self.tmp / "tr"; (d / "abcdef12-s" / "subagents").mkdir(parents=True)
        secret = [{"type": "text", "text": "SECRET-MESSAGE-TEXT"}]
        write_jsonl(d / "abcdef12-s.jsonl", [{"type": "user", "timestamp": "2026-10-20T10:00:00Z", "message": {"content": "SECRET-MESSAGE-TEXT"}},
                                             assistant("claude-sonnet-5-5", 1000, content=secret, ts="2026-10-20T10:01:00Z"),
                                             assistant("claude-fable-5-2", 1000, ts="2026-10-20T10:20:00Z"),
                                             assistant("<synthetic>", 0, ts="2026-10-20T10:20:01Z")])
        # one message split into two records (thinking, then tool_use) with the same id: one turn, one tool call, usage once
        split = [assistant("claude-sonnet-5-5", 7, ts="2026-10-20T10:01:30Z", content=c) for c in ([{"type": "thinking"}], [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}])]
        for x in split: x["message"]["id"] = "msg-1"
        with open(d / "abcdef12-s.jsonl", "a") as fh: fh.write("\n".join(json.dumps(x) for x in split) + "\n")
        write_jsonl(d / "abcdef12-s" / "subagents" / "a.jsonl", [assistant("claude-haiku-5-5", 500, sidechain=True)])
        return root, d

    def test_json_collects_numbers_links_tasks_and_keeps_unknown_price_na(self):
        root, d = self.build()
        r = run([sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--json", str(d)], root)
        data = json.loads(r.stdout)
        s = data["sessions"][0]
        self.assertEqual((s["turns"], s["tool_calls"], s["subagent_turns"], s["tasks"]), (3, 1, 1, ["TASK-7"]))
        self.assertEqual(s["models"]["claude-sonnet-5-5"]["input"], 1007)
        self.assertEqual(s["active_min"], 1.5)  # the 19-minute gap is idle
        self.assertIsNone(s["cost"])            # fable has no price: n/a, never 0
        self.assertIsNotNone(s["models"]["claude-haiku-5-5"]["cost"])
        t = data["tasks"][0]
        self.assertEqual((t["title"], t["size"], t["milestone"], t["cycle_h"], t["e2"], t["learnings"]), ("Do the thing", "S", "m-1", 4.0, 1, 1))
        self.assertEqual(t["outcome"], {"corrections": 1, "rework_min": 5, "defects": 0})
        self.assertEqual(data["retros"][0]["adopted"], 1)
        self.assertNotIn("SECRET-MESSAGE-TEXT", r.stdout)

    def test_derived_rework_and_defects_per_done_task(self):
        """TASK-518: no Outcome line -> rework/defects come from git; a legacy line still wins."""
        root, d = self.build()
        (root / "backlog/tasks/task-8 - y.md").write_text("---\nid: TASK-8\ntitle: y\nstatus: Done\ncreated_date: '2026-10-20 08:00'\nupdated_date: '2026-10-20 12:00'\n---\n\n## Acceptance Criteria\n- [x] #1 a\n")
        run(["git", "add", "-A"], root)
        def commit(msg, when): run(["git", "commit", "-q", "--allow-empty", "-m", msg, "--date", when], root, {"GIT_COMMITTER_DATE": when})
        commit("TASK-8: done", "2026-10-21T10:00:00Z")
        commit("TASK-8: rework", "2026-10-21T10:30:00Z")
        commit("TASK-9: fix a bug from TASK-8", "2026-10-21T11:00:00Z")
        data = json.loads(run([sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--json", "--no-history", str(d)], root).stdout)
        by = {t["id"]: t for t in data["tasks"]}
        self.assertEqual(by["TASK-8"]["outcome"], {"corrections": None, "rework_min": 30, "defects": 1, "rework_commits": 1, "derived": True})
        self.assertEqual(by["TASK-7"]["outcome"], {"corrections": 1, "rework_min": 5, "defects": 0})

    def test_corrections_are_user_messages_after_done_in_linked_sessions(self):
        """TASK-517: linked by a commit inside the session window +10 min; counted until the next commit of another task."""
        root, d = self.build()
        (root / "backlog/tasks/task-8 - y.md").write_text("---\nid: TASK-8\ntitle: y\nstatus: Done\ncreated_date: '2026-10-20 08:00'\nupdated_date: '2026-10-20 12:00'\n---\n\n## Acceptance Criteria\n- [x] #1 a\n")
        run(["git", "add", "-A"], root)
        def commit(msg, when): run(["git", "commit", "-q", "--allow-empty", "-m", msg, "--date", when], root, {"GIT_COMMITTER_DATE": when})
        commit("TASK-8: done", "2026-10-22T10:00:00Z")
        commit("TASK-9: next task", "2026-10-22T10:30:00Z")
        u = lambda t, txt="msg": {"type": "user", "timestamp": t, "message": {"content": txt}}
        write_jsonl(d / "bbbbbb12-t.jsonl", [u("2026-10-22T09:50:00Z"), assistant("claude-sonnet-5-5", 10, ts="2026-10-22T09:51:00Z"),
            u("2026-10-22T10:05:00Z", "no, fix it"),                                                    # correction
            {"type": "user", "timestamp": "2026-10-22T10:06:00Z", "message": {"content": [{"type": "tool_result", "content": "x"}]}},   # not a user message
            {"type": "user", "timestamp": "2026-10-22T10:07:00Z", "isMeta": True, "message": {"content": "meta"}},
            u("2026-10-22T10:20:00Z", "one more"),                                                      # correction
            u("2026-10-22T10:40:00Z", "other task"),                                                    # after the next commit of TASK-9
            assistant("claude-sonnet-5-5", 10, ts="2026-10-22T10:45:00Z")])
        data = json.loads(run([sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--json", "--no-history", str(d)], root).stdout)
        self.assertEqual({t["id"]: t["outcome"]["corrections"] for t in data["tasks"] if t["id"] == "TASK-8"}, {"TASK-8": 2})
        self.assertEqual(next(t for t in data["tasks"] if t["id"] == "TASK-8")["outcome"]["rework_min"], 0)

    def test_html_is_offline_and_embeds_data_once(self):
        root, d = self.build()
        out = self.tmp / "x.html"
        r = run([sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--out", str(out), str(d)], root)
        self.assertEqual(r.returncode, 0, r.stderr)
        html = out.read_text()
        self.assertNotIn("__STEM_DATA__", html)
        self.assertIn('"TASK-7"', html)
        self.assertNotIn("SECRET-MESSAGE-TEXT", html)
        t = root / "backlog/tasks/task-7 - x.md"; t.write_text(t.read_text().replace("Do the", "<!--<script> Do the"))
        run([sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--out", str(out), str(d)], root)
        self.assertEqual(out.read_text().count("<script"), html.count("<script"), "a title cannot open a script tag")
        self.assertIsNone(re.search(r"(src|href)=[\"']?(https?:)?//|@import|fetch\(|XMLHttpRequest", html), "no network references")

    def test_history_merges_without_duplicates_and_keeps_deleted_sessions(self):
        """TASK-325: numbers survive transcript cleanup; no message text; a rerun adds no duplicate."""
        root, d = self.build()
        cmd = [sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--out", str(self.tmp / "x.html"), str(d)]
        self.assertEqual(run(cmd, root).returncode, 0)
        hist = root / "docs/agent/metrics-history.json"
        first = hist.read_text()
        self.assertEqual(list(json.loads(first)["sessions"]), ["abcdef12-s"])
        self.assertNotIn("SECRET-MESSAGE-TEXT", first)
        run(cmd, root)
        self.assertEqual(hist.read_text(), first, "a rerun with the same data changes nothing")
        (d / "abcdef12-s.jsonl").unlink()  # transcript cleanup
        write_jsonl(d / "99999999-n.jsonl", [assistant("claude-sonnet-5-5", 10, ts="2026-10-22T10:00:00Z")])
        run(cmd, root)
        self.assertEqual(sorted(json.loads(hist.read_text())["sessions"]), ["99999999-n", "abcdef12-s"])
        data = json.loads(run([sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--json", str(d)], root).stdout)
        old = next(s for s in data["sessions"] if s["id"] == "abcdef12")
        self.assertEqual((old["live"], old["turns"], old["tasks"]), (False, 3, ["TASK-7"]))
        self.assertEqual(data["meta"]["from_history"], 1)
        nohist = json.loads(run([sys.executable, str(SCRIPTS / "metrics-explorer.py"), "--json", "--no-history", str(d)], root).stdout)
        self.assertEqual([s["id"] for s in nohist["sessions"]], ["99999999"])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_template_script_parses_and_buckets_by_month(self):
        """TASK-325/326: a syntax error blanks the page but passes the other tests; month buckets for periods over ~a year."""
        html = (SCRIPTS / "metrics-explorer.html").read_text()
        js = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
        f = self.tmp / "t.js"; f.write_text(js)
        r = run(["node", "--check", str(f)], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        fn = re.search(r"const gran=.*?\nconst gCap", html, re.S).group(0)[:-len("const gCap")]
        probe = ("const DAY=864e5,MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];"
                 "const day=ms=>new Date(ms).toISOString().slice(0,10),md=ms=>{const d=new Date(ms);return MON[d.getUTCMonth()]+' '+d.getUTCDate()};" + fn +
                 "const a=Date.parse('2025-01-15'),b=Date.parse('2026-03-02');const B=buckets(a,b,gran(a,b));"
                 "console.log(JSON.stringify([gran(a,b),B.length,B[0].full,B[B.length-1].full,gran(a,a+30*DAY),gran(a,a+90*DAY)]))")
        r = run(["node", "-e", probe], self.tmp)
        self.assertEqual(json.loads(r.stdout), ["month", 15, "Jan 2025", "Mar 2026", "day", "week"])


class WorktreeTranscripts(Sandbox):
    """TASK-220: main and worktree transcript folders of one project are counted, from the main checkout or from a worktree."""
    def setUp(self):
        super().setUp()
        self.proj = (self.tmp / "proj"); (self.proj / ".claude" / "worktrees" / "w1").mkdir(parents=True)
        self.home = self.tmp / "home"
        def folder(path): return self.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(path))
        for path, n in ((self.proj, "main"), (self.proj / ".claude" / "worktrees" / "w1", "wt"), (self.tmp / "other", "other")):
            f = folder(path); f.mkdir(parents=True)
            write_jsonl(f / (n + ".jsonl"), [assistant("m", 1000, ts="2026-11-01T10:00:00Z")])
        (self.tmp / "other").mkdir(exist_ok=True)
        (folder(self.proj).parent / (folder(self.proj).name + "xtra")).mkdir()  # prefix lookalike, must not count
        write_jsonl(folder(self.proj).parent / (folder(self.proj).name + "xtra") / "x.jsonl", [assistant("m", 1000, ts="2026-11-01T10:00:00Z")])

    def run_from(self, script, cwd, *args):
        return run([sys.executable, str(SCRIPTS / script), *args], cwd, {"HOME": str(self.home)})

    def test_context_report_counts_main_and_worktree_from_either_cwd(self):
        for cwd in (self.proj, self.proj / ".claude" / "worktrees" / "w1"):
            self.assertIn("sessions=2 turns=2", self.run_from("context-report.py", cwd, "--brief").stdout)

    def test_start_context_report_counts_main_and_worktree_from_either_cwd(self):
        for cwd in (self.proj, self.proj / ".claude" / "worktrees" / "w1"):
            self.assertIn("sessions: 2", self.run_from("start-context.py", cwd, "report").stdout)


class StartContext(Sandbox):
    def sc(self, *args, home=None):
        return run([sys.executable, str(SCRIPTS / "start-context.py"), *args], self.tmp, {"HOME": str(home or self.tmp)})

    def test_report_first_call_per_session_and_compare(self):
        d = self.tmp / "t"; d.mkdir()
        for i, (ts, tok) in enumerate([("2026-10-01T10:00:00Z", 70000), ("2026-10-02T10:00:00Z", 72000), ("2026-10-10T10:00:00Z", 60000)]):
            write_jsonl(d / ("s%d.jsonl" % i), [assistant("m", tok, ts=ts), assistant("m", 999999, ts=ts)])  # only the first call counts
        r = self.sc("report", "--compare", "2026-10-05T00:00Z", str(d))
        self.assertIn("sessions: 3", r.stdout)
        self.assertIn("before 2026-10-05T00:00:00 (n=2) median 71.0k | after (n=1) median 60.0k | delta -11.0k", r.stdout)

    def test_report_empty_not_evaluable(self):
        d = self.tmp / "e"; d.mkdir()
        self.assertIn("not evaluable", self.sc("report", str(d)).stdout)

    def test_deny_and_undo_mcp_local_and_shared(self):
        self.assertEqual(self.sc("deny-mcp", "a", "b").returncode, 0)
        f = self.tmp / ".claude" / "settings.local.json"
        self.assertEqual(json.loads(f.read_text())["deniedMcpServers"], [{"serverName": "a"}, {"serverName": "b"}])
        self.sc("undo-mcp", "a")
        self.assertEqual(json.loads(f.read_text())["deniedMcpServers"], [{"serverName": "b"}])
        r = self.sc("deny-mcp", "c", "--shared")
        self.assertIn("everyone", r.stdout)
        self.assertTrue((self.tmp / ".claude" / "settings.json").exists())

    def test_skills_off_keeps_other_settings_and_undoes(self):
        (self.tmp / ".claude").mkdir()
        f = self.tmp / ".claude" / "settings.local.json"; f.write_text('{"permissions": {"allow": ["x"]}}')
        self.sc("skills-off", "docx", "anthropic-skills:xlsx")
        d = json.loads(f.read_text())
        self.assertEqual(d["skillOverrides"], {"docx": "off", "anthropic-skills:xlsx": "off"})
        self.assertEqual(d["permissions"], {"allow": ["x"]})
        self.sc("skills-on", "docx", "anthropic-skills:xlsx")
        self.assertNotIn("skillOverrides", json.loads(f.read_text()))

    def test_session_start_names_switched_off_items(self):
        self.sc("deny-mcp", "foo"); self.sc("skills-off", "bar")
        r = run(["bash", str(SCRIPTS / "session-start.sh")], self.tmp, {"STEM_OFFLINE": "1"})
        self.assertIn("switched off to save start context: MCP foo | skills bar", r.stdout)

    def _new_env(self, skills):
        for n, size in skills.items():
            d = self.tmp / ".claude" / "skills" / n; d.mkdir(parents=True, exist_ok=True); (d / "SKILL.md").write_text("x" * size)

    def test_new_nothing_new_after_ack(self):
        self._new_env({"a": 400}); self.sc("new", "--ack")
        r = self.sc("new")
        self.assertIn("0 new, 0 relevant", r.stdout); self.assertEqual(self.sc("new", "--line").stdout, "")

    def test_new_too_small_not_reported(self):
        self._new_env({"a": 400}); self.sc("new", "--ack"); self._new_env({"tiny": 100})
        r = self.sc("new")
        self.assertIn("1 new, 0 relevant", r.stdout); self.assertNotIn("NEW skill:tiny", r.stdout); self.assertIn("below threshold", r.stdout)
        self.assertEqual(self.sc("new", "--line").stdout, "")

    def test_new_relevant_reoffers_all_and_ack_updates(self):
        self._new_env({"a": 400}); self.sc("new", "--ack"); self._new_env({"big": 300})
        r = self.sc("new")
        self.assertIn("NEW skill:big (300 B)", r.stdout); self.assertIn("skill:a (400 B)", r.stdout); self.assertIn("re-offer ALL", r.stdout)
        self.assertIn("skill:big", self.sc("new", "--line").stdout)
        self.sc("new", "--ack"); self.assertEqual(self.sc("new", "--line").stdout, "")

    def test_new_unmeasurable_mcp_is_unknown_and_relevant(self):
        self._new_env({"a": 400}); self.sc("new", "--ack")
        (self.tmp / ".mcp.json").write_text('{"mcpServers": {"foo": {}}}')
        r = self.sc("new")
        self.assertIn("NEW mcp:foo (size unknown)", r.stdout); self.assertIn("mcp:foo", self.sc("new", "--line").stdout)

    def test_new_no_known_set_lists_all_but_session_line_silent(self):
        self._new_env({"a": 400})
        self.assertIn("NEW skill:a (400 B)", self.sc("new").stdout); self.assertEqual(self.sc("new", "--line").stdout, "")

    def test_new_session_start_line(self):
        self._new_env({"a": 400}); self.sc("new", "--ack"); self._new_env({"big": 300})
        r = run(["bash", str(SCRIPTS / "session-start.sh")], self.tmp, {"STEM_OFFLINE": "1"})
        self.assertIn("new skills/MCP servers since last offer: skill:big", r.stdout)

    def test_mcp_lists_servers_and_deny(self):
        (self.tmp / ".mcp.json").write_text('{"mcpServers": {"foo": {}}}')
        self.sc("deny-mcp", "foo")
        r = self.sc("mcp")
        self.assertIn("foo [project (.mcp.json)] DENIED", r.stdout)


@unittest.skipUnless((ROOT / "docs/agent/TRON.md").exists(), "tron module is off")
class TronMode(Sandbox):
    """TASK-266: session start names R-TRON only when STEM_TRON=1; rule and templates stay short."""
    def start(self, env):
        return run(["bash", str(SCRIPTS / "session-start.sh")], self.tmp, dict({"STEM_OFFLINE": "1"}, **env)).stdout

    def test_mode_line_only_with_stem_tron(self):
        self.assertIn("TRON MODE", self.start({"STEM_TRON": "1"}))
        self.assertIn("R-TRON", self.start({"STEM_TRON": "1"}))
        self.assertNotIn("TRON", self.start({}))
        self.assertNotIn("TRON", self.start({"STEM_TRON": "0"}))

    def test_rule_and_templates_are_short(self):
        adv = (ROOT / "docs/agent/TRON.md").read_text()
        rule = re.search(r"<!-- RULE:R-TRON:START -->(.*?)<!-- RULE:R-TRON:END -->", adv, re.S).group(1)
        self.assertLessEqual(len(rule.strip().splitlines()), 40)
        self.assertIn("R-ROUTING", rule)
        for f in ("DECISION_FRAME.md", "INVARIANTS.md"):
            self.assertLess(len((ROOT / "docs/agent" / f).read_text().splitlines()), 25)

    def test_module_off_leaves_no_reference(self):
        """TASK-273/352: `module.py disable tron` on a copy archives all files; no remaining file names an archived one."""
        copy = self.tmp / "copy"
        shutil.copytree(ROOT, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__", "local", ".agent-logs"))
        r = run([sys.executable, str(SCRIPTS / "module.py"), "disable", "tron", "--root", str(copy)], copy)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        man = (copy / "docs/agent/modules/tron/MODULE.md").read_text()
        gone = re.findall(r"^  - (\S+)$", man.split("---")[1], re.M)
        self.assertEqual(len(gone), 10)
        for rel in gone:
            self.assertFalse((copy / rel).exists(), rel)
            self.assertTrue((copy / "docs/agent/modules/tron/files" / rel).is_file(), rel)
        ag = copy / "AGENTS.md"
        ag.write_text(ag.read_text().replace("`tron` (Tron mode), ", ""))
        skip = ("CHANGELOG.md", "SETUP.md", "README.md", "README.de.md", "docs/TRON-GUIDE.md", "docs/TRON-GUIDE.de.md", "scripts/session-start.sh")  # user docs name Tron like the README
        needles = list(gone) + ["R-TRON"]
        hits = []
        for f in copy.rglob("*"):
            rel = str(f.relative_to(copy))
            if not f.is_file() or rel in skip or rel.startswith((".github/", "docs/assets/", "docs/agent/modules/")):
                continue
            try:
                text = f.read_text()
            except UnicodeDecodeError:
                continue
            for n in needles:
                if n in text:
                    hits.append(f"{rel}: {n}")
        self.assertEqual(hits, [])


class SandboxRepo(Sandbox):
    """A project folder with STEM scripts, a git repository and a few backlog tasks."""
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "proj"
        shutil.copytree(SCRIPTS, self.repo / "scripts", ignore=shutil.ignore_patterns("__pycache__", "local"))
        (self.repo / "backlog/tasks").mkdir(parents=True)
        run(["git", "init", "-q", "-b", "main"], self.repo)
        self.nogh = self.tmp / "bin"; self.nogh.mkdir()  # stub: no network calls from tests
        (self.nogh / "gh").write_text("#!/bin/sh\nexit 1\n"); (self.nogh / "gh").chmod(0o755)
        pin = next((l.split()[1] for l in (SCRIPTS / "dependencies").read_text().splitlines() if l.startswith("backlog.md ")), "0.0.0")  # TASK-487: stub reports the pinned version
        (self.nogh / "backlog").write_text(f"#!/bin/sh\n[ \"$1\" = --version ] && echo {pin}\nexit 0\n"); (self.nogh / "backlog").chmod(0o755)  # stub: the real CLI costs 1-5 s per call (TASK-308)
        self.env = {"PATH": f"{self.nogh}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(self.tmp)}

    def task(self, n, status="Done", updated="2026-10-20 10:00", extra=""):
        (self.repo / f"backlog/tasks/task-{n} - T{n}.md").write_text(
            f"---\nid: TASK-{n}\ntitle: T{n}\nstatus: {status}\ncreated_date: '2026-10-01 10:00'\nupdated_date: '{updated}'\nlabels: []\n---\n\n{extra}\n")

    def commit(self, msg):
        run(["git", "add", "-A"], self.repo); return run(["git", "commit", "-qm", msg], self.repo)


class HandoffLeftovers(SandboxRepo):  # TASK-628: cleanup after the successor started in the same checkout
    OLD = time.time() - 10 * 86400

    def lo(self, cmd):
        r = run([sys.executable, str(SCRIPTS / "handoff-leftovers.py"), cmd, "--repo", str(self.repo)], self.tmp)
        return r

    def git(self, *a):
        r = run(["git", *a], self.repo); self.assertEqual(0, r.returncode, r.stderr); return r.stdout

    def worktree(self, name, branch, age=True):
        w = self.repo / ".claude/worktrees" / name; self.git("worktree", "add", "-q", "-b", branch, str(w))
        if age: self.age(name, branch)
        return w

    def age(self, name, branch):
        d = self.repo / ".git/worktrees" / name
        os.utime(d / "HEAD", (self.OLD, self.OLD))
        (d / "logs/HEAD").write_text(re.sub(r"> \d+ ", "> %d " % self.OLD, (d / "logs/HEAD").read_text()))
        log = self.repo / ".git/logs/refs/heads" / branch
        log.write_text(re.sub(r"> \d+ ", "> %d " % self.OLD, log.read_text()))

    def setUp(self):
        super().setUp(); (self.repo / ".gitignore").write_text(".claude/worktrees/\n.env\n__pycache__/\n"); (self.repo / "t.txt").write_text("a"); self.commit("base")

    def test_only_old_unchanged_snapshot_files_are_old(self):
        self.assertEqual(3, self.lo("list").returncode)  # no snapshot: no file is judged
        for n in ("old ü.md", "touched.md", "fresh.md"): (self.repo / n).write_text("x")
        for n in ("old ü.md", "touched.md"): os.utime(self.repo / n, (self.OLD, self.OLD))
        self.assertIn("3 uncommitted", self.lo("snapshot").stdout)
        (self.repo / "touched.md").write_text("successor"); (self.repo / "new.md").write_text("successor"); os.utime(self.repo / "new.md", (self.OLD, self.OLD))
        out = self.lo("list").stdout
        self.assertRegex(out, r"OLD +\?\? old ü\.md")
        for n in ("touched.md", "new.md", "fresh.md"): self.assertRegex(out, r"ACTIVE \?\? " + re.escape(n))
        self.lo("prune"); self.assertTrue((self.repo / "old ü.md").exists())

    def test_prune_removes_only_merged_clean_idle_agent_worktrees(self):
        gone = self.worktree("gone", "claude/gone"); (gone / "__pycache__").mkdir(); (gone / "__pycache__/a.pyc").write_text("x")
        keep = {n: self.worktree(n, b, age) for n, b, age in (("dirty", "claude/dirty", True), ("secret", "claude/secret", True), ("ahead", "claude/ahead", True), ("recent", "claude/recent", False))}
        (keep["dirty"] / "n.md").write_text("x"); (keep["secret"] / ".env").write_text("x")
        (keep["ahead"] / "n.md").write_text("x"); run(["git", "add", "-A"], keep["ahead"]); run(["git", "commit", "-qm", "own"], keep["ahead"]); self.age("ahead", "claude/ahead")
        listed = self.lo("prune").stdout
        self.assertFalse(gone.exists(), listed)
        for n, w in keep.items(): self.assertTrue(w.exists(), n + listed)
        for why in ("uncommitted changes", "does not hold: .env", "not merged", "used in the last"): self.assertIn(why, listed)
        self.assertNotIn("claude/gone", self.git("branch")); self.assertIn("claude/ahead", self.git("branch"))

    def test_prune_keeps_user_branches(self):
        self.git("branch", "release/1.0"); self.git("branch", "task-7")
        for b in ("release/1.0", "task-7"):
            log = self.repo / ".git/logs/refs/heads" / b; log.write_text(re.sub(r"> \d+ ", "> %d " % self.OLD, log.read_text()))
        self.lo("prune"); left = self.git("branch")
        self.assertIn("release/1.0", left); self.assertNotIn("task-7", left)


class TaskEndHint(SandboxRepo):  # TASK-634: handoff hint when a commit closes a task above the context threshold
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "p"
        (self.repo / "backlog" / "tasks").mkdir(parents=True)
        self.git("init", "-q")
        self.log = self.tmp / "t.jsonl"
        self.context(150000)

    def git(self, *args, env=None):
        r = run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null", *args], self.repo, env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def context(self, tokens):
        write_jsonl(self.log, [assistant("claude-opus-5-5", 1000), assistant("claude-opus-5-5", tokens)])

    def commit(self, status, n=1, env=None):
        (self.repo / "backlog" / "tasks" / ("task-%d - x.md" % n)).write_text("---\nid: TASK-%d\nstatus: %s\n---\n" % (n, status))
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "TASK-%d: x" % n, env=env)

    def hook(self, command="git add -A && git commit -m x", session="s", cwd=None):
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd or self.repo), "transcript_path": str(self.log), "session_id": session}
        r = run([sys.executable, str(SCRIPTS / "context-check.py")], self.tmp, {"TMPDIR": str(self.tmp)}, stdin=json.dumps(event))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout else ""

    def test_hint_once_per_task_also_after_the_urgent_notice(self):
        self.context(250000)
        self.assertIn("CONTEXT NOTICE", self.hook("ls"))
        self.commit("To Do")
        self.commit("Done")
        out = self.hook()
        self.assertIn("TASK CLOSED (TASK-1)", out)
        self.assertIn("Continuing is fine", out)
        self.assertNotIn("CONTEXT NOTICE", out)
        self.assertEqual(self.hook(), "")
        self.commit("Done", 2)
        self.assertIn("TASK CLOSED (TASK-2)", self.hook("git -C %s commit -m x" % self.repo, cwd=self.tmp))

    def test_hint_joins_the_first_context_notice_in_one_output(self):
        self.commit("Done")
        out = self.hook("cd %s && git commit -m x" % self.repo, cwd=self.tmp)
        self.assertIn("CONTEXT NOTICE", out)
        self.assertIn("TASK CLOSED (TASK-1)", out)

    def test_no_hint_without_a_fresh_closing_commit(self):
        self.hook("ls")  # spends the one context notice
        self.commit("To Do")
        self.assertNotIn("TASK CLOSED", self.hook())
        self.commit("In Progress")
        self.assertEqual(self.hook(), "")
        self.commit("Done", env={"GIT_COMMITTER_DATE": "2020-01-01T00:00:00Z"})
        self.assertEqual(self.hook(), "")  # rejected commit: HEAD is an old one
        self.commit("Done", 2)
        self.assertEqual(self.hook("backlog task edit 2 -s Done"), "")
        self.assertEqual(self.hook('echo "git commit"'), "")
        self.assertIn("TASK CLOSED (TASK-2)", self.hook())
        self.commit("Done", 2)  # already Done before this commit
        self.assertEqual(self.hook(session="other").count("TASK CLOSED"), 1)  # only the first closing commit of TASK-2 is still fresh

    def test_no_hint_below_the_threshold_or_when_switched_off(self):
        self.context(1000)
        self.commit("Done")
        self.assertEqual(self.hook(), "")
        self.context(150000)
        self.assertNotIn("TASK CLOSED", self.hook())  # seen already
        scripts = self.repo / "scripts"
        shutil.copytree(SCRIPTS, scripts)
        (self.repo / "AGENTS.md").write_text("x\n")
        (self.repo / "docs" / "agent").mkdir(parents=True)
        (self.repo / "docs" / "agent" / "stem-config.json").write_text('{"context_warning": false}')
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(self.repo), "transcript_path": str(self.log), "session_id": "off"}
        self.assertEqual(run([sys.executable, str(scripts / "context-check.py")], self.repo, {"TMPDIR": str(self.tmp)}, stdin=json.dumps(event)).stdout, "")



class UserWaits(SandboxRepo):  # TASK-594: ACs marked [user] (R-LIFECYCLE 1.5), age from git
    def setup_waits(self):
        old = {**self.env, "GIT_COMMITTER_DATE": "2020-01-01T10:00:00Z", "GIT_AUTHOR_DATE": "2020-01-01T10:00:00Z"}
        self.task(1, status="In Progress", extra="- [ ] #1 Check on the phone [user]\n- [ ] #2 agent work")
        self.task(3, status="Done", extra="- [ ] #1 old closed [user]")  # Done tasks do not count
        run(["git", "add", "-A"], self.repo); run(["git", "commit", "-qm", "c0"], self.repo, old)

    def waits(self, *a):
        return run([sys.executable, "scripts/user-waits.py", *a], self.repo, self.env)

    def test_fresh_wait_is_counted_but_session_start_stays_silent(self):
        self.task(2, status="To Do", extra="- [ ] #1 approve the wording [user]\n- [x] #2 done [user]"); self.commit("c1")
        self.assertRegex(self.waits().stdout, r"waiting on user \(ACs marked \[user\], R-LIFECYCLE 1\.5\): 1 ACs, oldest 0 days \(TASK-2 #1\), 0 older than 14 days")
        self.assertEqual("", self.waits("--stale", "14").stdout)
        self.assertNotIn("USER WAITS", run(["bash", "scripts/session-start.sh"], self.repo, {**self.env, "STEM_OFFLINE": "1"}).stdout)

    def test_old_wait_reported_with_age_and_in_session_start(self):
        self.setup_waits()
        self.task(2, status="To Do", extra="- [ ] #1 approve the wording [user]")  # not committed yet: 0 days
        r = self.waits()
        self.assertRegex(r.stdout, r": 2 ACs, oldest \d{4} days \(TASK-1 #1\), 1 older than 14 days", r.stderr)
        self.assertRegex(self.waits("--stale", "14").stdout, r"^USER WAITS: 1 AC\(s\) marked \[user\] wait longer than 14 days, oldest \d+ days \(TASK-1 #1\)")
        self.assertIn("USER WAITS: 1 AC(s)", run(["bash", "scripts/session-start.sh"], self.repo, {**self.env, "STEM_OFFLINE": "1"}).stdout)


class UserCheckGuide(SandboxRepo):  # TASK-674: an AC only the user can check needs a guide once nothing else is open
    GUIDE = "User check AC#2: the phone is a physical device\n1. Open http://localhost:1/x\n2. Tap Start\nExpect: a green tick\nAnswer: ok or what you saw"

    def setUp(self):
        super().setUp(); run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(0, self.commit("Initial commit").returncode)

    def ut(self, one=" ", notes="", status="In Progress", title="T1", two="Check on the phone [user]"):
        d = self.repo / "backlog/tasks"; d.mkdir(parents=True, exist_ok=True); f = d / f"task-1 - {title}.md"
        f.write_text(f"---\nid: TASK-1\ntitle: {title}\nstatus: {status}\nlabels: []\n---\n\n<!-- AC:BEGIN -->\n- [{one}] #1 agent work\n- [ ] #2 {two}\n<!-- AC:END -->\n\n"
                     f"- [ ] #1 a DoD box\n\n<!-- SECTION:NOTES:BEGIN -->\n{notes}\n<!-- SECTION:NOTES:END -->\n", encoding="utf-8")
        return f

    def ok(self, msg="TASK-1: x", env=None):
        run(["git", "add", "-A"], self.repo); r = run(["git", "commit", "-qm", msg], self.repo, env); self.assertEqual(0, r.returncode, r.stderr); return r.stderr

    def refused(self, text="TASK-1: only user checks are open, but AC#2 has no guide"):
        r = self.commit("TASK-1: x"); self.assertNotEqual(0, r.returncode); self.assertIn(text, r.stderr)

    def test_commit_that_leaves_only_user_checks_needs_the_guide(self):
        self.ut(); self.assertNotIn("guide", self.ok())        # agent work still open: no guide yet
        self.ut("x"); self.refused()
        for bad in ("User check AC#2:", "User check AC#2: <reason>\n1. Open it", "User check AC#2: a phone", "User check AC#1: a phone\n1. Open it",
                    "User check AC#2: a phone\nUser check AC#3: b\n1. Open it", "User check AC#2: a phone\n\nReview findings:\n1. other"):
            self.ut("x", bad); self.refused()
        self.ut("x", self.GUIDE); self.assertNotIn("guide", self.ok())

    def test_other_states_do_not_need_it(self):
        for kw in ({"status": "To Do"}, {"two": "more agent work"}, {"two": "the hook counts `[user]` ACs"}):
            self.ut("x", **kw); self.assertNotIn("guide", self.ok())

    def test_probe_custom_status_and_marker_forms(self):
        f = self.ut(two="[User] phone"); f.write_text(f.read_text().replace("#1 agent work", "#1 hook fires [probe: TASK-1#1]")); self.refused()
        self.ut("x", "### **User check AC#2:** a phone that\nis not here\n\n1. Open it"); self.ok()
        self.ut(" "); self.ok(); self.ut("x", status="Review"); self.refused()

    def test_task_already_waiting_only_gets_a_notice(self):  # label edits by tools on older tasks must still commit
        f = self.ut("x"); run(["git", "add", "-A"], self.repo); run(["git", "commit", "-qnm", "TASK-1: old"], self.repo)
        f.write_text(f.read_text() + "\nedited\n"); self.assertIn("notice: TASK-1: only user checks are open, but AC#2 has no guide", self.ok())
        f.unlink(); self.ut("x", title="Renamed"); self.assertIn("notice:", self.ok())

    def test_tron_run_gets_a_notice(self):
        self.ut("x"); self.assertIn("notice: TASK-1: only user checks", self.ok(env={"STEM_TRON_RUN": "r1"}))

    def test_scan_of_all_tasks_is_silent(self):
        self.ut("x"); r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(0, r.returncode); self.assertNotIn("guide", r.stdout)

    def test_user_waits_counts_missing_guides(self):
        waits = lambda *a: run([sys.executable, "scripts/user-waits.py", *a], self.repo, self.env).stdout
        self.ut("x"); self.assertIn("1 without a guide", waits()); self.assertIn("1 without a guide", waits("--stale", "-1"))
        self.ut("x", self.GUIDE); self.assertNotIn("guide", waits())
        self.ut(" "); self.assertNotIn("guide", waits())


class UpdateClassify(Sandbox):  # TASK-564
    MAN = "---\nname: {n}\npurpose: p\nwhen_useful: w\nversion: 1\nfiles:\n  - scripts/{n}.py\n---\n"

    def put(self, root, rel, text):
        f = self.tmp / root / rel; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(text)

    def setUp(self):
        super().setUp()
        lines = lambda *x: "".join(l + "\n" for l in x)
        base = lines("a", "b", "c", "d", "e", "f", "g")
        for r, files in {
            "old": {"scripts/clean.py": "1\n", "scripts/same.py": "s\n", "scripts/keep.sh": "k\n", "scripts/merge.sh": base,
                    "scripts/conf.sh": "x\n", "scripts/adopt.sh": "echo Release\n", "scripts/gone.py": "g\n"},
            "new": {"scripts/clean.py": "2\n", "scripts/same.py": "s\n", "scripts/keep.sh": "k\n", "scripts/merge.sh": base.replace("a\n", "A\n"),
                    "scripts/conf.sh": "theirs\n", "scripts/adopt.sh": "echo Release, Shodan Housekeeping: *\n", "scripts/newfile.py": "n\n",
                    "dgpt.md": "d\n", "docs/agent/modules/off/MODULE.md": self.MAN.format(n="off"), "scripts/off.py": "o2\n",
                    "docs/agent/modules/on/MODULE.md": self.MAN.format(n="on"), "scripts/on.py": "n2\n",
                    "docs/agent/modules/fresh/MODULE.md": self.MAN.format(n="fresh"), "scripts/fresh.py": "f\n"},
            "proj": {"scripts/clean.py": "1\n", "scripts/same.py": "s\n", "scripts/keep.sh": "mine\n", "scripts/merge.sh": base.replace("g\n", "G\n"),
                    "scripts/conf.sh": "mine\n", "scripts/adopt.sh": "echo Release, Shodan Housekeeping:\n", "scripts/gone.py": "g\n",
                    "scripts/on.py": "n1\n", "docs/agent/modules/off/files/scripts/off.py": "o1\n",
                    "docs/agent/modules/INDEX.md": "- off: off - p\n- on: on - p\n"}}.items():
            for rel, text in files.items(): self.put(r, rel, text)

    def run_c(self, *extra):
        return run([sys.executable, str(SCRIPTS / "stem-update-classify.py"), "--base", str(self.tmp / "old"), "--theirs", str(self.tmp / "new"),
                    "--project", str(self.tmp / "proj"), "--json", *extra], self.tmp)

    def classes(self, *extra):
        r = self.run_c(*extra); return {x["path"]: x["cls"] for x in json.loads(r.stdout)}

    def test_every_class_and_module_awareness(self):
        c = self.classes()
        self.assertEqual({k: c[k] for k in ("scripts/clean.py", "scripts/same.py", "scripts/keep.sh", "scripts/merge.sh", "scripts/conf.sh",
                                             "scripts/adopt.sh", "scripts/newfile.py", "scripts/gone.py", "dgpt.md")},
                         {"scripts/clean.py": "CLEAN", "scripts/same.py": "SAME", "scripts/keep.sh": "KEEP", "scripts/merge.sh": "MERGED",
                          "scripts/conf.sh": "CONFLICT", "scripts/adopt.sh": "ADOPTED", "scripts/newfile.py": "NEW", "scripts/gone.py": "REMOVED",
                          "dgpt.md": "SKIPPED-ADAPTER"})
        self.assertEqual(c["scripts/off.py"], "ARCHIVE"); self.assertEqual(c["scripts/fresh.py"], "ARCHIVE")  # off and new modules: archive only
        self.assertEqual(c["scripts/on.py"], "CONFLICT")  # module on: an ordinary file (no base, project has its own copy), not an archive entry

    def test_apply_writes_safe_classes_and_never_activates_off_modules(self):
        self.run_c("--apply"); p = self.tmp / "proj"
        self.assertEqual((p / "scripts/clean.py").read_text(), "2\n"); self.assertTrue((p / "scripts/newfile.py").exists())
        self.assertEqual((p / "scripts/conf.sh").read_text(), "mine\n"); self.assertEqual((p / "scripts/keep.sh").read_text(), "mine\n")
        self.assertTrue((p / "scripts/gone.py").exists())  # REMOVED waits for the user
        self.assertIn("Shodan Housekeeping: *", (p / "scripts/adopt.sh").read_text())
        self.assertIn("A", (p / "scripts/merge.sh").read_text()); self.assertIn("G", (p / "scripts/merge.sh").read_text())
        for off in ("off", "fresh"):
            self.assertFalse((p / f"scripts/{off}.py").exists(), off)
            self.assertTrue((p / f"docs/agent/modules/{off}/files/scripts/{off}.py").exists(), off)
        self.assertFalse((p / "dgpt.md").exists())

    def test_dgpt_update_preserves_settings_and_skips_absent_adapter(self):
        rel = ".deutschlandgpt/settings.json"
        self.put("new", rel, (ROOT / rel).read_text())
        self.put("proj", rel, '{"permissions":{"deny":["Bash(example)"]}}\n')
        p = self.tmp / "proj" / rel
        before = p.read_bytes()
        self.assertEqual(self.classes("--apply")[rel], "SKIPPED-ADAPTER")
        self.assertEqual(p.read_bytes(), before)
        self.put("proj", "dgpt.md", "adapter\n")
        self.assertEqual(self.classes("--apply")[rel], "GENERATED")
        self.assertEqual(p.read_bytes(), before)

    def test_next_hint_names_only_off_or_new_modules(self):  # TASK-569
        self.put("new", "docs/agent/modules/on/files/scripts/on.py", "n2\n")  # archived file of an active module in the new version
        r2 = run([sys.executable, str(SCRIPTS / "stem-update-classify.py"), "--base", str(self.tmp / "old"), "--theirs", str(self.tmp / "new"),
                    "--project", str(self.tmp / "proj"), "--apply"], self.tmp)
        nxt = [l for l in r2.stdout.splitlines() if l.startswith("next:")]
        self.assertEqual(len(nxt), 1, r2.stdout)
        self.assertIn("fresh", nxt[0]); self.assertNotIn(" on", nxt[0].split("(")[1])  # new module named, active module "on" not
        self.assertIn("off", nxt[0].split("(")[1])

    def test_gitignore_is_a_line_union_not_a_hand_merge(self):  # TASK-570
        self.put("old", ".gitignore", "a\n"); self.put("new", ".gitignore", "a\n# keep notices out\n.notices/\n.logs/\nb\n")
        self.put("proj", ".gitignore", "a\n.logs/\nmine/\n")
        self.assertEqual(self.classes()[".gitignore"], "MERGED")
        self.run_c("--apply")
        self.assertEqual((self.tmp / "proj/.gitignore").read_text(), "a\n.logs/\nmine/\n# keep notices out\n.notices/\nb\n")
        self.assertEqual(self.classes()[".gitignore"], "SAME")  # second run: nothing left to add

    def test_skill_runs_the_clone_classifier_only_with_approval(self):  # TASK-596
        s = (ROOT / ".claude/skills/stem-update/SKILL.md").read_text()
        tool = s.split("**Tool first:**")[1].split("\n")[0]
        self.assertIn("project's own `scripts/stem-update-classify.py`", s.split("## Unattended mode")[1])
        self.assertIn("ask the user once, visibly, with the exact command and the tag", tool)
        self.assertIn("use the hand rules below for every file", tool)
        self.assertNotIn("never execute anything from them without the user's approval", s)
        un = s.split("## Unattended mode")[1]
        self.assertIn('{"stem_update": {"approved": {"release_tag": "<tag>", "sha": "<40-hex commit>"}}}', un)  # approved case
        self.assertIn("`sha` equals `git -C <clone> rev-parse HEAD`", un)
        self.assertIn("Missing or different: hand rules for every file and a `problems` entry", un)  # other tag or SHA
        self.assertIn("It does not approve running code from the clone", un)
        self.assertIn("outside `$TMPDIR`", s); self.assertIn("run those copies outside the sandbox", s)

class DependencyUpdates(Sandbox):  # TASK-551, TASK-552
    def run_du(self, *a, inst="", lat="", dec=None):
        env = dict(os.environ, STEM_DEP_INSTALLED=inst, STEM_DEP_LATEST=lat, STEM_DEP_DECISIONS=str(dec or self.tmp / "dec.md"))
        return subprocess.run([sys.executable, str(SCRIPTS / "dependency-updates.py"), *a], capture_output=True, text=True, env=env, cwd=ROOT)

    def test_declined_version_is_not_proposed_under_another_spelling(self):  # TASK-552
        for declined_as, offered in (("1.2", "v1.2"), ("1.2", "1.2.0"), ("v1.2.0", "1.2"), ("1.2.0", "1.2")):
            dec = self.tmp / f"d-{declined_as}-{offered}.md"
            dec.write_text(f"gh {declined_as} declined 2026-12-01 test\n")
            r = self.run_du("check", inst="gh=1.0.0", lat=f"gh={offered}", dec=dec)
            self.assertIn("gh installed=1.0.0", r.stdout); self.assertIn(" declined", [l for l in r.stdout.splitlines() if l.startswith("gh ")][0], (declined_as, offered, r.stdout))
        r = self.run_du("check", inst="gh=1.0.0", lat="gh=1.3", dec=dec)  # a newer version is still proposed
        self.assertIn("update", [l for l in r.stdout.splitlines() if l.startswith("gh ")][0])

    def test_decline_does_not_duplicate_spellings(self):
        dec = self.tmp / "d.md"
        self.run_du("decline", "gh", "1.2", dec=dec); self.run_du("decline", "gh", "v1.2.0", dec=dec)
        self.assertEqual(sum(l.startswith("gh ") for l in dec.read_text().splitlines()), 1)

    # TASK-615: project tools from scripts/local/dependency-updates.json (STEM_DEP_LOCAL), fake commands on PATH, no network
    def local_du(self, tools, *a, inst=None, entries=None, raw=None):
        bin = self.tmp / "bin"; bin.mkdir(exist_ok=True)
        for name, body in tools.items():
            f = bin / name; f.write_text("#!/bin/sh\n" + body + "\n"); f.chmod(0o755)
        loc = self.tmp / "local.json"
        if raw is not None: loc.write_text(raw)
        elif entries is not None: loc.write_text(json.dumps(entries))
        env = dict(os.environ, PATH=f"{bin}:{os.environ['PATH']}", STEM_DEP_LOCAL=str(loc), STEM_DEP_DECISIONS=str(self.tmp / "dec.md"))
        env.pop("STEM_DEP_INSTALLED", None); env.pop("STEM_DEP_LATEST", None)
        return subprocess.run([sys.executable, str(SCRIPTS / "dependency-updates.py"), *a], capture_output=True, text=True, env=env, cwd=ROOT)

    GH = ('case "$*" in\n'
          '"api repos/o/whosaid/releases/latest -q .tag_name") echo v1.77.0;;\n'
          '"api repos/o/ytdl/releases/latest -q .tag_name") echo 2026.12.12;;\n'
          '"release view v1.77.0 --repo o/whosaid --json body -q .body") echo "notes whosaid 1.77.0";;\n'
          '"release view 2026.12.12 --repo o/ytdl --json body -q .body") echo "notes ytdl 2026.12.12";;\n'
          'esac')
    TOOLS = {"gh": GH, "whosaid": "echo whosaid 1.5.0", "ytdl": "echo ytdl 2026.11.23"}
    ENTRIES = {"_comment": "ignored", "whosaid": ["whosaid --version", "github:o/whosaid"],
               "ytdl": ["ytdl --version", "gh api repos/o/ytdl/releases/latest -q .tag_name", "gh release view {tag} --repo o/ytdl --json body -q .body"]}

    def line(self, r, name):
        return next(l for l in r.stdout.splitlines() if l.startswith(name + " "))

    def test_project_tools_are_listed_with_the_stem_tools(self):
        r = self.local_du(self.TOOLS, "check", entries=self.ENTRIES)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(r.stderr, "")  # _comment is ignored silently
        self.assertEqual(self.line(r, "whosaid"), "whosaid installed=1.5.0 latest=1.77.0 update")
        self.assertEqual(self.line(r, "ytdl"), "ytdl installed=2026.11.23 latest=2026.12.12 update")
        for stem in ("backlog.md", "gh", "git", "python3"): self.line(r, stem)

    def test_changelog_uses_tag_as_printed_and_shorthand_default(self):  # v-prefixed and bare tags both work
        self.assertIn("notes whosaid 1.77.0", self.local_du(self.TOOLS, "changelog", "whosaid", entries=self.ENTRIES).stdout)
        self.assertIn("notes ytdl 2026.12.12", self.local_du(self.TOOLS, "changelog", "ytdl", entries=self.ENTRIES).stdout)
        legacy = {"whosaid": ["whosaid --version", "gh api repos/o/whosaid/releases/latest -q .tag_name", "gh release view v{v} --repo o/whosaid --json body -q .body"]}
        self.assertIn("notes whosaid 1.77.0", self.local_du(self.TOOLS, "changelog", "whosaid", entries=legacy).stdout)  # format of the automations project

    def test_decline_a_project_tool_and_newer_is_offered_again(self):
        self.assertEqual(self.local_du(self.TOOLS, "decline", "whosaid", "1.77.0", "privacy", entries=self.ENTRIES).returncode, 0)
        self.assertTrue(self.line(self.local_du(self.TOOLS, "check", entries=self.ENTRIES), "whosaid").endswith(" declined"))
        newer = dict(self.TOOLS, gh=self.GH.replace("echo v1.77.0", "echo v1.78.0"))
        self.assertTrue(self.line(self.local_du(newer, "check", entries=self.ENTRIES), "whosaid").endswith(" update"))

    def test_without_project_file_only_stem_tools(self):
        r = self.local_du(self.TOOLS, "check")  # no file written
        self.assertEqual(sorted(l.split()[0] for l in r.stdout.splitlines()), ["backlog.md", "gh", "git", "python3"]); self.assertEqual(r.stderr, "")

    def test_project_entry_replaces_a_stem_entry(self):
        r = self.local_du({"mypy": "echo python 9.9.9", "gh": self.GH}, "check", entries={"python3": ["mypy --version", "echo 10.0.0"]})
        self.assertEqual(self.line(r, "python3"), "python3 installed=9.9.9 latest=10.0.0 update")

    def test_npm_and_pypi_shorthand(self):
        tools = {"npm": 'echo 4.5.6', "curl": 'echo \'{"info": {"version": "7.8.9"}}\'', "a": "echo a 1.0.0", "b": "echo b 1.0.0"}
        r = self.local_du(tools, "check", entries={"a": ["a --version", "npm:pkg"], "b": ["b --version", "pypi:pkg"]})
        self.assertEqual(self.line(r, "a"), "a installed=1.0.0 latest=4.5.6 update"); self.assertEqual(self.line(r, "b"), "b installed=1.0.0 latest=7.8.9 update")
        c = self.local_du(tools, "changelog", "a", entries={"a": ["a --version", "npm:pkg"]})
        self.assertIn("https://www.npmjs.com/package/pkg/v/4.5.6", c.stdout)

    def test_broken_entries_and_file_are_not_fatal(self):
        bad = {"ok": ["a --version", "echo 2.0.0"], "one": ["only"], "two": [1, 2], "has space": ["a", "b"], "evil": ["a", "github:o/r;touch"], "txt": "not a list"}
        r = self.local_du({"a": "echo a 1.0.0"}, "check", entries=bad)
        self.assertEqual(r.returncode, 0); self.line(r, "ok"); self.line(r, "gh")
        for name in ("one", "two", "has space", "evil"): self.assertIn(f"entry '{name}' skipped", r.stderr)
        self.assertNotIn("evil installed", r.stdout)
        r = self.local_du({}, "check", raw="{not json")
        self.assertEqual(r.returncode, 0); self.assertIn("project tools skipped", r.stderr); self.line(r, "backlog.md")

    def test_every_pinned_tool_is_in_the_dependency_list(self):  # TASK-551: pins and DEPS must not drift
        sys.path.insert(0, str(SCRIPTS))
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("depupd", SCRIPTS / "dependency-updates.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        finally:
            sys.path.pop(0)
        self.assertTrue(m.pins())
        self.assertEqual(sorted(set(m.pins()) - set(m.DEPS)), [], "pinned in scripts/dependencies but missing in DEPS of dependency-updates.py")
        for name, cmd in m.pins().items():
            self.assertEqual(m.installed_cmd(name), cmd)  # the pin's check command is the one used


class DependencyCheck(SandboxRepo):
    """TASK-487: pinned tool versions; a mismatch prints the exact switch command and changes nothing."""
    def setUp(self):
        super().setUp()
        self.pin = run(["bash", "scripts/dependency-check.sh", "--version", "backlog.md"], self.repo).stdout.strip()
        self.bin = self.tmp / "only"; self.bin.mkdir()

    def fake(self, version, where=None):
        d = where or self.bin; d.mkdir(parents=True, exist_ok=True)
        (d / "backlog").write_text(f"#!/bin/sh\necho {version}\n"); (d / "backlog").chmod(0o755)
        return d / "backlog"

    def check(self, *args):
        return run(["bash", "scripts/dependency-check.sh", *args], self.repo, {"PATH": f"{self.bin}:/usr/bin:/bin"})

    def test_pinned_version_is_declared_once(self):
        self.assertRegex(self.pin, r"^\d+\.\d+\.\d+$")
        self.assertIn("@V", (ROOT / "SETUP.md").read_text())
        self.assertNotIn("brew install backlog-md", (ROOT / "SETUP.md").read_text())
        self.assertIn("backlog.md@$BACKLOG_VERSION", (ROOT / "docker/Dockerfile").read_text())

    def test_match_is_silent(self):
        self.fake(self.pin); r = self.check()
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_newer_and_older_print_switch_command(self):
        for v, word in (("99.0.0", "newer"), ("0.1.0", "older")):
            self.fake(v); r = self.check()
            self.assertEqual(r.returncode, 1)
            self.assertIn(f"DEPENDENCY MISMATCH: backlog.md {v} installed, STEM expects {self.pin} ({word}", r.stdout)
            self.assertIn(f"only after their yes", r.stdout)
            self.assertEqual("bring every other STEM project on this machine" in r.stdout, word == "older", v)  # upgrade order only before an upgrade (TASK-488)
            self.assertTrue(r.stdout.strip().endswith(f": npm i -g backlog.md@{self.pin}"), r.stdout)

    def test_also_version_is_accepted_silently(self):  # TASK-488: migration window, the main entry stays the install version
        (self.repo / "scripts/dependencies").write_text("backlog.md 2.0.0 backlog --version\nbacklog.md:also 1.5.0\n")
        self.fake("1.5.0"); self.assertEqual((self.check().returncode, self.check().stdout), (0, ""))
        self.assertEqual(self.check("--version", "backlog.md").stdout.strip(), "2.0.0")
        self.fake("1.4.0"); r = self.check()
        self.assertIn("STEM expects 2.0.0", r.stdout); self.assertIn("npm i -g backlog.md@2.0.0", r.stdout)

    def test_also_caret_accepts_later_versions_of_the_same_major(self):  # TASK-630
        (self.repo / "scripts/dependencies").write_text("backlog.md 1.57.4 backlog --version\nbacklog.md:also ^2.0.5\n")
        for v, ok in (("1.57.4", True), ("2.0.5", True), ("2.0.10", True), ("2.1.0", True), ("2.0.4", False), ("1.58.0", False), ("3.0.5", False)):
            self.fake(v); self.assertEqual(self.check().returncode, 0 if ok else 1, v)
        (self.bin / "backlog").unlink(); self.assertIn("DEPENDENCY MISSING", self.check().stdout)

    def test_missing_prints_install_command(self):
        r = self.check()
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"DEPENDENCY MISSING: backlog.md not found; STEM expects {self.pin}.", r.stdout)
        self.assertIn(f"npm i -g backlog.md@{self.pin}", r.stdout)

    def test_homebrew_install_is_uninstalled_first(self):
        real = self.fake("99.0.0", self.tmp / "Cellar/backlog-md/99.0.0/bin")
        (self.bin / "backlog").symlink_to(real)
        self.assertIn(f"brew uninstall backlog-md && npm i -g backlog.md@{self.pin}", self.check().stdout)

    def test_local_file_overrides_and_lists(self):
        self.fake("99.0.0"); (self.repo / "scripts/local").mkdir()
        (self.repo / "scripts/local/dependencies").write_text("# project\nbacklog.md 99.0.0 backlog --version\nlistonly 1.0.0\ntool  2.0.0   nosuchtool --version\n")
        r = self.check()
        self.assertNotIn("backlog.md", r.stdout); self.assertNotIn("listonly", r.stdout)
        self.assertIn("DEPENDENCY MISSING: tool not found; STEM expects 2.0.0.", r.stdout)
        self.assertIn("ask the user how they install tool", r.stdout)
        self.assertEqual(self.check("--version", "backlog.md").stdout.strip(), "99.0.0")
        self.assertEqual(self.check("--version", "nope").returncode, 1)

    def test_crlf_and_unreadable_version(self):  # review of TASK-487: Windows CRLF checkout, broken install
        self.fake(self.pin); d = self.repo / "scripts/dependencies"; d.write_text(d.read_text().replace("\n", "\r\n"))
        self.assertEqual(self.check().stdout, "")
        (self.bin / "backlog").write_text("#!/bin/sh\necho illegal hardware instruction\n")
        self.assertIn("DEPENDENCY UNREADABLE: backlog.md is installed", self.check().stdout)

    def test_sandbox_standalone_still_lists(self):  # review of TASK-487: sandbox.sh copied alone must not exit silently
        b = self.tmp / "solo"; b.mkdir(); shutil.copy(self.repo / "scripts/sandbox.sh", b / "sandbox.sh")
        (self.bin / "docker").write_text("#!/bin/sh\nexit 0\n"); (self.bin / "docker").chmod(0o755)
        r = run(["bash", str(b / "sandbox.sh"), "list"], self.tmp, {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.tmp)})
        self.assertNotEqual(r.returncode, 127, r.stderr)

    def test_session_start_shows_mismatch(self):
        self.fake("99.0.0")
        out = run(["bash", "scripts/session-start.sh"], self.repo, {**self.env, "STEM_OFFLINE": "1", "PATH": f"{self.bin}:{self.nogh}:/usr/bin:/bin"}).stdout
        self.assertIn("DEPENDENCY MISMATCH: backlog.md 99.0.0", out)
        self.assertNotIn("DEPENDENCY", run(["bash", "scripts/session-start.sh"], self.repo, {**self.env, "STEM_OFFLINE": "1"}).stdout)


class CommitMsgHook(SandboxRepo):
    def msg(self, text):
        f = self.tmp / "MSG"; f.write_text(text)
        return run(["bash", str(self.repo / "scripts/githooks/commit-msg"), str(f)], self.repo)

    def test_accepts_task_and_exempt_subjects(self):
        for text in ("TASK-7: fix x\n", "TASK-7, TASK-12: fix x\n\nbody", "# comment\nTASK-3: y\n", "Merge branch 'a'", "Revert \"x\"",
                     "fixup! TASK-1: a", "Release 1.2.0", "Release: 1.2.1", "Handoff 2026-11-04", "Handoff: notes", "Initial commit", "Set up STEM", "retro: r1 P1 add pitfall"):
            self.assertEqual(self.msg(text).returncode, 0, text)

    def test_rejects_others(self):
        for text in ("fix x", "docs: y", "retro:x", "TASK-7 fix", "TASK-: x", "task-7: x", "TASK-7:", "Handoffs x", "Handoff:x", "\n"):
            r = self.msg(text)
            self.assertEqual(r.returncode, 1, text); self.assertIn("TASK-<n>", r.stderr)

    def test_xs_commits_are_limited_in_size(self):  # TASK-683
        msg = self.repo / "msg"
        msg.write_text("XS: fix typo\n")
        def check(files, env=None):
            run(["git", "reset", "-q"], self.repo)
            for n, text in files.items():
                (self.repo / n).write_bytes(text)
                run(["git", "add", n], self.repo)
            return run(["bash", str(self.repo / "scripts/githooks/commit-msg"), str(msg)], self.repo, env).returncode
        run(["git", "add", "-A"], self.repo)
        run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "Initial commit"], self.repo)
        self.assertEqual(check({"a": b"1\n2\n3\n", "b": b"1\n2\n"}), 0)
        self.assertEqual(check({"a": b"1\n2\n3\n4\n5\n6\n"}), 1)
        self.assertEqual(check({"a": b"1\n", "b": b"1\n", "c": b"1\n"}), 1)
        self.assertEqual(check({"bin": b"\x00\x01"}), 1)
        self.assertEqual(check({"a": b"1\n"}, dict(os.environ, STEM_TRON_RUN="1")), 1)
        msg.write_text("XS:\n")
        self.assertEqual(check({"a": b"1\n"}), 1)

    def test_real_commit_blocked_and_allowed_with_hook(self):
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        (self.repo / "a.txt").write_text("a\n"); run(["git", "add", "a.txt"], self.repo)
        self.assertNotEqual(run(["git", "commit", "-qm", "bad subject"], self.repo).returncode, 0)
        self.assertEqual(run(["git", "commit", "-qm", "TASK-1: ok"], self.repo).returncode, 0)


class RetroMetrics(SandboxRepo):
    def test_snapshot_never_overwrites_same_day_baseline(self):
        self.task(1); self.commit("TASK-1 done")
        for _ in range(2): run(["bash", "scripts/retro-metrics.sh", "--snapshot", "2000-01-01"], self.repo, self.env)
        self.assertEqual(len(list((self.repo / "docs/agent/baselines").glob("*.txt"))), 2)

    def test_exit_zero_without_extra_script(self):  # TASK-513
        self.task(1); self.commit("TASK-1 done")
        self.assertFalse((self.repo / "scripts/local/retro-metrics-extra.sh").exists())
        self.assertEqual(run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).returncode, 0)
        (self.repo / "scripts/local").mkdir(exist_ok=True)
        (self.repo / "scripts/local/retro-metrics-extra.sh").write_text("exit 3\n")
        self.assertEqual(run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).returncode, 0)

    def test_escaped_defects_one_per_fix_commit(self):  # TASK-513
        for n in (1, 2, 3):
            self.task(n); (self.repo / "shared.txt").write_text(f"v{n}\n"); self.commit(f"TASK-{n}: change")
        (self.repo / "shared.txt").write_text("fixed\n"); self.commit("TASK-4: fix shared file")
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertRegex(out, r"escaped defects[^\n]*: 1 \(3 tasks affected")

    def test_meta_share_split_by_kind_and_size(self):  # TASK-571
        self.task(1, extra=""); self.task(2)
        (self.repo / "backlog/tasks/task-1 - T1.md").write_text("---\nid: TASK-1\nstatus: Done\nlabels: [size-S]\n---\n")
        for i, m in enumerate(("TASK-1: feature", "TASK-1: sync mirror", "Release 1.0.0", "TASK-2: other")):
            (self.repo / "f.txt").write_text(f"{i}\n"); self.commit(m)
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertRegex(out, r"meta split of \d+ commits: release 1 \(\d+ %\), meta 1 ")
        self.assertRegex(out, r"size S: 1 tasks, 2\.0 commits/task, meta share 50 %")
        self.assertRegex(out, r"size unsized: 1 tasks, 1\.0 commits/task, meta share 0 %")

    def test_report_lists_run_time_per_label(self):  # run_stats.py
        self.task(1); self.commit("TASK-1 done")
        (self.repo / ".agent-logs").mkdir(exist_ok=True)
        (self.repo / ".agent-logs/runs.tsv").write_text("1790000000\tunit\tPASS\t0\t120.0\t1.0\tx.log\n")
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertIn("unit: 1 runs, 2.0 min, median 120s, outliers 0", out)

    def test_counts_tasks_and_untracked_commits(self):
        self.task(1); self.task(2, status="To Do"); self.commit("TASK-1 done")
        (self.repo / "x.txt").write_text("x"); self.commit("quick fix without id")
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertIn("tasks: 1 done, 1 open", out)
        self.assertRegex(out, r"this repo: 2 commits, 0 handoff, 1 without task ID \(50 %\)")
        (self.repo / "x.txt").write_text("y"); self.commit("XS: fix typo")
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertRegex(out, r"this repo: 3 commits, 0 handoff, 1 without task ID \(33 %\).*, 1 XS")

    def test_since_time_applies_to_commits_and_accepted_tasks(self):
        self.task(1, updated="2026-10-23 08:00"); self.task(2, updated="2026-10-23 12:00")
        self.commit("TASK-1 done")
        out = run(["bash", "scripts/retro-metrics.sh", "2026-10-23 10:00"], self.repo, {**self.env, "TZ": "UTC"}).stdout
        self.assertIn("since 2026-10-23 10:00", out)
        self.assertRegex(out, r"accepted tasks in period \(Done, updated since 2026-10-23 10:00 local = 2026-10-23 10:00 UTC\): 1")

    def test_since_time_is_converted_to_utc_for_task_dates(self):
        self.task(1, updated="2026-10-30 22:37")  # UTC = 23:37 in Europe/Berlin (CET)
        self.commit("TASK-1 done")
        env = {**self.env, "TZ": "Europe/Berlin"}
        def accepted(since):
            return run(["bash", "scripts/retro-metrics.sh", since], self.repo, env).stdout
        out = accepted("2026-10-30 22:55")  # local 22:55 = 21:55 UTC, before the update
        self.assertIn("2026-10-30 21:55 UTC): 1", out)
        self.assertIn("2026-10-30 22:40 UTC): 0", accepted("2026-10-30 23:40"))  # local 23:40 = 22:40 UTC, after it
        env["TZ"] = "UTC"
        self.assertIn("2026-10-30 22:55 UTC): 0", accepted("2026-10-30 22:55"))

    def test_context_report_since_is_local_time(self):
        d = self.tmp / "tr"; d.mkdir()
        rec = lambda ts: json.dumps({"type": "assistant", "timestamp": ts, "message": {"usage": {"input_tokens": 1, "output_tokens": 1}}})
        (d / "s.jsonl").write_text(rec("2026-10-30T22:37:00.000Z") + "\n")
        def turns(since):
            r = run([sys.executable, str(SCRIPTS / "context-report.py"), "--since", since, str(d)], self.tmp, {**self.env, "TZ": "Europe/Berlin"})
            return r.stdout
        self.assertNotEqual(turns("2026-10-30 22:55"), turns("2026-10-30 23:40"))  # 22:37 UTC is in the first window only

    def test_new_process_lines(self):
        self.task(1, updated="2026-10-23 12:00"); self.task(2, status="In Progress", extra="- [ ] #1 open")
        self.commit("TASK-1/2 combined"); run(["git", "tag", "v1"], self.repo)
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertIn("this repo: releases (tags) 1, commits with several task IDs 1", out)
        self.assertIn("task intake in period: 2 created, 1 done", out)
        self.assertIn("In Progress with unchecked criteria (possibly waiting on an outside event): TASK-2", out)
        self.assertIn("oldest open task: TASK-2, created 2026-10-01", out)

    def test_sync_commits_and_retro_skill_growth(self):
        self.task(1); sk = self.repo / ".claude/skills/retro"; sk.mkdir(parents=True, exist_ok=True)
        (sk / "SKILL.md").write_text("x" * 100)
        old = "2020-01-01T10:00:00"; os.environ.update(GIT_AUTHOR_DATE=old, GIT_COMMITTER_DATE=old)
        try: self.commit("TASK-1 retro skill")
        finally: del os.environ["GIT_AUTHOR_DATE"], os.environ["GIT_COMMITTER_DATE"]
        (sk / "SKILL.md").write_text("x" * 160); self.commit("TASK-1: synced from product")
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertRegex(out, r"this repo: harness-product sync commits 1 \(50 %")
        self.assertIn("retro skill size: 160 bytes (no earlier version before 2000-01-01)", out)
        out = run(["bash", "scripts/retro-metrics.sh", "2021-01-01"], self.repo, self.env).stdout
        self.assertIn("retro skill size: 160 bytes (growth since 2021-01-01: 60 bytes)", out)

    def test_rework_and_defects_are_derived_from_git_and_legacy_lines_still_read(self):  # TASK-514
        env = dict(self.env)
        def commit_at(msg, ts):
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = ts
            run(["git", "add", "-A"], self.repo); return run(["git", "commit", "-qm", msg], self.repo, env)
        self.task(1, updated="2026-10-23 12:00"); commit_at("TASK-1: done", "2026-10-23T12:00:00+0000")
        (self.repo / "a.txt").write_text("a"); commit_at("TASK-1: rework a", "2026-10-23T12:30:00+0000")
        (self.repo / "b.txt").write_text("b"); commit_at("TASK-1: rework b", "2026-10-23T13:00:00+0000")
        self.task(2, updated="2026-10-23 14:00", extra="Outcome: corrections=2 rework=10min defects=1"); commit_at("TASK-2: done", "2026-10-23T14:00:00+0000")
        (self.repo / "c.txt").write_text("c"); commit_at("TASK-3: fix bug of TASK-2", "2026-10-23T15:00:00+0000")
        (self.repo / "d.txt").write_text("d"); commit_at("TASK-3: refactor, mentions TASK-2", "2026-10-23T15:10:00+0000")   # not a fix
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertIn("post-acceptance record (derived from git): 2 rework commit(s), 60 min after Done, in 1 of 2 accepted tasks; later defects 1", out)
        self.assertIn("legacy Outcome lines: 1 of 2 accepted tasks (0 with unknown values); corrections 2, defects 1", out)
        self.assertRegex(out, r"meta share of commits")

    def test_corrections_line_comes_from_transcripts_and_unlinked_tasks_stay_unknown(self):  # TASK-517
        env = dict(self.env); home = self.tmp / "home"; env["HOME"] = str(home)
        def commit_at(msg, ts):
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = ts
            run(["git", "add", "-A"], self.repo); return run(["git", "commit", "-qm", msg], self.repo, env)
        self.task(1, updated="2026-10-23 12:00"); commit_at("TASK-1: done", "2026-10-23T12:00:00+0000")
        self.task(2, updated="2026-10-23 14:00"); commit_at("TASK-2: done", "2026-10-23T14:00:00+0000")   # no session near it: unknown
        d = home / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(self.repo)); d.mkdir(parents=True)
        u = lambda t: {"type": "user", "timestamp": t, "message": {"content": "hm"}}
        write_jsonl(d / "aaaaaaaa-s.jsonl", [u("2026-10-23T11:50:00Z"), u("2026-10-23T12:03:00Z"), u("2026-10-23T12:08:00Z"), u("2026-10-23T12:09:00Z")])
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, env).stdout
        self.assertIn("user corrections after Done (derived from transcripts): 3 in 1 accepted tasks with a linked session", out)

    def test_repo_option_adds_second_repository(self):
        self.task(1); self.commit("TASK-1 done")
        other = self.tmp / "product"; other.mkdir(); run(["git", "init", "-q", "-b", "main"], other)
        (other / "a").write_text("a"); run(["git", "add", "-A"], other); run(["git", "commit", "-qm", "Handoff update"], other)
        out = run(["bash", "scripts/retro-metrics.sh", "--repo", str(other), "2000-01-01"], self.repo, self.env).stdout
        self.assertRegex(out, r"repo .*product: 1 commits, 1 handoff, 1 without task ID")

    def test_escaped_defects_counts_fix_by_another_task(self):  # TASK-387
        self.task(1); self.task(2)
        (self.repo / "src.txt").write_text("a"); self.commit("TASK-1: add feature")
        (self.repo / "src.txt").write_text("b"); self.commit("TASK-1: fix own typo")  # same task: not escaped
        (self.repo / "other.txt").write_text("o"); self.commit("TASK-2: fix unrelated file")  # no shared file
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertIn("one per fix commit): 0", out)
        (self.repo / "src.txt").write_text("c"); self.commit("TASK-2: fix broken feature")
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo, self.env).stdout
        self.assertIn("per fix commit): 1 (1 tasks affected: TASK-1 <- TASK-2)", out)

    def test_no_intent_line_notice(self):  # TASK-557: the Intent line is optional, nothing nags about it
        self.task(1, status="To Do", extra="<!-- SECTION:DESCRIPTION:BEGIN -->\nJust the what\n<!-- SECTION:DESCRIPTION:END -->")
        f = "backlog/tasks/task-1 - T1.md"
        r = run(["bash", "scripts/check-backlog.sh", str(self.repo / f)], self.repo, self.env)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("Intent", r.stdout + r.stderr)
        run(["git", "add", f], self.repo)
        h = run(["bash", "scripts/githooks/pre-commit"], self.repo, self.env)
        self.assertNotIn("Intent", h.stdout + h.stderr)

    def test_waiting_label_without_wait_line_notice(self):  # TASK-526
        d = self.repo / "backlog/tasks"
        def task(n, status, labels, extra=""):
            (d / f"task-{n} - T{n}.md").write_text(f"---\nid: TASK-{n}\ntitle: T{n}\nstatus: {status}\nupdated_date: '2026-10-20 10:00'\n{labels}\n---\n\n{extra}\n")
        task(1, "To Do", "labels:\n  - size-S\n  - waiting")                                  # flagged
        task(2, "To Do", "labels:\n  - waiting", "Wait: next retro after 2026-12-10")           # has Wait:
        task(3, "To Do", "labels: [waiting, size-M]")                                             # flagged (inline list)
        task(4, "To Do", "labels:\n  - size-S", "- waiting for nothing")                          # not labeled
        task(5, "In Progress", "labels:\n  - waiting")                                           # only To Do is checked
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(r.returncode, 0)   # notice only
        self.assertIn("notice: 2 task(s) labeled 'waiting' lack a 'Wait:' line", r.stdout)
        self.assertIn("TASK-1", r.stdout); self.assertIn("TASK-3", r.stdout)
        for n in (2, 4, 5): self.assertNotIn(f"TASK-{n}", r.stdout)

    def test_duplicate_ids_reported_by_backlog_check(self):
        self.task(1); (self.repo / "backlog/tasks/task-1 - copy.md").write_text((self.repo / "backlog/tasks/task-1 - T1.md").read_text())
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("duplicate task id: task-1", r.stdout)

    def test_plan_check_needed_for_size_m_l_and_no_outcome_line_required(self):  # TASK-444 AC#3, TASK-514 AC#2
        d = self.repo / "backlog/tasks"
        def task(n, labels, extra, updated="2026-12-01 10:00"):
            (d / f"task-{n} - T{n}.md").write_text(f"---\nid: TASK-{n}\ntitle: T{n}\nstatus: Done\nupdated_date: '{updated}'\nlabels:\n  - {labels}\n---\n\n{extra}\n")
        task(1, "size-M", "no plan check here")                                   # flagged
        task(2, "size-M", "Plan check: adjacent states ok; defect class X; siblings searched")
        task(3, "size-S", "no Outcome line, size-S exempt")
        task(4, "size-S", "Outcome: corrections=0 rework=0min defects=unknown")   # legacy line, no Wait: needed any more
        task(6, "size-L", "x", updated="2026-11-29 10:00")                         # before the cutoff: not reported
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("TASK-1: size-M/L/XL task Done without a 'Plan check:' line", r.stdout)
        self.assertNotIn("Outcome", r.stdout)
        for n in (2, 3, 4, 6): self.assertNotIn(f"TASK-{n}:", r.stdout)

    def test_decision_record_needs_sections_and_valid_status(self):
        d = self.repo / "backlog/decisions"; d.mkdir(parents=True)
        ok = "---\nid: decision-1\ntitle: T\ndate: 2026-01-01\nstatus: accepted\n---\n## Context\nc\n\n## Decision\nd\n\n## Consequences\ne\n"
        (d / "decision-1 - ok.md").write_text(ok)
        self.assertEqual(run(["bash", "scripts/check-backlog.sh"], self.repo, self.env).returncode, 0)
        (d / "decision-2 - bad.md").write_text(ok.replace("decision-1", "decision-2").replace("## Consequences\ne\n", "").replace("accepted", "maybe"))
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("decision-2: decision record lacks section '## Consequences'", r.stdout)
        self.assertIn("decision-2: invalid decision status 'maybe'", r.stdout)
        self.assertNotIn("decision-1", r.stdout)


class XlMandate(SandboxRepo):
    """TASK-641 (R-XL): start gate, done gate and session-start line of size-XL tasks; every gate case runs with and without python3."""
    OK = "Alignment: 2026-12-26, 9 questions, delegated from none\nPlan check: ok\nevidence: run.sh t PASS x.log\nXL review: other session, full scope, sample 32/320, 1 failed, up to SHA, pass\nuser-accepted: the product"

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ); env.start(); self.addCleanup(env.stop)   # write caches as in CI, whatever the local settings hide
        for k in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX"): os.environ.pop(k, None)
        (self.repo / ".gitignore").write_text("__pycache__/\n")   # as shipped: "git add -A" must not commit caches as rework
        self.xl(1, "To Do", ""); self.commit("TASK-1: created")
        self.OK = self.OK.replace("SHA", self.head()); self.LINE = self.OK.splitlines()[3]

    def head(self): return run(["git", "rev-parse", "--short=10", "HEAD"], self.repo).stdout.strip()

    def xl(self, n, status, notes, labels="labels:\n  - size-XL", plan="", title="T"):
        for old in (self.repo / "backlog/tasks").glob(f"task-{n} - *.md"): old.unlink()
        (self.repo / f"backlog/tasks/task-{n} - {title}.md").write_text(
            f"---\nid: TASK-{n}\ntitle: {title}\nstatus: {status}\nupdated_date: '2026-12-26 10:00'\n{labels}\n---\n\n<!-- SECTION:PLAN:BEGIN -->\n{plan}\n<!-- SECTION:PLAN:END -->\n"
            f"<!-- SECTION:NOTES:BEGIN -->\n{notes}\n<!-- SECTION:NOTES:END -->\n")

    def test_unstaged_task_cannot_mask_staged_xl_transition(self):
        self.xl(1, "Done", "")
        run(["git", "add", "backlog/tasks"], self.repo)
        (self.repo / "backlog/tasks/task-1 - T.md").unlink()
        deleted = run(["bash", "scripts/githooks/pre-commit"], self.repo, self.env)
        self.assertIn("refusing partial task commit", deleted.stderr)
        self.xl(1, "In Progress", "Alignment: 2026-12-26, migrated")
        r = run(["bash", "scripts/githooks/pre-commit"], self.repo, self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing partial task commit", r.stderr)
        run(["git", "add", "backlog/tasks"], self.repo)
        r = run(["bash", "scripts/githooks/pre-commit"], self.repo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_title_is_not_an_xl_label_in_partial_stage(self):
        for text in ("before", "after"):
            self.xl(1, "In Progress", text, labels="labels: [size-S]", title="about size-XL")
            if text == "before": run(["git", "add", "backlog/tasks"], self.repo)
        result = run(["bash", "scripts/githooks/pre-commit"], self.repo, self.env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def counter(self, body, n=1, add=True):
        p = self.repo / f"scripts/local/remaining-task-{n}.sh"; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body + "\n")
        if add:   # a commit without the task ID: a counter staged or committed for the task after the review would count as rework
            run(["git", "add", "-A"], self.repo); run(["git", "commit", "-q", "-m", "Handoff", "--", str(p.relative_to(self.repo))], self.repo)

    def check(self, *files):
        """Both implementations must agree; returns (exit code, output)."""
        py = self.repo / "scripts/check-backlog-done.py"; res = []
        for gone in (False, True):
            if gone: py.rename(py.with_suffix(".off"))
            try: r = run(["bash", "scripts/check-backlog.sh", *files], self.repo, self.env)
            finally:
                if gone: py.with_suffix(".off").rename(py)
            res.append((r.returncode, r.stdout))
        self.assertEqual(res[0], res[1])
        return res[0]

    def one(self, n=1): return self.check(*[str(p.relative_to(self.repo)) for p in (self.repo / "backlog/tasks").glob(f"task-{n} - *.md")])

    def refused(self, needle):
        rc, out = self.one(); self.assertEqual(rc, 1, out); self.assertIn(needle, out); return out

    def test_in_progress_needs_the_alignment_line(self):
        self.xl(1, "In Progress", "")
        self.refused("TASK-1: size-XL task In Progress without an 'Alignment: <date>, ...' notes line")
        self.xl(1, "In Progress", "", plan="Alignment: 2026-12-26, 9 questions, delegated from none")   # only the notes count
        self.refused("Alignment")
        self.xl(1, "In Progress", "Alignment: <date>, <n> questions"); self.refused("Alignment")          # template text
        self.xl(1, "In Progress", "Alignment: 2026-12-26, 9 questions, delegated from question 4")
        self.assertEqual(self.one(), (0, ""))
        self.xl(1, "In Progress", "", labels="labels: [tooling, size-XL]"); self.refused("Alignment")     # inline list
        self.xl(1, "In Progress", "", labels="labels:\n  - size-L"); self.assertEqual(self.one(), (0, ""))
        self.xl(1, "To Do", ""); self.assertEqual(self.one(), (0, ""))

    def test_done_needs_the_counter(self):
        self.xl(1, "Done", self.OK); self.refused("remaining-task-1.sh is missing or not in git")
        self.counter("echo 0", add=False); self.refused("missing or not in git")

    def test_done_is_refused_while_items_are_open(self):
        self.xl(1, "Done", self.OK)
        for body, needle in (("echo total 0; echo 13637", "reports 13637 open item(s)"), ("echo 0; exit 3", "failed (exit 3)"),
                             ("echo 0; echo done", "is not a number"), ("true", "is not a number")):
            self.counter(body); self.refused(needle)
        self.counter("echo 5"); self.counter("echo 0", add=False); self.refused("has unstaged changes")

    def test_done_needs_the_independent_review(self):
        self.counter("echo 0"); self.xl(1, "Done", self.OK.replace(self.LINE + "\n", ""))
        self.assertNotIn("user-accepted", self.refused("no 'XL review: <who>, <scope>, <result>' notes line"))

    def test_done_needs_the_users_acceptance_after_the_review(self):
        self.counter("echo 0"); self.xl(1, "Done", self.OK.replace("user-accepted: the product", ""))
        self.assertNotIn("no 'XL review", self.refused("no 'user-accepted: <what>' notes line"))
        self.xl(1, "Done", self.OK.replace("user-accepted: the product", "").replace("Plan check", "user-accepted: the mandate\nPlan check"))
        self.refused("after the last 'XL review:' line")

    def review(self, old, new):
        self.xl(1, "Done", self.OK.replace(old, new))

    def test_the_review_sample_must_be_large_enough_and_pass(self):
        self.counter("echo 0"); self.commit("Handoff")
        for sample, needle in (("31/320, 0", "31/320 is too small (at least 32)"), ("9/40, 0", "too small (at least 10)"), ("7/8, 0", "too small (at least 8)"),
                               ("32/320, 2", "2 of 32 sampled items failed"), ("20/200, 1", "1 of 20 sampled items failed"), ("33/32, 0", "impossible"), ("5/5, 6", "impossible")):
            self.review("32/320, 1", sample); self.refused(needle)
        for sample in ("32/320, 1", "21/200, 1", "8/8, 8", "320/320, 40", "010/040, 0", "0/0, 0"):
            self.review("32/320, 1", sample); self.assertEqual(self.one(), (0, ""), sample)
        self.review("sample 32/320, 1 failed, ", ""); self.refused("names its 'sample <checked>/<total>")

    def test_code_after_the_reviewed_commit_needs_another_review(self):
        self.counter("echo 0"); self.commit("Handoff"); old = self.head(); self.review(self.LINE, self.LINE.split(", up to")[0]); self.refused("names no reviewed commit")
        self.review(self.LINE, self.LINE.split("up to")[0] + "up to 1234567890, pass"); self.refused("commit 1234567890 is not in the history")
        ok = self.LINE.split("up to")[0] + f"up to {old}, pass"
        (self.repo / "README.md").write_text("text\n"); (self.repo / "docs/agent").mkdir(parents=True, exist_ok=True); (self.repo / "docs/agent/review-lite.jsonl").write_text("{}\n")
        def commit(msg): self.xl(1, "In Progress", "Alignment: x"); self.commit(msg); self.review(self.LINE, ok)   # a committed Done would switch the gate off
        commit("TASK-1: text"); self.assertEqual(self.one(), (0, ""))
        (self.repo / "other.py").write_text("a = 1\n"); commit("TASK-10, TASK-2: other work"); self.assertEqual(self.one(), (0, ""))
        (self.repo / "ä b.py").write_text("a = 1\n"); (self.repo / "app.py").write_text("a = 1\n"); commit("TASK-3, TASK-1: rework")
        self.refused(f"code changed after the reviewed commit {old}: app.py and 1 more")
        self.review(self.LINE, f"{ok}\nXL review: other session, rework, sample unchanged, up to {self.head()}, pass"); self.assertEqual(self.one(), (0, ""))
        (self.repo / "late.py").write_text("a = 1\n"); self.assertEqual(self.one(), (0, "")); run(["git", "add", "late.py"], self.repo); self.refused(": late.py (review")

    def test_a_later_sample_cannot_hide_an_earlier_one(self):
        self.counter("echo 0"); first = self.LINE.replace("32/320, 1", "32/320, 9")
        for later in ("3/3, 0", "32/320, 0", "64/320, 1"):
            self.review(self.LINE, first + "\n" + self.LINE.replace("32/320, 1", later)); self.refused("is smaller than an earlier one")
        self.review(self.LINE, first + "\n" + self.LINE.replace("32/320, 1", "320/320, 12")); self.assertEqual(self.one(), (0, ""))
        self.review(self.LINE, first + "\nScope change: only part A (user, 2026-12-29)\n" + self.LINE.replace("32/320, 1", "10/40, 0")); self.assertEqual(self.one(), (0, ""))
        self.review(self.LINE, "Scope change: only part A (user, 2026-12-01)\n" + first + "\n" + self.LINE.replace("32/320, 1", "3/3, 0")); self.refused("is smaller than an earlier one")
        self.review(self.LINE, self.LINE + "\nScope change: only part A (user, 2026-12-29)"); self.assertEqual(self.one(), (0, ""))

    def test_only_code_of_this_task_counts_as_rework(self):
        self.counter("echo 0")
        def change(name, msg, body="a = 1\n"): self.xl(1, "In Progress", "Alignment: x"); (self.repo / name).write_text(body); self.commit(msg); self.xl(1, "Done", self.OK)
        change("x.py", "TASK-7: follow-up of TASK-1, other work"); change("y.py", "TASK-1.2: subtask"); change('say "hi".md', "TASK-1: text")
        self.assertEqual(self.one(), (0, ""))
        change("requirements.txt", "TASK-1: dependency", "x\n"); self.refused(": requirements.txt (review")
        self.OK = self.OK.replace(self.LINE.split("up to ")[1], self.head() + ", pass"); self.LINE = self.OK.splitlines()[3]
        self.xl(1, "Done", self.OK); self.assertEqual(self.one(), (0, ""))
        run(["git", "mv", "x.py", "x.md"], self.repo); self.refused(": x.py (review"); run(["git", "mv", "x.md", "x.py"], self.repo)
        change("z.py", 'Revert "TASK-1: something"'); self.refused(": z.py (review")

    def conflict(self, into, other):
        """Merges other into into with a conflict in app.py and leaves the merge open with the conflict resolved."""
        run(["git", "checkout", "-q", into], self.repo); r = run(["git", "merge", "-q", other], self.repo); self.assertNotEqual(r.returncode, 0)
        (self.repo / "app.py").write_text("merged\n"); run(["git", "add", "-A"], self.repo)

    def test_merge_with_a_conflict_accepts_the_finished_task_in_both_directions(self):
        (self.repo / "app.py").write_text("old\n"); self.counter("echo 0"); self.commit("Handoff"); base = run(["git", "branch", "--show-current"], self.repo).stdout.strip()
        run(["git", "checkout", "-q", "-b", "xl"], self.repo); (self.repo / "app.py").write_text("xl\n"); self.commit("TASK-1: work")
        self.xl(1, "Done", self.OK.replace(self.LINE.split("up to ")[1], self.head() + ", pass")); self.assertEqual(self.one(), (0, "")); self.commit("TASK-1: done")
        run(["git", "checkout", "-q", "-b", "feature", base], self.repo); (self.repo / "app.py").write_text("feature\n"); self.commit("TASK-2: work")
        self.conflict("feature", "xl"); self.assertEqual(self.one(), (0, "")); run(["git", "merge", "--abort"], self.repo)
        self.conflict("xl", "feature"); self.assertEqual(self.one(), (0, ""))

    def test_clean_merge_after_the_review_is_no_rework(self):
        lines = [f"{i}\n" for i in range(20)]; f = self.repo / "app.py"; f.write_text("".join(lines)); self.counter("echo 0"); self.commit("Handoff")
        base = run(["git", "branch", "--show-current"], self.repo).stdout.strip()
        run(["git", "checkout", "-q", "-b", "task-1"], self.repo); f.write_text("".join(["a\n", *lines[1:]])); self.commit("TASK-1: work"); reviewed = self.head()
        run(["git", "checkout", "-q", base], self.repo); f.write_text("".join([*lines[:-1], "z\n"])); self.commit("TASK-2: work")
        run(["git", "checkout", "-q", "task-1"], self.repo); r = run(["git", "merge", "-q", "--no-edit", base], self.repo); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("into task-1", run(["git", "log", "-1", "--format=%s"], self.repo).stdout)
        self.xl(1, "Done", self.OK.replace(self.LINE.split("up to ")[1], reviewed + ", pass")); self.assertEqual(self.one(), (0, ""))

    def test_code_changed_only_in_a_merge_commit_and_a_lost_commit(self):
        (self.repo / "app.py").write_text("old\n"); self.counter("echo 0"); self.commit("Handoff"); base = run(["git", "branch", "--show-current"], self.repo).stdout.strip()
        run(["git", "checkout", "-q", "-b", "side"], self.repo); (self.repo / "app.py").write_text("side\n"); self.commit("TASK-2: work")
        run(["git", "checkout", "-q", base], self.repo); (self.repo / "app.py").write_text("main\n"); self.commit("TASK-3: work"); reviewed = self.head()
        self.conflict(base, "side"); self.commit("TASK-1: merge")
        self.xl(1, "Done", self.OK.replace(self.LINE.split("up to ")[1], reviewed + ", pass")); self.refused(": app.py (review")
        run(["git", "commit", "-q", "--amend", "-m", "TASK-1: merge, reworded"], self.repo); lost = run(["git", "rev-parse", "--short=10", "HEAD@{1}"], self.repo).stdout.strip()
        self.xl(1, "Done", self.OK.replace(self.LINE.split("up to ")[1], lost + ", pass")); self.refused("after a rebase the reviewer confirms the new commit")

    def test_done_passes_with_everything_and_needs_a_plan_check(self):
        self.counter("echo 3 checked; echo 0; echo"); self.xl(1, "Done", self.OK); self.assertEqual(self.one(), (0, ""))
        self.xl(1, "Done", self.OK.replace("Plan check: ok\n", "")); self.refused("size-M/L/XL task Done without a 'Plan check:' line")

    def test_old_done_task_does_not_run_its_counter_again(self):
        self.counter("echo 0"); self.xl(1, "Done", self.OK); self.commit("TASK-1: done")
        self.counter("touch ran; echo 7"); self.xl(1, "Done", "Plan check: ok\nedited later", title="New title")   # also after a new title
        self.assertEqual(self.one(), (0, "")); self.assertFalse((self.repo / "ran").exists())

    def test_scan_of_all_tasks_never_runs_a_counter(self):
        self.counter("touch ran; echo 7"); self.xl(1, "Done", self.OK)
        self.assertEqual(self.check(), (0, "")); self.assertFalse((self.repo / "ran").exists())
        self.refused("reports 7 open item(s)"); self.assertTrue((self.repo / "ran").exists())

    def test_two_status_names_have_no_start_gate(self):
        (self.repo / "backlog/config.yml").write_text('statuses: ["Open", "Closed"]\n')
        self.xl(1, "Open", ""); self.assertEqual(self.one(), (0, ""))
        self.assertNotIn("XL mandate", run(["bash", "scripts/session-start.sh"], self.repo, dict(self.env, STEM_OFFLINE="1")).stdout)
        self.xl(1, "Closed", ""); self.refused("missing or not in git")

    def test_accepted_task_moved_back_from_completed_passes(self):
        self.counter("echo 0"); self.xl(1, "Done", self.OK)
        f = next((self.repo / "backlog/tasks").glob("task-1 - *.md")); d = self.repo / "backlog/completed"; d.mkdir()
        f.rename(d / f.name); self.commit("TASK-1: cleanup"); self.counter("echo 7"); (d / f.name).rename(f)
        self.assertEqual(self.one(), (0, ""))

    def test_subtask_id_crlf_and_indented_lines(self):
        self.counter("echo 0", n="12.3"); self.xl("12.3", "Done", self.OK.replace("user-accepted", "  user-accepted"))
        f = next((self.repo / "backlog/tasks").glob("task-12.3 - *.md")); self.assertEqual(self.one("12.3"), (0, ""))
        f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n")); self.assertEqual(self.one("12.3"), (0, ""))

    def test_commit_hook_refuses_and_accepts(self):
        self.counter("cat backlog/n"); run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.xl(1, "In Progress", ""); r = self.commit("TASK-1: start")
        self.assertNotEqual(r.returncode, 0); self.assertIn("Alignment", r.stderr)
        self.xl(1, "In Progress", self.OK.splitlines()[0]); self.assertEqual(self.commit("TASK-1: start").returncode, 0)
        self.xl(1, "Done", self.OK); (self.repo / "backlog/n").write_text("2\n"); r = self.commit("TASK-1: done")
        self.assertNotEqual(r.returncode, 0); self.assertIn("reports 2 open item(s)", r.stderr)
        (self.repo / "backlog/n").write_text("0\n"); r = self.commit("TASK-1: done"); self.assertEqual(r.returncode, 0, r.stderr)

    def test_session_start_shows_the_last_remainder_of_active_mandates(self):
        self.xl(1, "In Progress", "Remaining: 90 (was 100); next: a\nx\nRemaining: 80 (was 90); next: block c", plan="Remaining: <n>")
        self.xl(2, "In Progress", ""); self.xl(3, "Done", "Remaining: 0"); self.xl(4, "In Progress", "Remaining: 5", labels="labels:\n  - size-L")
        out = run(["bash", "scripts/session-start.sh"], self.repo, dict(self.env, STEM_OFFLINE="1")).stdout
        self.assertIn("XL mandate TASK-1: Remaining: 80 (was 90); next: block c (read docs/agent/XL.md before continuing, `R-XL`)", out)
        self.assertIn("XL mandate TASK-2: Remaining: not noted yet", out)
        self.assertEqual(out.count("XL mandate TASK-"), 2)


class TaskDerived(SandboxRepo):
    """TASK-538: done_time() finds the task's own Done commit without `git log --follow` (which jumped to look-alike task files)."""
    def commit_at(self, msg, day):
        ts = f"2026-10-{day:02d}T12:00:00+0000"
        run(["git", "add", "-A"], self.repo); r = run(["git", "commit", "-qm", msg], self.repo, {**self.env, "GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts})
        self.assertEqual(r.returncode, 0, r.stderr)
        return int(run(["git", "log", "-1", "--format=%ct"], self.repo).stdout)

    def done_times(self, paths):
        code = "import sys, json; sys.path.insert(0, 'scripts'); import task_derived as d; print(json.dumps([d.done_time(p) for p in sys.argv[1:]] + [d.done_time.cache_info().hits]))"
        r = run([sys.executable, "-c", code, *paths, paths[0]], self.repo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_own_done_commit_after_move_rename_and_look_alike(self):
        body = "\n## Description\n" + "Same long text for every task. " * 40 + "\n"
        t = self.repo / "backlog/tasks"
        for n in (1, 2, 3): self.task(n, status="In Progress", extra=body)
        self.commit_at("TASK-1, TASK-2, TASK-3: created", 1)
        self.task(3, extra=body); done3 = self.commit_at("TASK-3: done", 2)  # the look-alike, Done earlier
        self.task(1, extra=body); done1 = self.commit_at("TASK-1: done", 3)
        (self.repo / "backlog/completed").mkdir()
        run(["git", "mv", str(t / "task-1 - T1.md"), str(self.repo / "backlog/completed/task-1 - T1.md")], self.repo)
        self.commit_at("TASK-1: moved", 4)  # pure move after Done
        self.task(2, extra=body); done2 = self.commit_at("TASK-2: done", 5)
        run(["git", "mv", str(t / "task-2 - T2.md"), str(t / "task-2 - New title.md")], self.repo)
        self.commit_at("TASK-2: renamed", 6)  # title change after Done
        (self.repo / "backlog/archive/tasks").mkdir(parents=True)
        run(["git", "mv", str(t / "task-3 - T3.md"), str(self.repo / "backlog/archive/tasks/task-3 - T3.md")], self.repo)
        self.task(4, extra=body); done4 = self.commit_at("TASK-4: created and done; TASK-3 archived", 7)  # --follow paired task-4 with the look-alike
        (self.repo / "backlog/archive/tasks/task-3 - T3.md").unlink(); self.task(5, extra=body)
        done5 = self.commit_at("TASK-5: created and done; TASK-3 removed", 8)
        got = self.done_times(["backlog/completed/task-1 - T1.md", "backlog/tasks/task-2 - New title.md", "backlog/tasks/task-4 - T4.md", "backlog/tasks/task-5 - T5.md"])
        self.assertNotIn(done3, got[:4])
        self.assertEqual(got[:4], [done1, done2, done4, done5])
        self.assertGreaterEqual(got[4], 1, "done_time() is cached per path")

    def test_unreadable_transcript_is_skipped_and_counted(self):
        d = self.tmp / "tr"; d.mkdir(); (d / "broken.jsonl").mkdir()
        write_jsonl(d / "ok.jsonl", [{"type": "user", "timestamp": "2026-10-20T10:00:00Z", "message": {"content": "hi"}}])
        code = "import sys; sys.path.insert(0, 'scripts'); import task_derived as d; print(len(d.scan_dirs([sys.argv[1]])))"
        r = run([sys.executable, "-c", code, str(d)], self.repo, self.env)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "1"), r.stderr)
        self.assertIn("1 unreadable transcript file(s) skipped", r.stderr)


class SandboxScript(SandboxRepo):
    """sandbox.sh with a stub docker on PATH (no Docker needed)."""
    def stub(self):
        b = self.tmp / "bin"; b.mkdir(exist_ok=True); (b / "docker").write_text("#!/bin/sh\nexit 0\n"); (b / "docker").chmod(0o755)
        return {**self.env, "PATH": f"{b}:{self.env.get('PATH', os.environ['PATH'])}", "HOME": str(self.tmp / "home")}

    def test_export_default_folder_is_not_the_current_directory(self):
        env = self.stub(); (self.tmp / "home").mkdir()
        r = run(["bash", "scripts/sandbox.sh", "export", "x"], self.repo, env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "home/stem-sandbox-exports").is_dir())
        self.assertIn("stem-sandbox-exports/x.tar.gz", r.stdout)
        self.assertEqual(sorted(p.name for p in self.repo.iterdir() if p.name.startswith("x.")), [])

    def test_export_folder_can_be_set_or_given(self):
        env = {**self.stub(), "STEM_SANDBOX_EXPORT_DIR": str(self.tmp / "out1")}; (self.tmp / "home").mkdir()
        self.assertIn("out1/x.tar.gz", run(["bash", "scripts/sandbox.sh", "export", "x"], self.repo, env).stdout)
        self.assertIn("out2/x.tar.gz", run(["bash", "scripts/sandbox.sh", "export", "x", str(self.tmp / "out2")], self.repo, env).stdout)

    def test_keep_awake_wraps_the_session_on_macos_only(self):  # TASK-388
        env = self.stub(); (self.tmp / "home").mkdir(); b = self.tmp / "bin"
        (b / "caffeinate").write_text(f"#!/bin/sh\necho \"$@\" > {self.tmp}/caf.log\n"); (b / "caffeinate").chmod(0o755)
        for osname in ("Darwin", "Linux"):
            (b / "uname").write_text(f"#!/bin/sh\necho {osname}\n"); (b / "uname").chmod(0o755)
            r = run(["bash", "scripts/sandbox.sh", "start", "x", "--keep-awake"], self.repo, env)
            self.assertEqual(r.returncode, 0, r.stderr)
            if osname == "Darwin":
                self.assertIn("keep-awake: caffeinate", r.stderr)
                for _ in range(50):
                    if (self.tmp / "caf.log").exists():
                        break
                    time.sleep(0.1)
                self.assertRegex((self.tmp / "caf.log").read_text(), r"^-i -w \d+$")
            else:
                self.assertIn("keep-awake: no-op on Linux", r.stderr)
        r = run(["bash", "scripts/sandbox.sh", "start", "x"], self.repo, env)
        self.assertNotIn("keep-awake", r.stderr)

    def test_dockerfile_installs_gh_and_image_tag_has_revision(self):
        self.assertRegex((ROOT / "docker/Dockerfile").read_text(), r"git gh ")
        self.assertRegex((ROOT / "scripts/sandbox.sh").read_text(), r'img="stem-sandbox:\$ver-\$IMG_REV"')


class CheckSelect(unittest.TestCase):
    """.github/check_select.py: changed files -> fixture test files stem-check runs (TASK-374)."""
    def sel(self, *files):
        sys.path.insert(0, str(ROOT / ".github"))
        import check_select
        return check_select.select(list(files))

    def test_text_only_selects_no_test(self):
        self.assertEqual(self.sel("README.md", "docs/agent/OPERATING_MODEL.md", "CHANGELOG.md"), set())

    def test_files_map_to_their_tests(self):
        self.assertEqual(self.sel("scripts/tron.py"), {"test_tron.py", "test_scripts.py"})
        self.assertEqual(self.sel("scripts/retro-run.py"), {"test_retro_run.py", "test_scripts.py"})
        self.assertEqual(self.sel("docs/agent/TRON.md"), {"test_tron.py"})
        self.assertEqual(self.sel("scripts/xl-watch.py"), {"test_xl_chain.py", "test_scripts.py"})

    def test_shared_inputs_select_all_consumer_suites(self):
        for path in ("scripts/session-start.sh", "scripts/githooks/pre-commit", "scripts/githooks/commit-msg"):
            with self.subTest(path=path):
                self.assertEqual(self.sel(path), {"test_scripts.py", "test_tron.py"})
        for path in ("docs/agent/retro-steps.json", ".claude/skills/retro/full-stage.md"):
            with self.subTest(path=path):
                self.assertEqual(self.sel(path), {"test_retro_run.py"})
        for path in (".claude/skills/retro/SKILL.md", ".claude/skills/stem-update/SKILL.md"):
            with self.subTest(path=path):
                self.assertEqual(self.sel(path), {"test_scripts.py", "test_retro_run.py"})

    def test_shared_checker_inputs_select_every_suite(self):
        all_suites = {"test_scripts.py", "test_retro_run.py", "test_tron.py", "test_xl_chain.py"}
        self.assertEqual(self.sel(".github/stem-check.py"), all_suites)
        self.assertEqual(self.sel("README.md", ".github/workflows/stem-check.yml"), all_suites)

    def cls(self, *files, root=ROOT, fname="test_scripts.py", base="HEAD"):
        sys.path.insert(0, str(ROOT / ".github"))
        import check_select
        return check_select.classes(root, fname, list(files), base)

    def test_one_script_selects_only_its_classes_and_the_scanning_ones(self):  # TASK-643
        picked = self.cls("scripts/retro-topics.py")
        self.assertIn("RetroTopics", picked)
        self.assertIn("StatusConfig", picked)  # reads every script
        self.assertNotIn("SessionStart", picked)
        self.assertNotIn("PreCommit", picked)
        self.assertLess(len(picked), 10)

    def test_central_unmatched_and_non_script_inputs_keep_the_whole_file(self):  # TASK-643
        for path in ("scripts/hooklib.py", "scripts/lib/status.sh", "scripts/no-test-" + "names-this.py",
                     "docs/agent/stem-config.json", ".github/stem-check.py"):
            with self.subTest(path=path):
                self.assertIsNone(self.cls(path))
                self.assertIsNone(self.cls("scripts/retro-topics.py", path))

    def test_changed_test_lines_select_their_classes(self):  # TASK-643
        tmp = pathlib.Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        f = tmp / ".github/tests/test_scripts.py"; f.parent.mkdir(parents=True)
        text = ('import unittest\n\ndef helper():\n    return 1\n\n'
                'class Base(unittest.TestCase):\n    pass\n\n'
                'class One(Base):\n    def test_a(self):\n        helper()\n\n'
                'class Two(Base):\n    def test_b(self):\n        pass\n')
        f.write_text(text)
        run(["git", "init", "-q"], tmp); run(["git", "add", "-A"], tmp); run(["git", "commit", "-qm", "i"], tmp)
        own = ".github/tests/test_scripts.py"
        for old, new, want in (("        pass\n", "        assert True\n", {"Two"}),
                               ("class Two(Base):\n", "class Two(Base):\n    def test_new(self):\n        pass\n", {"Two"}),
                               ("    return 1\n", "    return 2\n", {"One"}),
                               ("class Base(unittest.TestCase):\n    pass\n", "class Base(unittest.TestCase):\n    x = 1\n", {"One", "Two"}),
                               ("import unittest\n", "import unittest, os\n", None)):
            with self.subTest(new=new):
                f.write_text(text.replace(old, new, 1))
                self.assertEqual(self.cls(own, root=tmp), want)


class ScopedDispatch(Sandbox):
    """Run the checker against a changed Git checkout with fixture launch markers."""

    def git(self, *args):
        r = run(["git", *args], self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)

    def checker(self, **env):
        for marker in self.dispatch.iterdir():
            marker.unlink()
        checker_env = dict(os.environ, **GIT_ENV, CI="", STEM_CHECK_ALL="", STEM_DISPATCH_LOG=str(self.dispatch))
        checker_env.pop("STEM_CHECK_BASE", None)
        checker_env.update(env)
        return subprocess.run([sys.executable, ".github/stem-check.py"], cwd=self.repo,
                              env=checker_env, capture_output=True, text=True)

    def assert_dispatch(self, expected, mode="scoped", **env):
        r = self.checker(**env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"stem-check: {mode} run, fixture tests:", r.stdout)
        self.assertEqual({p.read_text() for p in self.dispatch.iterdir()}, expected, r.stdout)
        stats = re.findall(r"^Tests: (\d+) in \d+\.\d+s \((test_[a-z_]+\.py)\)$", r.stdout, re.M)
        self.assertCountEqual(stats, [("1", suite) for suite in expected], r.stdout)

    def fixture_commit(self):
        self.git("add", "-A")
        self.git("-c", f"core.hooksPath={self.tmp / 'hooks'}", "-c", "commit.gpgSign=false",
                 "commit", "-qm", "fixture state")

    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "product"
        self.dispatch = self.tmp / "dispatch"
        self.dispatch.mkdir()
        cloned = run(["git", "clone", "-q", "--no-local", "--depth=1", "--no-tags", str(ROOT), str(self.repo)], self.tmp)
        self.assertEqual(cloned.returncode, 0, cloned.stderr)
        for path in (".github/stem-check.py", ".github/check_select.py", ".github/tests/shard.py", ".github/module-pointers.py", ".github/task-ids.py", "scripts/module.py"):
            shutil.copy2(ROOT / path, self.repo / path)
        for fixture in (self.repo / ".github/tests").glob("test_*.py"):
            fixture.write_text(
                'import os, pathlib, unittest\n'
                'fixture = pathlib.Path(__file__).name\n'
                'shard = os.environ["STEM_TEST_SHARD"].replace("/", "-")\n'
                '(pathlib.Path(os.environ["STEM_DISPATCH_LOG"]) / (fixture + "-" + shard)).write_text(fixture)\n'
                'class Fixture(unittest.TestCase):\n'
                '    def test_selected(self):\n'
                '        pass\n'
                'import shard as runner\n'
                'runner.main()\n'
            )
        self.git("config", "diff.renames", "true")
        self.fixture_commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def test_checker_dispatches_shared_edits_renames_deletions_and_unrelated_docs(self):
        hook = self.repo / "scripts/githooks/commit-msg"
        original = hook.read_bytes()
        hook.write_bytes(original + b"\n# fixture edit\n")
        with self.subTest(operation="hook edit"):
            self.assert_dispatch({"test_scripts.py", "test_tron.py"})
        hook.write_bytes(original)

        stage = ".claude/skills/retro/full-stage.md"
        renamed = "docs/fixture-archive.md"
        self.git("mv", stage, renamed)
        with self.subTest(operation="stage rename"):
            self.assert_dispatch({"test_retro_run.py"})
        self.git("mv", renamed, stage)

        stage_path = self.repo / stage
        original = stage_path.read_bytes()
        stage_path.unlink()
        with self.subTest(operation="stage deletion"):
            self.assert_dispatch({"test_retro_run.py"})
        stage_path.write_bytes(original)

        untracked = self.repo / ".claude/skills/retro/fixture-ä.md"
        untracked.write_text("Untracked retro documentation.\n")
        with self.subTest(operation="untracked path"):
            self.assert_dispatch({"test_retro_run.py"})
        untracked.unlink()

        (self.repo / "docs/fixture-note.md").write_text("Unrelated documentation.\n")
        with self.subTest(operation="unrelated docs"):
            self.assert_dispatch(set())

    def test_ci_compares_the_explicit_base_and_ignores_non_enabling_full_flags(self):
        self.git("tag", "fixture-base")
        step = self.repo / "docs/agent/retro-steps.json"
        step.write_bytes(step.read_bytes() + b"\n")
        self.fixture_commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

        self.assert_dispatch(set(), CI="true", STEM_CHECK_ALL="0")
        self.assert_dispatch({"test_retro_run.py"}, CI="true", STEM_CHECK_BASE="fixture-base")

    def test_invalid_or_missing_comparison_base_fails_without_dispatch(self):
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        for base in ("origin/main", "missing", ""):
            with self.subTest(base=base):
                r = self.checker(CI="true", STEM_CHECK_BASE=base)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn("comparison base", r.stdout + r.stderr)
                self.assertIn("STEM_CHECK_BASE", r.stdout + r.stderr)
                self.assertEqual(list(self.dispatch.iterdir()), [], r.stdout)

    def test_explicit_full_mode_checks_all_enabled_suites_without_a_base(self):
        self.assert_dispatch({"test_scripts.py", "test_retro_run.py", "test_tron.py", "test_xl_chain.py"},
                             mode="full", STEM_CHECK_ALL="1", STEM_CHECK_BASE="missing")


class RuleReach(Sandbox):
    """.github/rule-reach.py: a rule named only in the rule files (index) is reported (TASK-210)."""
    def fixture(self, extra_ref=""):
        (self.tmp / "docs/agent").mkdir(parents=True)
        (self.tmp / "docs/agent/OPERATING_MODEL.md").write_text("<!-- RULE:R-INDEX:START -->\n| `R-A` | x |\n| `R-ORPHAN` | y |\n<!-- RULE:R-INDEX:END -->\n<!-- RULE:R-A:START -->\na\n<!-- RULE:R-A:END -->\n<!-- RULE:R-ORPHAN:START -->\nb\n<!-- RULE:R-ORPHAN:END -->\n")
        (self.tmp / "docs/agent/ADVANCED.md").write_text("")
        (self.tmp / "AGENTS.md").write_text("Rule `R-A` applies. " + extra_ref)
        return run([sys.executable, str(ROOT / ".github/rule-reach.py"), str(self.tmp)], self.tmp)

    def test_rule_named_only_in_rule_files_is_reported(self):
        r = self.fixture()
        self.assertEqual(r.returncode, 1)
        self.assertIn("rule R-ORPHAN is not named outside the rule files", r.stdout)
        self.assertNotIn("rule R-A ", r.stdout)

    def test_rule_named_in_agents_md_is_reachable(self):
        r = self.fixture("See `R-ORPHAN` too.")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("all rules reachable", r.stdout)


class SessionStart(SandboxRepo):
    def start(self, extra_env=None):
        return run(["bash", "scripts/session-start.sh"], self.repo, {"STEM_DUE_FULL": "1", **self.env, **(extra_env or {})}).stdout

    def test_offer_notices_full_once_per_day_then_one_due_line(self):  # TASK-309
        for n in (1, 2, 3): self.task(n)
        env = {"STEM_DUE_FULL": "", "RETRO_DUE_AFTER": "3"}
        first = self.start(env)
        self.assertIn("RETRO DUE: 3 tasks done", first); self.assertNotIn("due (offered earlier today", first)
        second = self.start(env)
        self.assertNotIn("RETRO DUE: 3 tasks done", second)
        self.assertIn("due (offered earlier today, do not start unasked): RETRO DUE (3 tasks)", second)
        self.assertLess(len(second), len(first))
        self.assertEqual(sum("due (offered earlier today" in l for l in second.splitlines()), 1)

    def test_skill_and_agent_triggers_only_outside_claude_code(self):  # TASK-666
        for p, text in ((".claude/skills/demo/SKILL.md", "Demo things. Use when the user says demo. More text."),
                        (".claude/agents/helper.md", "Helps with v1.2 files - quickly. Before delegating, read X."),
                        (".claude/agents/judge.md", "Judges. Started by a script; not for interactive use.")):
            f = self.repo / p; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(f"---\nname: x\ndescription: {text}\n---\n")
        out = self.start({"STEM_PORT_AGENT": "codex"})
        self.assertIn("- demo: Use when the user says demo\n", out)
        self.assertIn("- agent helper: Helps with v1.2 files - quickly\n", out)
        self.assertNotIn("judge", out)
        silent = {"STEM_PORT_AGENT": "claude-code", "CODEX_THREAD_ID": ""}
        self.assertNotIn("when to use", self.start(silent))
        self.assertIn("- demo:", self.start({**silent, "CODEX_THREAD_ID": "t1"}))
        self.assertNotIn("when to use", self.start({"STEM_PORT_AGENT": "codex", "STEM_TRON": "1"}))

    def notice(self, name, text):
        d = self.repo / ".agent-notices"; d.mkdir(exist_ok=True)
        (d / name).write_text(text); return d / name

    def test_agent_notices_printed_and_left_for_the_agent(self):
        a = self.notice("tool run.md", "# Nightly run\n- 2 commits\n")
        b = self.notice("b.md", "".join(f"line {i}\n" for i in range(1, 62)))
        self.notice("data.json", "not a notice")
        out = self.start()
        self.assertIn("## agent notices", out); self.assertIn("delete a file after telling once all its entries", out); self.assertIn("read each in full, even unchanged", out)
        self.assertIn("--- .agent-notices/tool run.md\n# Nightly run\n- 2 commits", out)
        self.assertIn("line 60\n(cut after 60 lines", out); self.assertNotIn("line 61", out)
        self.assertNotIn("not a notice", out)
        self.assertTrue(a.exists() and b.exists())

    def test_agent_notice_state_file_full_when_new_or_changed_else_one_line(self):  # TASK-592 AC#2
        f = self.notice("shodan.md", "# SHODAN\n## batch-skipped: Batch übersprungen\nSeit: 2026-12-16, 4 Läufe\n")
        quiet = {"STEM_DUE_FULL": ""}
        first = self.start(quiet)
        self.assertIn("--- .agent-notices/shodan.md\n# SHODAN\n## batch-skipped", first)
        second = self.start(quiet)
        self.assertNotIn("Seit: 2026-12-16", second)
        self.assertIn("--- .agent-notices/shodan.md: unchanged since shown earlier (1 entr(y/ies)); read it in full", second)
        f.write_text(f.read_text().replace("4 Läufe", "5 Läufe"))
        self.assertIn("Seit: 2026-12-16, 5 Läufe", self.start(quiet))
        self.assertIn("unchanged since shown earlier", self.start(quiet))
        f.unlink(); self.assertNotIn("agent notices", self.start(quiet))
        f.write_text("# SHODAN\n## batch-skipped: Batch übersprungen\nSeit: 2026-12-16, 5 Läufe\n")  # back after removal: shown again
        self.assertIn("Seit: 2026-12-16, 5 Läufe", self.start(quiet))
        self.assertTrue(f.exists())

    def test_agent_notice_legacy_timestamp_files_still_shown(self):  # TASK-592 AC#3
        old = self.notice("shodan-2026-12-16T06-36-19.md", "# SHODAN-Hinweis\n- Batch übersprungen\n")
        quiet = {"STEM_DUE_FULL": ""}
        for _ in range(2):  # shown in full every time until the agent deletes it
            out = self.start(quiet)
            self.assertIn("--- .agent-notices/shodan-2026-12-16T06-36-19.md\n# SHODAN-Hinweis", out)
        self.assertIn("and timestamped", out); self.assertTrue(old.exists())

    def test_agent_notices_skip_symlinks(self):
        (self.repo / "outside.txt").write_text("private file content\n")
        d = self.repo / ".agent-notices"; d.mkdir(exist_ok=True)
        (d / "link.md").symlink_to(self.repo / "outside.txt")
        out = self.start()
        self.assertNotIn("private file content", out); self.assertNotIn("agent notices", out)

    def test_agent_notices_absent_or_empty_folder_prints_nothing(self):
        self.assertNotIn("agent notices", self.start())
        (self.repo / ".agent-notices").mkdir()
        self.assertNotIn("agent notices", self.start())

    def test_agent_notices_stay_for_the_user_in_tron(self):
        f = self.notice("a.md", "secret-free note\n")
        for env in ({"STEM_TRON": "1"}, {"STEM_TRON": "1", "STEM_TRON_ROLE": "evaluator"}):
            out = self.start(env)
            self.assertNotIn("agent notices", out); self.assertNotIn("secret-free note", out)
        self.assertTrue(f.exists())

    def lag_start(self, local, remote):
        (self.repo / "STEM_VERSION").write_text(f"version: {local}\nrepo: https://github.com/example/stem\n"); self.commit("init")
        pwd = run(["bash", "-c", 'printf %s "$PWD" | cksum | cut -d" " -f1'], self.repo).stdout.strip()
        cache = self.tmp / "agent-logs" / f"stem-check-{pwd}"; cache.parent.mkdir(exist_ok=True); cache.write_text(remote + "\n")
        return self.start({"STEM_OFFLINE": "1"})

    def tag_remote(self, tags):
        bare = self.tmp / "remote.git"; run(["git", "init", "--bare", "-q", str(bare)], self.tmp)
        (self.repo / "STEM_VERSION").write_text("version: 1.0.0\nrepo: " + str(bare) + "\n"); self.commit("init")
        for t in tags:
            run(["git", "tag", t], self.repo)
        run(["git", "push", "-q", str(bare), "HEAD:refs/heads/main", "--tags"], self.repo)
        return self.start({})

    def test_update_check_uses_newest_release_tag_not_main(self):
        # main says 1.0.0 (STEM_VERSION on the remote), the newest tag is v1.10.0 (sort -V, not string order)
        out = self.tag_remote(["v1.2.0", "v1.10.0", "v1.9.0", "nightly"])
        self.assertIn("STEM UPDATE AVAILABLE: 1.0.0 -> 1.10.0", out)

    def test_update_check_equal_or_no_tags_stays_quiet(self):
        self.assertNotIn("STEM UPDATE AVAILABLE", self.tag_remote(["v1.0.0"]))

    def test_far_behind_stem_version_warns(self):
        out = self.lag_start("1.3.0", "1.16.0")
        self.assertIn("STEM UPDATE AVAILABLE: 1.3.0 -> 1.16.0", out)
        self.assertIn("WARNING: this project is far behind STEM (1.3.0 vs 1.16.0, 13 minor versions)", out)
        self.assertIn("another major version", self.lag_start("1.3.0", "2.0.0"))

    def test_close_stem_version_gets_no_lag_warning(self):
        for remote in ("1.5.0", "1.4.9"):
            out = self.lag_start("1.3.0", remote)
            self.assertIn("STEM UPDATE AVAILABLE", out); self.assertNotIn("far behind STEM", out)

    def test_summary_sections_without_backlog_cli_state(self):
        (self.repo / "STEM_VERSION").write_text("version: 1.0.0\n"); self.commit("init")
        out = self.start()
        for s in ("## git", "branch: main", "stem version: 1.0.0", "WARNING: pre-commit guard inactive", "## handoff: none"):
            self.assertIn(s, out)

    def stub_ready(self):  # backlog stub with one ready task, so the ready list has something to show
        pin = (self.nogh / "backlog").read_text().split("echo ")[1].split()[0]
        (self.nogh / "backlog").write_text(f'#!/bin/sh\n[ "$1" = --version ] && echo {pin}\ncase "$*" in *--ready*) echo "  TASK-9 - Ready one";; esac\nexit 0\n')

    def draft(self, n, desc="Some idea"):
        (self.repo / "backlog/drafts").mkdir(exist_ok=True)
        (self.repo / f"backlog/drafts/draft-{n} - D{n}.md").write_text(f"---\nid: DRAFT-{n}\ntitle: D{n}\n---\n\n<!-- SECTION:DESCRIPTION:BEGIN -->\n{desc}\n<!-- SECTION:DESCRIPTION:END -->\n")

    def test_ready_list_shrinks_to_its_count_during_an_active_handoff(self):  # TASK-468
        self.stub_ready(); self.commit("init")
        out = self.start()
        self.assertIn("top 3", out); self.assertIn("TASK-9 - Ready one", out); self.assertIn("## handoff: none", out)
        (self.repo / "docs/agent").mkdir(parents=True, exist_ok=True); (self.repo / "docs/agent/HANDOFF.md").write_text("next: TASK-9\n"); self.commit("Handoff")
        out = self.start()
        self.assertIn("ready (unblocked, to do): 1 total (list:", out); self.assertNotIn("TASK-9 - Ready one", out)
        (self.repo / "x").write_text("x"); self.commit("later")  # consumed: the top 3 return
        out = self.start()
        self.assertIn("HANDOFF.md is consumed (1 commits", out); self.assertIn("TASK-9 - Ready one", out)

    def test_other_drafts_once_a_day_question_drafts_always(self):  # TASK-468
        self.draft(1, "Question to the user: a or b?"); self.draft(2)
        env = {"STEM_DUE_FULL": ""}
        first = self.start(env)
        self.assertIn("DRAFT-1: D1", first); self.assertIn("DRAFT-2: D2", first)
        self.assertIn("name every draft listed above by its ID", first); self.assertNotIn("clickable", first)
        second = self.start(env)
        self.assertIn("DRAFT-1: D1", second); self.assertNotIn("DRAFT-2: D2", second)
        self.assertIn("1 open draft(s) in backlog/drafts", second)
        self.draft(3)  # a changed list is shown in full again
        self.assertIn("DRAFT-3: D3", self.start(env))

    def test_repeated_warnings_join_the_due_line_but_a_fired_probe_stays(self):  # TASK-468
        for fired, repeats_in_full in (("0 fired (docs)", False), ("1 fired (P1): close the AC", True)):
            (self.repo / "scripts/probe.py").write_text(f'import sys\nif sys.argv[1:] == ["report"]: print("probes: 1 open, {fired}")\n')  # TASK-616: session start also calls "stray"
            env = {"STEM_DUE_FULL": ""}
            self.start(env); second = self.start(env)
            self.assertEqual(f"\nprobes: 1 open, {fired}" in second, repeats_in_full, second)

    def test_backlog_check_is_silent_when_clean(self):  # TASK-468
        self.assertNotIn("## backlog check", self.start())
        (self.repo / "scripts/check-backlog.sh").write_text("#!/bin/sh\necho 'duplicate task id: TASK-1'\nexit 1\n")
        self.assertIn("## backlog check\nduplicate task id: TASK-1", self.start())

    def test_tron_session_gets_only_what_it_needs(self):  # TASK-468
        self.stub_ready(); self.draft(1, "Question to the user: a or b?"); self.draft(2)
        for n in (1, 2, 3): self.task(n)
        env = {"STEM_DUE_FULL": "", "RETRO_DUE_AFTER": "3", "STEM_TRON": "1"}
        out = self.start(env)
        for s in ("DRAFT-", "RETRO DUE", "due (offered", "ready (unblocked", "TASK-9"): self.assertNotIn(s, out)
        for s in ("## git", "in progress:", "WARNING: pre-commit guard inactive", "## handoff", "TRON MODE"): self.assertIn(s, out)
        self.assertIn("RETRO DUE: 3 tasks done", self.start({**env, "STEM_TRON": ""}))  # the user's daily full text was not used up

    def test_port_check_offer(self):
        ref = "version: 1.0.0\nreference-os: Darwin\nreference-agent: claude-code\nreference-model: M\n"
        (self.repo / "STEM_VERSION").write_text(ref); (self.repo / "docs/agent").mkdir(parents=True)
        env = {"STEM_OFFLINE": "1", "STEM_PORT_OS": "Linux", "STEM_PORT_AGENT": "claude-code"}
        (self.repo / "AGENTS.md").write_text("**Setup status:** TODO\n")
        self.assertNotIn("PORT CHECK AVAILABLE", self.start(env))            # setup not done: silent
        (self.repo / "AGENTS.md").write_text("**Setup status:** DONE\n")
        self.assertIn("PORT CHECK AVAILABLE", self.start(env))               # other OS
        self.assertIn("PORT CHECK AVAILABLE", self.start({**env, "STEM_PORT_OS": "Darwin", "STEM_PORT_AGENT": "codex"}))  # other agent

    def test_port_check_reference_silent_and_declined(self):
        ref = "version: 1.0.0\nreference-os: Darwin\nreference-agent: claude-code\nreference-model: M\n"
        (self.repo / "STEM_VERSION").write_text(ref); (self.repo / "docs/agent").mkdir(parents=True)
        env = {"STEM_OFFLINE": "1", "STEM_PORT_OS": "Linux", "STEM_PORT_AGENT": "claude-code"}
        (self.repo / "AGENTS.md").write_text("**Setup status:** DONE\n")
        self.assertNotIn("PORT CHECK AVAILABLE", self.start({**env, "STEM_PORT_OS": "Darwin"}))  # reference: silent
        (self.repo / "docs/agent/PORT.md").write_text("status: declined\n")
        out = self.start(env)
        self.assertNotIn("PORT CHECK AVAILABLE", out); self.assertIn("port overlay: read docs/agent/PORT.md", out)

    def test_oversized_handoff_warns(self):
        (self.repo / "docs/agent").mkdir(parents=True); (self.repo / "docs/agent/HANDOFF.md").write_text("x" * 3000)
        self.assertIn("HANDOFF.md is over 2 KB", self.start())

    def handoff_version_cases(self, cases):  # split in several tests: one session start costs ~1 s (TASK-308)
        (self.repo / "STEM_VERSION").write_text("version: 1.2.1\n"); (self.repo / "docs/agent").mkdir(parents=True)
        for text, warns in cases.items():
            (self.repo / "docs/agent/HANDOFF.md").write_text(text + "\n")
            out = self.start({"STEM_OFFLINE": "1"})
            self.assertEqual("WARNING: HANDOFF.md names stem" in out, warns, text)

    def test_handoff_version_mismatch_warns(self):
        self.handoff_version_cases({"State: stem 1.2.0, main @ abc": True, "State: STEM version: 1.2.1": False})
        (self.repo / "docs/agent/HANDOFF.md").write_text("stem 1.2.0\n")
        self.assertIn("names stem 1.2.0 but STEM_VERSION is 1.2.1", self.start({"STEM_OFFLINE": "1"}))

    def test_handoff_version_mismatch_ignores_unrelated_text(self):
        self.handoff_version_cases({"State: main @ abc, no version": False, "system 1.2.0 is not stem": False})

    def test_handoff_is_consumed_by_any_later_commit_and_missing_file_is_clean(self):
        env = {"STEM_OFFLINE": "1"}
        self.assertIn("## handoff: none", self.start(env))
        (self.repo / "docs/agent").mkdir(parents=True); (self.repo / "docs/agent/HANDOFF.md").write_text("State: main\nRetro DUE\n"); self.commit("handoff")
        out = self.start(env)
        self.assertIn("Retro DUE", out); self.assertNotIn("consumed", out)  # fresh: shown in full
        (self.repo / "c0").write_text("x"); self.commit("Handoff cleanup 2026-12-22: leftovers")
        self.assertNotIn("consumed", self.start(env))  # TASK-628: the old session's own cleanup does not consume it
        (self.repo / "f0").write_text("x"); self.commit("work 0")
        out = self.start(env)
        self.assertIn("HANDOFF.md is consumed (1 commits since", out); self.assertNotIn("Retro DUE", out)  # consumed: text hidden
        self.assertNotIn("consumed", self.start({**env, "HANDOFF_STALE_COMMITS": "2"}))  # threshold override

    def test_handoff_rewrite_is_fresh_again(self):
        env = {"STEM_OFFLINE": "1"}
        (self.repo / "docs/agent").mkdir(parents=True); (self.repo / "docs/agent/HANDOFF.md").write_text("State: main\nOld\n"); self.commit("handoff")
        (self.repo / "f0").write_text("x"); self.commit("work 0")
        self.assertIn("consumed", self.start(env))
        (self.repo / "docs/agent/HANDOFF.md").write_text("State: main\nNew\n"); self.commit("handoff again")
        out = self.start(env)
        self.assertIn("New", out); self.assertNotIn("consumed", out)  # a rewrite is fresh again

    def test_open_question_drafts_are_listed_until_resolved(self):
        env = {"STEM_OFFLINE": "1"}
        d = self.repo / "backlog/drafts"; d.mkdir(parents=True)
        self.assertNotIn("open questions", self.start(env))
        q = d / "draft-1 - q.md"
        q.write_text("---\nid: DRAFT-1\ntitle: 'Decide: X'\n---\n\n## Description\n\n<!-- SECTION:DESCRIPTION:BEGIN -->\nQuestion to the user (today): a) b)\n<!-- SECTION:DESCRIPTION:END -->\n")
        (d / "draft-2 - idea.md").write_text("---\nid: DRAFT-2\ntitle: Idea\n---\n\n<!-- SECTION:DESCRIPTION:BEGIN -->\nJust an idea\n<!-- SECTION:DESCRIPTION:END -->\n")
        out = self.start(env)
        self.assertIn("## open questions", out); self.assertIn("DRAFT-1: Decide: X -> backlog/drafts/draft-1 - q.md", out)
        oq, od = out.split("## open questions")[1].split("## open drafts")
        self.assertNotIn("DRAFT-2", oq); self.assertIn("DRAFT-2: Idea -> backlog/drafts/draft-2 - idea.md", od)
        self.assertIn("name every draft listed above by its ID", out)
        q.unlink()
        out = self.start(env)
        self.assertNotIn("open questions", out); self.assertIn("## open drafts", out)
        (d / "draft-2 - idea.md").unlink()
        self.assertNotIn("open drafts", self.start(env)); self.assertNotIn("name every draft", self.start(env))

    def test_handoff_brief_has_no_detach_sentence(self):
        text = (ROOT / "docs/agent/OPERATING_MODEL.md").read_text(encoding="utf-8")
        brief = text[text.index("Brief: \""):]
        self.assertLess(brief.index("do not report back"), brief.index("continue the approved batch"))
        self.assertNotIn("detach_session` with session_id `self`", brief[:brief.index("End the old session")])

    def test_handoff_separates_provider_routes_and_uncertain_launch(self):
        skill = (ROOT / ".claude/skills/handoff/SKILL.md").read_text()
        routes = skill.split("## 5.", 1)[1].split("## 6.", 1)[0]
        codex = routes.split("### Codex Desktop", 1)[1].split("### Claude desktop", 1)[0]
        self.assertIn("explicit user request", codex)
        self.assertIn("`create_thread` once", codex)
        self.assertNotIn("detach_session", codex)
        self.assertIn("subtract this start", codex)
        self.assertIn("ready-to-paste prompt", routes)
        self.assertIn("without retrying", routes)
        claude = routes.split("### Claude desktop", 1)[1]
        self.assertIn("`detach_session`", claude)
        self.assertIn("switch due under a context notice", claude)
        larger = skill.split("## 6.", 1)[1]
        self.assertNotIn("fall back to (c)", larger)
        self.assertIn("stop without sending the mission or starting another session", larger)

    def test_retro_due_after_threshold_and_cleared_by_retro_notes(self):
        for n in (1, 2, 3): self.task(n)
        self.assertIn("RETRO DUE: 3 tasks done", self.start({"RETRO_DUE_AFTER": "3"}))
        self.assertNotIn("RETRO DUE", self.start({"RETRO_DUE_AFTER": "4"}))
        (self.repo / "docs/agent/retros").mkdir(parents=True); (self.repo / "docs/agent/retros/2026-10-25.md").write_text("retro\n")
        self.assertNotIn("RETRO DUE", self.start({"RETRO_DUE_AFTER": "3"}))  # all tasks older than the retro

    def test_retro_threshold_doubles_after_a_retro_without_changes_or_signals(self):
        for n in range(1, 10): self.task(n, updated="2026-10-26 10:00")
        (self.repo / "docs/agent/retros").mkdir(parents=True); (self.repo / "docs/agent/retros/2026-10-25.md").write_text("retro\n")
        runs = self.repo / "docs/agent/retro-runs"; runs.mkdir()
        self.assertIn("RETRO DUE: 9 tasks done since 2026-10-25 (threshold 8)", self.start())  # no recorded result
        for result, due in (({"adopted": 0, "open_signals": 0}, False), ({"adopted": 1, "open_signals": 0}, True)):
            (runs / "2026-10-25.json").write_text(json.dumps({"label": "2026-10-25", "result": result}))
            self.assertEqual("RETRO DUE" in self.start(), due, result)

    def test_retro_threshold_grows_by_one_per_50_done_tasks(self):
        for n in range(1, 101): self.task(n, updated="2026-10-26 10:00")
        (self.repo / "docs/agent/retros").mkdir(parents=True); (self.repo / "docs/agent/retros/2026-10-25.md").write_text("retro\n")
        self.assertIn("RETRO DUE: 100 tasks done since 2026-10-25 (threshold 10)", self.start())  # 8 + 100 // 50

    def test_retro_due_with_open_signals_or_no_result(self):
        for n in range(1, 10): self.task(n, updated="2026-10-26 10:00")
        (self.repo / "docs/agent/retros").mkdir(parents=True); (self.repo / "docs/agent/retros/2026-10-25.md").write_text("retro\n")
        runs = self.repo / "docs/agent/retro-runs"; runs.mkdir()
        for result, due in (({"adopted": 0, "open_signals": 2}, True), (None, True)):
            (runs / "2026-10-25.json").write_text(json.dumps({"label": "2026-10-25", "result": result}))
            self.assertEqual("RETRO DUE" in self.start(), due, result)

    def test_retro_threshold_doubles_and_override(self):
        for n in range(1, 10): self.task(n, updated="2026-10-26 10:00")
        (self.repo / "docs/agent/retros").mkdir(parents=True); (self.repo / "docs/agent/retros/2026-10-25.md").write_text("retro\n")
        runs = self.repo / "docs/agent/retro-runs"; runs.mkdir()
        (runs / "2026-10-25.json").write_text(json.dumps({"result": {"adopted": 0, "open_signals": 0}}))
        for n in range(10, 17): self.task(n, updated="2026-10-26 10:00")
        self.assertIn("(threshold 16)", self.start())
        self.assertIn("(threshold 3)", self.start({"RETRO_DUE_AFTER": "3"}))  # explicit override wins

    def test_first_retro_section_left_after_retro_warns(self):
        (self.repo / "docs/agent/retros").mkdir(parents=True); (self.repo / "docs/agent/NEXT_RETRO.md").write_text("# Next retro\n\n## First retro\n\n- item\n")
        self.assertNotIn("RETRO OPEN ITEMS", self.start())  # no retro notes yet: section is expected
        (self.repo / "docs/agent/retros/2026-10-25.md").write_text("retro\n")
        self.assertIn("RETRO OPEN ITEMS", self.start())
        (self.repo / "docs/agent/NEXT_RETRO.md").write_text("# Next retro\n\n## Due checks\n")
        self.assertNotIn("RETRO OPEN ITEMS", self.start())

    def test_check_backlog_problem_is_shown(self):
        self.task(1, extra="- [ ] #1 open box")
        out = self.start(); self.assertIn("TASK-1: Done with 1 unchecked box", out); self.assertIn("docs/agent/PROBES.md", out)

    def test_waiting_task_reboot_condition(self):
        self.task(1, status="In Progress", extra="Wait: reboot-since 2026-10-23T02:40Z file-exists logs/a.log -- check AC3")
        before, after = "1792627200", "1792800000"  # 2026-10-22 / 2026-10-24 UTC
        self.assertNotIn("TASK-1", self.start({"STEM_BOOT_TIME": before}))
        out = self.start({"STEM_BOOT_TIME": after})
        self.assertIn("READY: TASK-1 rebooted", out); self.assertIn("logs/a.log is MISSING -> check AC3", out)
        (self.repo / "logs").mkdir(); (self.repo / "logs/a.log").write_text("x")
        self.assertIn("logs/a.log exists", self.start({"STEM_BOOT_TIME": after}))

    def test_waiting_task_done_count_condition(self):
        (self.repo / "x").write_text("x"); self.commit("base")
        rev = run(["git", "rev-parse", "--short", "HEAD"], self.repo).stdout.strip()
        self.task(1, status="In Progress", extra=f"Wait: done-count-since {rev} 2 labels=size-M")
        self.task(2, updated="2099-01-01 10:00", extra="labels: x")
        (self.repo / "backlog/tasks/task-3 - T3.md").write_text("---\nid: TASK-3\nstatus: Done\nupdated_date: '2099-01-01 10:00'\nlabels:\n  - size-M\n---\n")
        self.assertNotIn("READY", self.start())  # only one task has the label
        (self.repo / "backlog/tasks/task-4 - T4.md").write_text("---\nid: TASK-4\nstatus: Done\nupdated_date: '2099-01-02 10:00'\nlabels: [size-M]\n---\n")
        self.task(5, updated="2000-01-01 10:00")  # before the commit: not counted
        self.assertIn(f"READY: TASK-1 2 of 2 Done tasks (labels=size-M) since {rev}", self.start())

    def test_waiting_task_retros_since_condition(self):
        (self.repo / "docs/agent/retros").mkdir(parents=True, exist_ok=True)
        self.task(1, status="In Progress", extra="Wait: retros-since 2026-11-20 2 -- check AC3")
        (self.repo / "docs/agent/retros/2026-11-20.md").write_text("r\n")  # on the date: not after
        (self.repo / "docs/agent/retros/2026-11-22.md").write_text("r\n")
        (self.repo / "docs/agent/retros/2026-11-22-audit.md").write_text("r\n")  # not a retro note name
        self.assertNotIn("READY", self.start())
        (self.repo / "docs/agent/retros/2026-11-22b.md").write_text("r\n")
        self.assertIn("READY: TASK-1 2 of 2 retros since 2026-11-20 -> check AC3", self.start())
        self.task(2, status="In Progress", extra="Wait: retros-since 20261120 2")
        self.assertIn("WAIT PROBLEM: TASK-2: expected 'retros-since", self.start())

    def test_waiting_task_manual_is_silent_at_start_and_listed_for_the_retro(self):
        self.task(1, status="To Do", extra="Wait: manual 2026-12-06 -- a test person is available")
        self.task(2, status="In Progress", extra="Wait: manual 2026-11-01 -- tool 3.0 is released; then rerun")
        self.task(3, extra="Wait: manual 2026-10-01 -- done tasks are ignored")
        out = self.start()
        self.assertNotIn("WAIT PROBLEM", out); self.assertNotIn("READY: TASK", out)
        lines = run([sys.executable, "scripts/wait-check.py", "--manual"], self.repo, self.env).stdout.splitlines()
        self.assertEqual(len(lines), 2)  # oldest first
        self.assertRegex(lines[0], r"^MANUAL: TASK-2 since 2026-11-01 \(-?\d+ days\): tool 3\.0 is released; then rerun$")
        self.assertRegex(lines[1], r"^MANUAL: TASK-1 since 2026-12-06 ")
        for n, bad in enumerate(("manual -- no date", "manual 2026-13-40 -- bad date", "manual 2026-12-06"), 4):
            self.task(n, status="To Do", extra=f"Wait: {bad}")
            self.assertIn(f"WAIT PROBLEM: TASK-{n}: expected 'manual <YYYY-MM-DD> -- <event>'", self.start())
        self.assertIn("scripts/wait-check.py --manual", (ROOT / ".claude/skills/retro/SKILL.md").read_text())

    def test_waiting_task_unknown_kind_is_reported_not_run(self):
        marker = self.tmp / "ran"
        self.task(1, status="In Progress", extra=f"Wait: touch {marker}\nWait: done-count-since HEAD;rm 3")
        self.task(2, extra=f"Wait: touch {marker}")  # Done tasks are ignored
        out = self.start()
        self.assertIn("WAIT PROBLEM: TASK-1: unknown kind 'touch' (not run)", out)
        self.assertIn("WAIT PROBLEM: TASK-1: expected 'done-count-since", out)
        self.assertNotIn("TASK-2", out.split("## backlog check")[0].split("## backlog")[-1])
        self.assertFalse(marker.exists())

    def test_offline_opt_out_skips_version_check(self):
        (self.repo / "STEM_VERSION").write_text("version: 1.0.0\nrepo: https://github.com/x/stem\n")
        marker = self.tmp / "ls-remote-called"
        real_git = shutil.which("git")  # stub only the network call, pass everything else through
        (self.nogh / "git").write_text(f"#!/bin/sh\n[ \"$1\" = ls-remote ] && {{ touch '{marker}'; exit 1; }}\nexec '{real_git}' \"$@\"\n"); (self.nogh / "git").chmod(0o755)
        self.start({"STEM_OFFLINE": "1"})
        self.assertFalse(marker.exists())
        self.start()
        self.assertTrue(marker.exists())  # the stub is reached without the opt-out


class TaskLinks(Sandbox):
    """scripts/task-links.py: MessageDisplay hook linking TASK-n/DRAFT-n in the shown reply (TASK-472 in the harness)."""
    def setUp(self):
        super().setUp()
        self.proj = self.tmp / "proj"
        for sub in ("tasks", "drafts", "completed", "docs", "decisions"): (self.proj / "backlog" / sub).mkdir(parents=True)
        (self.proj / "backlog/docs/doc-6 - Design.md").write_text("x")
        (self.proj / "backlog/decisions/decision-11 - Pick.md").write_text("x")
        (self.proj / "backlog" / "config.yml").write_text('project_name: "Demo"\ndefault_port: 1\n')
        (self.proj / "backlog/tasks/task-7 - Seven.md").write_text("x")
        (self.proj / "backlog/tasks/task-7.1 - Sub.md").write_text("x")
        (self.proj / "backlog/drafts/draft-2 - Two.md").write_text("x")

    def known(self, port, name="Demo"):
        """Fill the browser cache the way the detached probe does."""
        r = run([sys.executable, str(SCRIPTS / "task-links.py"), "--probe", str(self.proj), name, str(port)], self.proj, {"TMPDIR": str(self.tmp)})
        self.assertEqual(r.returncode, 0)

    def cache(self):
        found = list(self.tmp.glob("stem-task-links-????????.json"))
        try: return json.loads(found[0].read_text()) if found else {}
        except ValueError: return {}

    def wait_for_cache(self, check):
        end = time.time() + 10
        while time.time() < end:
            c = self.cache()
            if "at" in c and check(c): return c
            time.sleep(0.05)
        self.fail("the background probe did not write the expected answer: %r" % self.cache())

    def age_cache(self, seconds):
        path = next(self.tmp.glob("stem-task-links-????????.json")); c = json.loads(path.read_text())
        c["at"] -= seconds; c.pop("tried", None); path.write_text(json.dumps(c))

    def hung(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(16); self.addCleanup(s.close)  # accepts, never answers
        return s.getsockname()[1]

    def test_cache_miss_links_file_and_probes_in_the_background(self):
        port = self.serve("Demo")
        self.assertIn("[TASK-7](backlog/tasks/", self.hook("TASK-7", port))
        self.wait_for_cache(lambda c: c["base"])
        self.assertIn("[TASK-7](http://localhost:%d/tasks/task-7)" % port, self.hook("TASK-7", port))

    def test_stale_answer_is_used_once_and_refreshed_old_answer_is_dropped(self):
        port = self.hung()
        self.known(port)  # nothing answers: base None
        path = next(self.tmp.glob("stem-task-links-????????.json")); c = json.loads(path.read_text())
        c["base"] = "http://localhost:%d" % port; path.write_text(json.dumps(c))
        self.age_cache(120)
        self.assertIn("http://localhost:%d/tasks/task-7" % port, self.hook("TASK-7", port))
        self.assertIn("tried", self.cache())  # a refresh was started
        self.wait_for_cache(lambda c: c["base"] is None)
        self.assertIn("[TASK-7](backlog/tasks/", self.hook("TASK-7", port))
        path.write_text(json.dumps(dict(c, at=time.time() - 7200)))
        self.assertIn("[TASK-7](backlog/tasks/", self.hook("TASK-7", port))

    def test_hung_browser_never_delays_the_display(self):
        port = self.hung(); log = self.tmp / "tl.log"
        started = time.time()
        r = self.hook_log(json.dumps({"delta": "TASK-7", "message_id": "h"}), log, port)
        took = time.time() - started
        self.assertIn("backlog/tasks/", r.stdout)
        self.assertLess(took, 1.5)  # the probe alone waits 2 s
        self.assertIn("browser=unknown", log.read_text())
        self.assertLess(int(re.search(r" ms=(\d+) ", log.read_text()).group(1)), 300)
        self.wait_for_cache(lambda c: c["base"] is None)

    def test_late_stdin(self):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.proj), TMPDIR=str(self.tmp), STEM_TASK_LINKS_LOG=str(self.tmp / "tl.log"))
        for delay, expected in ((0.2, "result=linked"), (1.5, "result=no-input")):
            p = subprocess.Popen([sys.executable, str(SCRIPTS / "task-links.py")], cwd=str(self.proj), env=env, text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            time.sleep(delay)
            try: p.stdin.write(json.dumps({"delta": "TASK-7", "message_id": "late"})); p.stdin.close()
            except (BrokenPipeError, OSError): pass
            p.wait(timeout=10); p.stdout.close(); p.stderr.close()
            try: p.stdin.close()
            except (BrokenPipeError, OSError): pass
            self.assertEqual(p.returncode, 0)
            self.assertIn(expected, (self.tmp / "tl.log").read_text().splitlines()[-1])

    def hook(self, delta, port=None, msg="m1"):
        env = {"CLAUDE_PROJECT_DIR": str(self.proj), "TMPDIR": str(self.tmp)}
        if port: env["STEM_BACKLOG_PORT"] = str(port)
        r = run([sys.executable, str(SCRIPTS / "task-links.py")], self.proj, env, stdin=json.dumps({"delta": delta, "message_id": msg}))
        self.assertEqual(r.returncode, 0)
        return json.loads(r.stdout)["hookSpecificOutput"]["displayContent"] if r.stdout.strip() else None

    def serve(self, name):
        import http.server, threading
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.end_headers(); self.wfile.write(json.dumps({"projectName": name}).encode())
            def log_message(self, *a): pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def hook_log(self, stdin, log, port=None):
        env = {"CLAUDE_PROJECT_DIR": str(self.proj), "TMPDIR": str(self.tmp)}
        if log: env["STEM_TASK_LINKS_LOG"] = str(log)
        if port: env["STEM_BACKLOG_PORT"] = str(port)
        return run([sys.executable, str(SCRIPTS / "task-links.py")], self.proj, env, stdin=stdin)

    def test_diagnostic_log_lines_without_reply_text(self):
        log = self.tmp / "tl.log"
        port = self.serve("Demo"); self.known(port)
        for stdin in (json.dumps({"delta": "SECRETWORD TASK-7", "message_id": "a1", "final": True}),   # linked
                      json.dumps({"delta": "SECRETWORD plain", "message_id": "a2"}),                     # skipped
                      json.dumps({"delta": "SECRETWORD ./nothing.zz", "message_id": "a3"}),              # unchanged
                      "", "not json"):                                                                   # no-input
            self.assertEqual(self.hook_log(stdin, log, port).returncode, 0)
        lines = log.read_text().splitlines()
        self.assertEqual(len(lines), 5)
        self.assertNotIn("SECRETWORD", log.read_text())
        self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\dT[\d:]+Z mid=a1 len=\d+ final=1 result=linked ms=\d+ browser=cached-yes$")
        self.assertIn("mid=a2", lines[1]); self.assertIn("result=skipped", lines[1]); self.assertIn("final=0", lines[1])
        self.assertIn("result=unchanged", lines[2])
        self.assertIn("result=no-input", lines[3]); self.assertIn("len=-1", lines[3])

    def test_diagnostic_log_records_error_and_never_fails_the_hook(self):
        log = self.tmp / "tl.log"
        env = {"CLAUDE_PROJECT_DIR": str(self.proj), "TMPDIR": str(self.tmp), "STEM_TASK_LINKS_LOG": str(log)}
        code = "import sys, runpy; sys.path.insert(0, %r); import hooklib; hooklib.read_input = lambda: {'delta': 'TASK-7', 'message_id': 'e1'}; m = runpy.run_path(%r, run_name='x'); m['transform'] = None; m['run'].__globals__['transform'] = lambda *a, **k: 1/0; m['main']()" % (str(SCRIPTS), str(SCRIPTS / "task-links.py"))
        r = run([sys.executable, "-c", code], self.proj, env)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))
        self.assertIn("result=error:ZeroDivisionError", log.read_text())

    def test_no_log_without_variable_and_unlogged_output_identical(self):
        log = self.tmp / "tl.log"
        a = self.hook_log(json.dumps({"delta": "TASK-7", "message_id": "x"}), None)
        b = self.hook_log(json.dumps({"delta": "TASK-7", "message_id": "x"}), log)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.assertEqual([f.name for f in self.proj.iterdir() if f.suffix == ".log"], [])

    def test_file_links_without_browser(self):
        out = self.hook("See TASK-7, TASK-7.1 and DRAFT-2.")
        self.assertIn("[TASK-7](backlog/tasks/task-7%20-%20Seven.md)", out)
        self.assertIn("[TASK-7.1](backlog/tasks/task-7.1%20-%20Sub.md)", out)
        self.assertIn("[DRAFT-2](backlog/drafts/draft-2%20-%20Two.md)", out)

    def test_browser_links_when_this_projects_browser_answers(self):
        port = self.serve("Demo"); self.known(port)
        out = self.hook("TASK-7 and DRAFT-2", port)
        self.assertIn("[TASK-7](http://localhost:%d/tasks/task-7)" % port, out)
        self.assertIn("[DRAFT-2](backlog/drafts/", out)  # the browser has no draft page

    def test_doc_and_decision_links(self):
        out = self.hook("See doc-6, `decision-11` and doc-99.")
        self.assertIn("[doc-6](backlog/docs/doc-6%20-%20Design.md)", out)
        self.assertIn("[`decision-11`](backlog/decisions/decision-11%20-%20Pick.md)", out)
        self.assertIn("doc-99.", out); self.assertNotIn("[doc-99]", out)  # no file, no link
        self.wait_for_cache(lambda c: not c["base"])  # TASK-533: the late probe of the first call would overwrite known() below
        port = self.serve("Demo"); self.known(port)
        out = self.hook("doc-6 and decision-11", port)
        self.assertIn("[doc-6](http://localhost:%d/documentation/doc-6)" % port, out)
        self.assertIn("[decision-11](http://localhost:%d/decisions/decision-11)" % port, out)

    def test_other_projects_browser_is_not_used(self):
        port = self.serve("Other"); self.known(port)
        self.assertIn("[TASK-7](backlog/tasks/", self.hook("TASK-7", port))

    def test_port_from_parent_ports_file(self):
        port = self.serve("Demo"); self.known(port)
        (self.tmp / ".backlog-ports").write_text("other=1\nproj=%d\n" % port)
        self.assertIn("http://localhost:%d/tasks/task-7" % port, self.hook("TASK-7"))

    def test_leaves_code_links_urls_and_unknown_ids_alone(self):
        self.assertIsNone(self.hook("`TASK-7 x` [TASK-7](x) https://h/TASK-7 TASK-99 task-7 xTASK-7"))
        self.assertIsNone(self.hook("```", msg="f"))  # opens a fence in one batch ...
        self.assertIsNone(self.hook("TASK-7", msg="f"))  # ... still inside it in the next batch
        self.assertIsNone(self.hook("```", msg="f"))
        self.assertIn("[TASK-7](", self.hook("TASK-7", msg="f"))

    def test_slash_hyphen_compound_and_id_only_code(self):
        f = "backlog/tasks/task-7%20-%20Seven.md"; d = "backlog/drafts/draft-2%20-%20Two.md"
        self.assertEqual(self.hook("TASK-7/DRAFT-2 und TASK-7-Datei"), "[TASK-7](%s)/[DRAFT-2](%s) und [TASK-7](%s)-Datei" % (f, d, f))
        self.assertEqual(self.hook("`TASK-7/DRAFT-2`"), "[`TASK-7`](%s)/[`DRAFT-2`](%s)" % (f, d))
        self.assertIsNone(self.hook("`run TASK-7` `TASK-7/TASK-99`"))

    def test_existing_file_paths_become_links(self):
        (self.proj / "scripts").mkdir(); (self.proj / "scripts/a b.py").write_text("x"); (self.proj / "README.md").write_text("x")
        (self.tmp / "sib.md").write_text("x")
        out = self.hook("See scripts/a b.py, README.md. and `README.md:3`, ../sib.md, TASK-7.md")
        self.assertIn("[README.md](./README.md).", out)
        self.assertIn("[`README.md:3`](./README.md:3)", out)
        self.assertIn("[../sib.md](../sib.md)", out)
        self.assertIn("[TASK-7.md](backlog/tasks/task-7%20-%20Seven.md)", out)
        self.assertIn("See scripts/a b.py,", out)  # a space ends a plain-text path: no false link to scripts/a
        (self.proj / "scripts/c.py").write_text("x")
        self.assertEqual(self.hook("`scripts/c.py`"), "[`scripts/c.py`](scripts/c.py)")
        self.assertIsNone(self.hook("missing/file.md, v2.0.0, z.B. das, https://h/README.md, [README.md](x), `git status`, README"))
        self.assertIn("[README.md:12](./README.md:12)", self.hook("README.md:12"))
        self.assertIsNone(self.hook("C:\\x\\README.md /etc/hosts [see README.md][1]"))

    def test_fence_markers_must_match_to_close(self):
        self.assertIn("[TASK-7](", self.hook("```x``` then TASK-7\nTASK-7", msg="g"))  # same-line span is no fence
        out = self.hook("~~~\n```\nTASK-7\n~~~\nTASK-7", msg="h")  # ``` inside ~~~ neither opens nor closes
        self.assertEqual(out.count("[TASK-7]("), 1); self.assertTrue(out.endswith("[TASK-7](backlog/tasks/task-7%20-%20Seven.md)"))
        self.assertIsNone(self.hook("````\n```\nTASK-7\n```\nTASK-7\n````", msg="i"))

    def test_silent_outside_a_backlog_project(self):
        shutil.rmtree(self.proj / "backlog")
        self.assertIsNone(self.hook("TASK-7"))


class DetachReminder(unittest.TestCase):
    def run_hook(self, name, resp, tool_input=""):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/detach-reminder.py")], input=json.dumps({"tool_name": name, "tool_response": resp, "tool_input": tool_input}), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        return r.stdout

    def test_names_the_new_session_id(self):
        out = self.run_hook("mcp__ccd_session__start_session", {"text": "Session started: local_9fba1ca7-f86e-4b22-8699-7acdf0890fa8"})
        msg = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn('detach_session with session_id "local_9fba1ca7-f86e-4b22-8699-7acdf0890fa8"', msg)

    def test_distinguishes_report_back_from_handoff(self):
        resp = {"text": "Session started: local_9fba1ca7-f86e-4b22-8699-7acdf0890fa8"}
        ctx = lambda brief: json.loads(self.run_hook("mcp__ccd_session__start_session", resp, {"prompt": brief}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("keep it linked", ctx("Report to the starter only when the task is finished."))
        self.assertNotIn("keep it linked", ctx("Never message or answer the starting session (do not report back)."))
        self.assertIn("Call detach_session", ctx("Never message or answer the starting session (do not report back)."))
        self.assertRegex(ctx("Never report back to the starting session."), "clean up leftovers.*no unclear leftover file")  # TASK-628
        self.assertIn("archive_session on this session as the last call of the turn, without asking", ctx("Never message or answer the starting session (do not report back)."))  # TASK-622

    def test_silent_for_other_tools_and_proposals(self):
        self.assertEqual(self.run_hook("Bash", {"text": "started local_9fba1ca7-f86e-4b22-8699-7acdf0890fa8"}), "")
        self.assertEqual(self.run_hook("mcp__ccd_session__start_session", {"text": "proposal card shown"}), "")


class PromoteCheck(SandboxRepo):
    HEAD = "| Rule / change | Hypothesis | Metric | Baseline | Check by | Confounders | Result | Grade |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"

    def check(self, experiments, learnings=""):
        (self.repo / "docs/agent").mkdir(parents=True, exist_ok=True)
        (self.repo / "docs/agent/EXPERIMENTS.md").write_text(self.HEAD + experiments)
        (self.repo / "docs/agent/NEXT_RETRO.md").write_text(learnings)
        return run(["bash", "scripts/promote-check.sh"], self.repo, self.env)

    def test_nothing_to_promote_prints_nothing(self):
        r = self.check("| A | h | m | b | c | x | open | G0 |\n| B | h | m | b | c | x | not effective | G2 |\n| C | h | m | b | c | x | effective, promoted #12 | G2 |\n| D | h | m | b | c | x | indication | G1 |\n",
                       "- [TASK-1 / 2026-10-01] effective at G1 only\n")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_effective_g2_items_are_listed(self):
        r = self.check("| Rule E | h | m | b | c | x | effective | G2 (two projects) |\n", "- [TASK-2 / 2026-10-02] batching effective, G3 → promote\n")
        self.assertIn("promote candidate: EXPERIMENTS.md: Rule E", r.stdout)
        self.assertIn("promote candidate: NEXT_RETRO.md: - [TASK-2", r.stdout)


class Probes(SandboxRepo):
    AC = "<!-- AC:BEGIN -->\n{}\n<!-- AC:END -->"

    def probe_task(self, n, lines, status="Done"):
        self.task(n, status=status, extra=self.AC.format("\n".join(lines)))

    def fire(self, pid, extra_env=None, at="scripts/x.sh:1"):
        env = {"STEM_TEST": "", "CI": "", "STEM_TRON": ""}; env.update(extra_env or {})
        return run(["python3", "scripts/probe.py", "fire", pid, "--at", at], self.repo, dict(self.env, **env))

    def log(self):
        p = self.repo / "docs/agent/probes.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def test_fire_writes_three_keys_and_skips_tests(self):
        self.assertEqual(self.fire("TASK-1#1", {"STEM_TEST": "1"}).returncode, 0)
        self.assertEqual(self.fire("TASK-1#1", {"CI": "true"}).returncode, 0)
        self.assertEqual(self.fire("TASK-1#1", {"STEM_TRON": "1"}).returncode, 0)  # TASK-430: an unattended run is no user use
        self.assertEqual(self.log(), [])
        self.assertEqual(self.fire("TASK-1#1").returncode, 0)
        (rec,) = self.log()
        self.assertEqual(sorted(rec), ["at", "id", "ts"]); self.assertEqual((rec["id"], rec["at"]), ("TASK-1#1", "scripts/x.sh:1"))

    def test_test_files_set_stem_test(self):  # TASK-430 AC#2: the shared test module sets STEM_TEST=1 for the run and its subprocesses
        env = {k: v for k, v in os.environ.items() if k != "STEM_TEST"}
        code = "import sys; sys.path.insert(0, sys.argv[1]); import shard, subprocess; print(subprocess.run([sys.executable, '-c', 'import os; print(os.environ.get(\\'STEM_TEST\\'))'], capture_output=True, text=True).stdout.strip())"
        r = subprocess.run([sys.executable, "-c", code, str(ROOT / ".github/tests")], capture_output=True, text=True, env=env)
        self.assertEqual(r.stdout.strip(), "1", r.stderr)

    def test_fire_never_fails_on_bad_input(self):
        for args in ([], ["nonsense", "--at", "x"], ["TASK-1#1"], ["TASK-1#1", "--at"]):
            r = run(["python3", "scripts/probe.py", "fire", *args], self.repo, self.env)
            self.assertEqual((r.returncode, r.stdout, self.log()), (0, "", []))

    def test_report_open_fired_and_silent(self):
        run(["git", "init", "-q"], self.repo)
        r = lambda: run(["python3", "scripts/probe.py", "report"], self.repo, self.env).stdout
        self.probe_task(1, ["- [ ] #1 plain"]); self.assertEqual(r(), "")
        self.probe_task(1, ["- [ ] #1 a [probe: TASK-1#1]", "- [ ] #2 b [probe: TASK-1#2]", "- [x] #3 c [probe: TASK-1#3]", "- [ ] #4 d [probe: TASK-9#4]"])
        self.assertEqual(r().strip(), "probes: 2 open, 0 fired (docs/agent/PROBES.md)")
        self.fire("TASK-1#2")
        out = r(); self.assertIn("1 open, 1 fired (TASK-1#2)", out); self.assertIn("close the AC", out)

    def test_stray_reports_calls_without_an_open_probe_ac(self):  # TASK-616
        run(["git", "init", "-q"], self.repo)
        st = lambda: run(["python3", "scripts/probe.py", "stray"], self.repo, self.env).stdout
        (self.repo / "scripts").mkdir(exist_ok=True)
        (self.repo / "scripts/feature.sh").write_text("python3 scripts/probe.py fire TASK-1#1 --at scripts/feature.sh:1\n")
        run(["git", "add", "-A"], self.repo)
        self.probe_task(1, ["- [ ] #1 a [probe: TASK-1#1]"]); self.assertEqual(st(), "")                  # open probe AC: call is live
        self.probe_task(1, ["- [x] #1 a [probe: TASK-1#1]"]); self.assertIn("TASK-1#1 in scripts/feature.sh", st())  # AC closed, call left
        self.probe_task(1, ["- [ ] #1 a"]); self.assertIn("TASK-1#1 in scripts/feature.sh", st())           # marker lost
        (self.repo / "scripts/feature.sh").write_text("echo clean\n"); self.assertEqual(st(), "")           # call removed

    def test_report_only_confirms_complete_probe_records(self):
        self.probe_task(1, ["- [ ] #1 a [probe: TASK-1#1]"])
        log_path = self.repo / "docs/agent/probes.jsonl"
        log_path.parent.mkdir(parents=True)
        valid = {"id": "TASK-1#1", "ts": "2026-11-12T09:41:07Z", "at": "scripts/x.sh:1"}
        invalid = (
            "{}", "[]", "{invalid json",
            json.dumps({"id": "TASK-1#1"}),
            json.dumps(dict(valid, id=["TASK-1#1"])),
            json.dumps(dict(valid, ts="2026-02-30T09:41:07Z")),
            json.dumps(dict(valid, ts="2026-11-12")),
            json.dumps(dict(valid, at=" ")),
            json.dumps(dict(valid, at="path\nmore")),
            json.dumps(dict(valid, extra="unexpected field")),
        )
        for line in invalid:
            with self.subTest(line=line):
                log_path.write_text(line + "\n")
                out = run(["python3", "scripts/probe.py", "report"], self.repo, self.env)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn("1 open, 0 fired", out.stdout)
        log_path.write_text("\n".join((*invalid, json.dumps(valid))) + "\n")
        out = run(["python3", "scripts/probe.py", "report"], self.repo, self.env)
        self.assertIn("0 open, 1 fired (TASK-1#1)", out.stdout)

    def test_fire_ignores_empty_source(self):
        self.assertEqual(self.fire("TASK-1#1", at=" \t ").returncode, 0)
        self.assertEqual(self.log(), [])

    def test_orphans_count_commit_dates_after_marker(self):
        self.probe_task(1, ["- [ ] #1 a [probe: TASK-1#1]"], status="To Do")
        run(["git", "add", "-A"], self.repo)
        run(["git", "commit", "-qm", "add", "--date=2026-01-01T10:00:00"], self.repo, {"GIT_COMMITTER_DATE": "2026-01-01T10:00:00"})
        for d in ("02", "03", "04"):
            (self.repo / f"f{d}").write_text(d); run(["git", "add", "-A"], self.repo)
            run(["git", "commit", "-qm", d], self.repo, {"GIT_COMMITTER_DATE": f"2026-01-{d}T10:00:00"})
        o = lambda n: run(["python3", "scripts/probe.py", "orphans", "--sessions", str(n)], self.repo, self.env).stdout
        self.assertIn("TASK-1#1: 3 sessions without firing", o(3)); self.assertEqual(o(4), "")
        self.fire("TASK-1#1"); self.assertEqual(o(3), "")

    def test_session_start_prints_probe_line(self):
        self.probe_task(1, ["- [ ] #1 a [probe: TASK-1#1]"], status="To Do")
        self.assertIn("probes: 1 open, 0 fired", run(["bash", "scripts/session-start.sh"], self.repo, dict(self.env, STEM_OFFLINE="1")).stdout)

    def test_done_task_may_keep_probe_ac_open_only_with_one_call(self):
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.probe_task(1, ["- [ ] #1 a [probe: TASK-1#1]"])
        check = lambda: run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertNotEqual(check().returncode, 0)  # no probe call in code yet
        (self.repo / "scripts/feature.sh").write_text("python3 scripts/probe.py fire TASK-1#1 --at scripts/feature.sh:1\n")
        run(["git", "add", "-A"], self.repo)
        self.assertEqual(check().returncode, 0, check().stdout)
        (self.repo / "scripts/feature2.sh").write_text("python3 scripts/probe.py fire TASK-1#1 --at scripts/feature2.sh:1\n")
        run(["git", "add", "-A"], self.repo)
        self.assertNotEqual(check().returncode, 0)  # two calls: ambiguous
        run(["git", "rm", "-qf", "scripts/feature2.sh"], self.repo)
        self.probe_task(1, ["- [ ] #1 a [probe: TASK-1#2]", "- [ ] #2 b"]); run(["git", "add", "-A"], self.repo)
        self.assertIn("Done with 2 unchecked", check().stdout)  # wrong id on #1 and a plain AC #2


    def test_forced_done_is_refused_at_commit_unless_every_open_ac_has_a_valid_probe(self):  # TASK-642
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        (self.repo / "scripts/feature.sh").write_text("python3 scripts/probe.py fire TASK-1#1 --at scripts/feature.sh:1\n")
        note = "<!-- SECTION:NOTES:BEGIN -->\nuser-accepted: x\n<!-- SECTION:NOTES:END -->"
        def commit(*acs):   # the file as `-s Done --force` leaves it: Done with these criteria
            self.task(1, extra=self.AC.format("\n".join(acs)) + "\n" + note); return self.commit("TASK-1: done")
        for acs in (["- [ ] #1 a"], ["- [ ] #1 a [probe: TASK-1#1]", "- [ ] #2 b"], ["- [ ] #1 a [probe: TASK-2#1]"], ["- [x] #1 a", "- [ ] #2 b [probe: TASK-1#2]"]):
            r = commit(*acs); self.assertNotEqual(r.returncode, 0, acs); self.assertIn("TASK-1: Done with 1 unchecked box(es)", r.stderr)
        r = commit("- [ ] #1 a [probe: TASK-1#1]", "- [x] #2 b"); self.assertEqual(r.returncode, 0, r.stderr)


class PreCommit(SandboxRepo):
    def commit(self, msg):  # commit-msg hook is active together with pre-commit
        return super().commit("TASK-1: " + msg)

    def test_rename_into_blocked_file_is_rejected(self):
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        (self.repo / "notes.txt").write_text("confidential\n" * 20); self.assertEqual(self.commit("init").returncode, 0)
        run(["git", "mv", "notes.txt", "notes.pdf"], self.repo)
        r = run(["git", "commit", "-qm", "TASK-1: rename"], self.repo, self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("notes.pdf", r.stderr)


    def done_task(self, box, notes, status="Done", name="task-1 - x"):
        d = self.repo / "backlog/tasks"; d.mkdir(parents=True, exist_ok=True); f = d / f"{name}.md"
        f.write_text(f"---\nid: TASK-1\nstatus: {status}\n---\n\n- [{box}] #1 works\n<!-- SECTION:NOTES:BEGIN -->\n{notes}\n<!-- SECTION:NOTES:END -->\n")
        return f

    def commit_index(self):   # commits what is staged; the worktree may differ
        return run(["git", "commit", "-qm", "TASK-1: done"], self.repo, self.env)

    def test_staged_done_task_is_not_masked_by_the_worktree(self):  # TASK-658
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        proof = "run.sh t PASS x.log"
        for box, notes, later in ((" ", proof, "ticked"), (" ", proof, "deleted"), ("x", "", "deleted"), ("x", "", "evidence added"), (" ", proof, "reopened")):
            with self.subTest(box=box, notes=notes, later=later):
                f = self.done_task(box, notes); run(["git", "add", "-A"], self.repo)
                if later == "deleted": f.unlink()
                else: self.done_task("x", proof, status="In Progress" if later == "reopened" else "Done")
                r = self.commit_index()
                self.assertNotEqual(r.returncode, 0, r.stderr); self.assertIn("refusing partial task commit", r.stderr)
                run(["git", "reset", "-q"], self.repo); f.unlink(missing_ok=True)

    def test_full_renamed_and_unfinished_task_commits_still_pass(self):  # TASK-658
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        self.done_task(" ", "first", status="In Progress"); run(["git", "add", "-A"], self.repo)
        f = self.done_task(" ", "later, not staged", status="In Progress")
        r = self.commit_index(); self.assertEqual(r.returncode, 0, r.stderr)
        f.unlink(); self.done_task("x", "run.sh t PASS x.log")
        r = self.commit("done"); self.assertEqual(r.returncode, 0, r.stderr)
        run(["git", "mv", "backlog/tasks/task-1 - x.md", "backlog/tasks/task-1 - renamed.md"], self.repo)
        r = self.commit_index(); self.assertEqual(r.returncode, 0, r.stderr)

    def dep_task(self, n, status, deps=(), name=None):
        d = self.repo / "backlog/tasks"; d.mkdir(parents=True, exist_ok=True); f = d / f"{name or f'task-{n} - Prüfung'}.md"
        lines = "".join(f"  - TASK-{x}\n" for x in deps)
        f.write_text(f"---\nid: TASK-{n}\nstatus: {status}\n" + (f"dependencies:\n{lines}" if deps else "")
                     + "---\n\n- [x] #1 works\n<!-- SECTION:NOTES:BEGIN -->\nrun.sh t PASS x.log\n<!-- SECTION:NOTES:END -->\n")
        return f

    def each_implementation(self):   # TASK-659: the python check and the shell fallback must behave the same
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        for python in (True, False):
            if not python:
                run(["git", "rm", "-q", "scripts/check-backlog-done.py"], self.repo); self.assertEqual(self.commit_index().returncode, 0)
            yield python
            run(["git", "rm", "-rqf", "--ignore-unmatch", "backlog/tasks"], self.repo); shutil.rmtree(self.repo / "backlog/tasks", ignore_errors=True)
            run(["git", "commit", "-qm", "TASK-1: clear", "--allow-empty"], self.repo, self.env)

    def test_dependency_status_is_read_from_the_commit(self):  # TASK-659
        for python in self.each_implementation():
            for staged in ("To Do", None):   # the dependency is Done in the work folder only: committed as To Do, or not committed at all
                dep = self.dep_task(2, staged or "Done")
                if staged: run(["git", "add", str(dep)], self.repo)
                self.dep_task(2, "Done")
                run(["git", "add", str(self.dep_task(1, "Done", deps=(2,)))], self.repo)
                r = self.commit_index()
                self.assertNotEqual(r.returncode, 0, f"python={python} {staged}"); self.assertIn("depends on TASK-2 which is not Done", r.stderr)
                run(["git", "rm", "-rqf", "--cached", "--ignore-unmatch", "backlog/tasks"], self.repo)
            run(["git", "add", str(self.dep_task(2, "Done"))], self.repo); self.assertEqual(self.commit_index().returncode, 0)
            self.dep_task(2, "To Do")   # reopened in the work folder only: the commit still holds it as Done
            run(["git", "add", str(self.dep_task(1, "Done", deps=(2,)))], self.repo)
            r = self.commit_index(); self.assertEqual(r.returncode, 0, f"python={python} {r.stderr}")

    def test_duplicate_ids_are_read_from_the_commit(self):  # TASK-659
        for python in self.each_implementation():
            a = self.dep_task(2, "To Do", name='task-2 - a "quoted" one'); b = self.dep_task(2, "To Do", name="task-2 - b")
            run(["git", "add", str(a), str(b)], self.repo); b.unlink()
            r = self.commit_index()
            self.assertNotEqual(r.returncode, 0, f"python={python}"); self.assertIn("duplicate task id: task-2", r.stderr)

    def test_secret_files_and_stripe_keys_are_rejected(self):
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        stripe = "sk_" + "live_" + "a1B2" * 6  # split so this file does not trip the guard
        for name, text in ((".envrc", "export K=x"), ("prod.env", "K=x"), ("cfg/app.env", "K=x"), ("pay.txt", "k=" + stripe)):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True); (self.repo / name).write_text(text + "\n")
            r = self.commit(name)
            self.assertNotEqual(r.returncode, 0, name); self.assertIn(name, r.stderr)
            run(["git", "reset", "-q"], self.repo); (self.repo / name).unlink()
        (self.repo / "prod.env.example").write_text("K=\n")
        self.assertEqual(self.commit("example").returncode, 0)

    def test_newly_done_task_needs_verify_evidence_not_an_outcome_line(self):
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        d = self.repo / "backlog/tasks"; d.mkdir(parents=True, exist_ok=True)
        f = d / "task-1 - x.md"
        f.write_text("---\nid: TASK-1\nstatus: Done\n---\n\nbody\n")
        r = self.commit("done without outcome")   # TASK-514: no Outcome line is required; only verify evidence is
        self.assertNotIn("Outcome", r.stderr)
        f.write_text("---\nid: TASK-1\ntitle: PASS review\nstatus: Done\n---\n\nrun.sh outside PASS /tmp/log\n<!-- SECTION:NOTES:BEGIN -->\nAC#1: E1 no PASS recorded\nOutcome: unknown\n<!-- SECTION:NOTES:END -->\n")
        r = self.commit("done without verify evidence")  # TASK-312
        self.assertNotEqual(r.returncode, 0); self.assertIn("verify evidence", r.stderr)
        f.write_text("---\nid: TASK-1\nstatus: Done\n---\n\n<!-- SECTION:NOTES:BEGIN -->\nrun.sh tests PASS /tmp/log\nOutcome: unknown\n<!-- SECTION:NOTES:END -->\n")
        self.assertEqual(self.commit("done with outcome").returncode, 0)
        f.write_text("---\nid: TASK-1\nstatus: Done\n---\n\nuser-accepted: reviewed by hand\nOutcome: unknown\nmore notes\n")
        self.assertEqual(self.commit("edit a finished task").returncode, 0)
        g = d / "task-2 - y.md"  # an old Done task without Outcome that is only edited never blocks
        g.write_text("---\nid: TASK-2\nstatus: Done\n---\n\nold\n")
        run(["git", "add", "-A"], self.repo); run(["git", "commit", "-qm", "TASK-1: old", "--no-verify"], self.repo, self.env)
        g.write_text("---\nid: TASK-2\nstatus: Done\n---\n\nold edited\n")
        self.assertEqual(self.commit("touch old").returncode, 0)

    def test_new_script_blocks_a_review_waiver_on_done(self):  # retro 2026-11-22 (R-REVIEW)
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        d = self.repo / "backlog/tasks"; d.mkdir(parents=True, exist_ok=True)
        (self.repo / "scripts").mkdir(exist_ok=True); (self.repo / "scripts/newtool.sh").write_text("#!/bin/sh\necho x\n")
        f = d / "task-1 - x.md"
        f.write_text("---\nid: TASK-1\nstatus: Done\n---\n\n<!-- SECTION:NOTES:BEGIN -->\nrun.sh t PASS /tmp/l\nOutcome: unknown\nReview waived: small\n<!-- SECTION:NOTES:END -->\n")
        r = self.commit("new script with waiver")
        self.assertNotEqual(r.returncode, 0); self.assertIn("independent review", r.stderr)
        f.write_text("---\nid: TASK-1\nstatus: Done\n---\n\n<!-- SECTION:NOTES:BEGIN -->\nrun.sh t PASS /tmp/l\nOutcome: unknown\nReview waived: small\nReview (independent subagent): ok\n<!-- SECTION:NOTES:END -->\n")
        self.assertEqual(self.commit("new script with review").returncode, 0)

    def test_generated_hook_files_must_match_their_source_in_the_index(self):  # TASK-503
        for f in (".claude/settings.json", ".codex/hooks.json", ".deutschlandgpt/settings.json", "docs/agent/HOOKS.md", "dgpt.md"):
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True); shutil.copy(ROOT / f, self.repo / f)
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        doc = self.repo / "docs/agent/HOOKS.md"; doc.write_text(doc.read_text() + "hand edit\n")
        r = self.commit("hand-edited generated file")
        self.assertNotEqual(r.returncode, 0); self.assertIn("docs/agent/HOOKS.md", r.stderr)
        run(["git", "reset", "-q"], self.repo); run(["git", "checkout", "-q", "--", "docs/agent/HOOKS.md"], self.repo)
        m = self.repo / "scripts/hooks/manifest.json"; d = json.loads(m.read_text())
        d["guards"][0]["script"] += ".renamed"; m.write_text(json.dumps(d, indent=2) + "\n")
        self.assertEqual(run([sys.executable, "scripts/hooks-sync.py"], self.repo).returncode, 0)
        run(["git", "add", "scripts/hooks/manifest.json"], self.repo)
        r = run(["git", "commit", "-qm", "TASK-1: source only"], self.repo)
        self.assertNotEqual(r.returncode, 0); self.assertIn("docs/agent/HOOKS.md", r.stderr)
        self.assertEqual(self.commit("source and generated").returncode, 0)

    def gen_hook_change(self):  # stage a manifest change with regenerated files, so the generated-files check runs
        for f in (".claude/settings.json", ".codex/hooks.json", ".deutschlandgpt/settings.json", "docs/agent/HOOKS.md", "dgpt.md"):
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True); shutil.copy(ROOT / f, self.repo / f)
        self.assertEqual(self.commit("init").returncode, 0)
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        m = self.repo / "scripts/hooks/manifest.json"; d = json.loads(m.read_text())
        d["guards"][0]["script"] += ".renamed"; m.write_text(json.dumps(d, indent=2) + "\n")
        self.assertEqual(run([sys.executable, "scripts/hooks-sync.py"], self.repo).returncode, 0)
        run(["git", "add", "-A"], self.repo)

    def test_failing_mktemp_names_the_cause_not_drift(self):  # TASK-597
        self.gen_hook_change()
        shim = self.repo.parent / "shim"; shim.mkdir(exist_ok=True)
        (shim / "mktemp").write_text("#!/bin/sh\necho 'mktemp: failed' >&2\nexit 1\n"); (shim / "mktemp").chmod(0o755)
        env = dict(self.env, PATH=f"{shim}:{self.env['PATH']}", TMPDIR="/nonexistent-tmp")
        r = run(["bash", "scripts/githooks/pre-commit"], self.repo, env)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("cannot create a temporary directory (TMPDIR=/nonexistent-tmp", r.stderr)
        self.assertNotIn("do not match", r.stderr); self.assertNotIn("Read-only", r.stderr); self.assertNotIn("/.claude", r.stderr)

    def test_unusable_tmpdir_falls_back_to_the_git_dir(self):  # TASK-597
        self.gen_hook_change()
        shim = self.repo.parent / "shim"; shim.mkdir(exist_ok=True); log = self.repo.parent / "mktemp.log"
        real = shutil.which("mktemp")
        (shim / "mktemp").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\nexec "{real}" "$@"\n'); (shim / "mktemp").chmod(0o755)
        env = dict(self.env, PATH=f"{shim}:{self.env['PATH']}", TMPDIR=str(self.repo.parent / "missing-tmp") + "/")
        r = run(["bash", "scripts/githooks/pre-commit"], self.repo, env)
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = log.read_text().splitlines()
        self.assertEqual(calls[0], f"-d {self.repo.parent}/missing-tmp/stem-precommit.XXXXXX")  # explicit template under TMPDIR
        self.assertTrue(calls[1].endswith("/.git/stem-precommit.XXXXXX"), calls)  # fallback inside the git dir
        self.assertEqual(list((self.repo / ".git").glob("stem-precommit.*")), [])  # cleaned up by the trap

    def test_git_ignored_generated_hook_file_is_not_drift(self):  # TASK-568
        for f in (".claude/settings.json", ".deutschlandgpt/settings.json", "docs/agent/HOOKS.md", "dgpt.md"):
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True); shutil.copy(ROOT / f, self.repo / f)
        (self.repo / ".gitignore").write_text(".codex/\n")
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        m = self.repo / "scripts/hooks/manifest.json"; d = json.loads(m.read_text())
        d["guards"][0]["script"] += ".renamed"; m.write_text(json.dumps(d, indent=2) + "\n")
        self.assertEqual(run([sys.executable, "scripts/hooks-sync.py"], self.repo).returncode, 0)  # also writes the ignored .codex/hooks.json
        r = self.commit("source and generated, .codex ignored")
        self.assertEqual(r.returncode, 0, r.stderr)
        # a tracked or unignored generated file that drifts is still caught
        doc = self.repo / "docs/agent/HOOKS.md"; doc.write_text(doc.read_text() + "hand edit\n")
        r = self.commit("hand edit"); self.assertNotEqual(r.returncode, 0); self.assertIn("docs/agent/HOOKS.md", r.stderr)

    def test_api_key_pattern_needs_a_boundary(self):
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo)
        self.assertEqual(self.commit("init").returncode, 0)
        (self.repo / "notes.md").write_text("see docs/audits/task-15-profile-walkthrough-results/\n")
        self.assertEqual(self.commit("path").returncode, 0)  # 'sk-' inside a word is not a key
        for key in ("s" + "k-" + "a1B2" * 6, "s" + "k-ant-" + "a1B2" * 6):  # split so this file does not trip the guard
            (self.repo / "cfg.txt").write_text("KEY=" + key + "\n")
            r = self.commit("key")
            self.assertNotEqual(r.returncode, 0, key); self.assertIn("cfg.txt", r.stderr)
            run(["git", "reset", "-q"], self.repo); (self.repo / "cfg.txt").unlink()

class RunWrapper(Sandbox):
    def test_python_compile_from_readonly_source_uses_log_cache(self):
        source = self.tmp / "external product"
        source.mkdir()
        module = source / "sample.py"
        module.write_text("VALUE = 42\n")
        source.chmod(0o555)
        env = dict(os.environ, PYTHONPYCACHEPREFIX="")
        env["AGENT_LOG_DIR"] = str(self.tmp / "logs with spaces")
        try:
            with self.assertRaises(PermissionError):
                (source / "write-probe").write_text("must fail")
            r = run(["bash", str(SCRIPTS / "run.sh"), "compile", sys.executable,
                     "-m", "py_compile", str(module)], self.tmp, env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse(list(source.rglob("*.pyc")))
            self.assertTrue(list((self.tmp / "logs with spaces/python-cache").rglob("sample*.pyc")))
        finally:
            source.chmod(0o755)

    def test_python_cache_override_is_preserved(self):
        module = self.tmp / "custom.py"
        module.write_text("VALUE = 42\n")
        cache = self.tmp / "explicit cache"
        logs = self.tmp / "logs"
        env = dict(os.environ, PYTHONPYCACHEPREFIX=str(cache), AGENT_LOG_DIR=str(logs))
        r = run(["bash", str(SCRIPTS / "run.sh"), "compile", sys.executable,
                 "-m", "py_compile", str(module)], self.tmp, env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(list(cache.rglob("custom*.pyc")))
        self.assertFalse((logs / "python-cache").exists())

    def test_parallel_runs_with_same_label_get_own_logs(self):
        env = dict(os.environ, AGENT_LOG_DIR=str(self.tmp / "logs"))
        procs = [subprocess.Popen(["bash", str(SCRIPTS / "run.sh"), "same", "true"], env=env, stdout=subprocess.DEVNULL) for _ in range(3)]
        for p in procs: p.wait()
        self.assertEqual(len(list((self.tmp / "logs").glob("*-same-*.log"))), 3)

    def test_old_uncited_logs_are_pruned_cited_ones_kept(self):
        run(["git", "init", "-q"], self.tmp)
        env = {k: v for k, v in os.environ.items() if k not in ("AGENT_LOG_DIR", "AGENT_LOG_KEEP_DAYS", "AGENT_LOG_REFS")}
        logs = self.tmp / ".agent-logs"; logs.mkdir()
        old = time.time() - 40 * 86400
        names = ["20250101-000000-cited-1.log", "20250101-000000-uncited-2.log", "20250101-000000-extra-3.log"]
        for n in names:
            (logs / n).write_text("x\n"); os.utime(logs / n, (old, old))
        (logs / "20250101-000000-recent-4.log").write_text("x\n")
        (self.tmp / "backlog" / "tasks").mkdir(parents=True)
        (self.tmp / "backlog" / "tasks" / "task-1.md").write_text("AC#1: E2 run.sh x PASS .agent-logs/" + names[0] + "\n")
        (self.tmp / "other.md").write_text(names[2] + "\n")
        r = run(["bash", str(SCRIPTS / "run.sh"), "check", "true"], self.tmp, {**env, "AGENT_LOG_REFS": str(self.tmp / "other.md")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((logs / names[0]).exists())
        self.assertFalse((logs / names[1]).exists())
        self.assertTrue((logs / names[2]).exists())
        self.assertTrue((logs / "20250101-000000-recent-4.log").exists())
        run(["bash", str(SCRIPTS / "run.sh"), "check", "true"], self.tmp, {**env, "AGENT_LOG_KEEP_DAYS": "0"})
        self.assertTrue((logs / names[2]).exists())  # 0 keeps everything, AGENT_LOG_REFS no longer set

    def test_summary_shows_result_counts_not_test_names(self):
        env = {**os.environ, "AGENT_LOG_DIR": str(self.tmp / "logs")}
        cases = {"node": "\u2714 failed run keeps issue open (1ms)\n\u2139 tests 196\n\u2139 pass 196\n\u2139 fail 0\n",
                 "pytest": "tests/test_a.py::test_failed_login PASSED\n=== 3 passed in 0.10s ===\n",
                 "unittest": "test_failed_case ... ok\nRan 5 tests in 0.001s\nOK\n",
                 "tap": "ok 1 - failed parse is reported\n# pass 4\n# fail 0\n",
                 "jest": "  \u2713 failed login is rejected (3 ms)\nTests:       3 passed, 3 total\n"}
        for name, out in cases.items():
            r = run(["bash", str(SCRIPTS / "run.sh"), name, "printf", "%b", out], self.tmp, env)
            summary = [l for l in r.stdout.splitlines() if l.startswith("summary:")]
            self.assertTrue(summary, (name, r.stdout))
            if name == "jest": self.assertIn("summary: Tests:       3 passed, 3 total", r.stdout)
            self.assertFalse(any("failed" in l and ("keeps" in l or "login" in l or "case" in l or "parse" in l or "rejected" in l) for l in summary), (name, summary))
        self.assertIn("summary: \u2139 pass 196", run(["bash", str(SCRIPTS / "run.sh"), "n", "printf", "%b", cases["node"]], self.tmp, env).stdout)

    def test_default_log_is_durable_ignored_and_cited(self):
        run(["git", "init", "-q"], self.tmp)
        env = {k: v for k, v in os.environ.items() if k != "AGENT_LOG_DIR"}
        r = run(["bash", str(SCRIPTS / "run.sh"), "chk", "false"], self.tmp, env)
        self.assertEqual(r.returncode, 1)
        ptr = re.search(r"^evidence: run.sh chk FAIL (\.agent-logs/\S+-chk-\d+\.log)$", r.stdout, re.M)
        self.assertTrue(ptr and (self.tmp / ptr.group(1)).is_file(), r.stdout)
        self.assertEqual(run(["git", "status", "--porcelain", "--ignored=no"], self.tmp).stdout, "")

    def test_outside_a_repo_falls_back_to_tmpdir(self):
        env = {k: v for k, v in os.environ.items() if k != "AGENT_LOG_DIR"}
        env.update(TMPDIR=str(self.tmp), GIT_CEILING_DIRECTORIES=str(self.tmp.parent))
        r = run(["bash", str(SCRIPTS / "run.sh"), "chk", "true"], self.tmp, env)
        self.assertIn("evidence: run.sh chk PASS %s/agent-logs/" % self.tmp, r.stdout)


class RejectStats(SandboxRepo):
    """reject-stats.py counts refusals of the commit hooks and the backlog CLI in transcripts, numbers only."""
    def transcript(self, *calls, name="s1.jsonl", ts="2026-12-24T10:00:00.000Z"):
        base = self.tmp / "home/.claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.repo.resolve()))
        base.mkdir(parents=True, exist_ok=True)
        with open(base / name, "a") as fh:
            for i, (cmd, out) in enumerate(calls):
                fh.write(json.dumps({"timestamp": ts, "message": {"content": [{"type": "tool_use", "id": f"{ts}{i}", "name": "Bash", "input": {"command": cmd}}]}}) + "\n")
                fh.write(json.dumps({"timestamp": ts, "message": {"content": [{"type": "tool_result", "tool_use_id": f"{ts}{i}", "content": out}]}}) + "\n")

    def stats(self, *args):
        r = run([sys.executable, str(SCRIPTS / "reject-stats.py"), *args], self.repo.resolve(), {**self.env, "HOME": str(self.tmp / "home")})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    CALLS = [
        ("git commit -m x", "Exit code 1\npre-commit: task set to Done without verify evidence (no PASS line)\n  secret-title.md"),
        ("git add . && git commit -m x", "pre-commit: backlog check failed:\n  TASK-1: Done with 2 unchecked box(es)\n  TASK-1: size-M/L/XL task Done without a 'Plan check:' line"),
        ("git commit -m bad", "commit-msg: first line must start with 'TASK-<n>: <summary>', got: secret-title"),
        ("git commit -m x", "pre-commit: possible secrets, refusing to commit:"),
        ("git commit -m x", "[main abc] TASK-1: fine\npre-commit: notice: 1 task(s) labeled 'waiting'"),
        ("backlog task edit 1 -s Done", "Unchecked acceptance criteria: 2. Check them"),
        ("backlog task create x --foo", "error: unknown option '--foo'"),
        ("cat scripts/githooks/pre-commit", "pre-commit: possible secrets, refusing to commit:"),
        ("git log && git commit -m x", '  echo "pre-commit: possible secrets, refusing to commit:" >&2'),
    ]

    def test_counts_per_kind_and_task_without_text(self):
        self.transcript(*self.CALLS)
        self.transcript(*self.CALLS, name="copy.jsonl")  # a resumed session repeats the same calls
        self.transcript(("git commit -m bad", "commit-msg: first line must start"), ts="2026-12-01T10:00:00.000Z")
        out = self.stats("2026-12-23", "--tasks", "2")
        self.assertIn("backlog CLI: 7, 3.5 per accepted task (6 commit commands, 2 backlog commands)", out)
        for line in ("no evidence line: 1, 0.50", "open boxes: 2, 1.00", "commit first line: 1,", "no Plan check: 1,", "other hook check: 1,", "backlog CLI error: 1,"):
            self.assertIn("  " + line, out)
        self.assertNotIn("secret-title", out)
        self.assertIn("backlog CLI: 1 (1 commit commands", self.stats("2026-11-30", "--until", "2026-12-23"))

    def test_only_real_calls_count(self):
        calls = runpy.run_path(str(SCRIPTS / "reject-stats.py"))["calls"]
        for cmd in ("git commit -m x", "git add -A && git commit -qm x", "git -C '/a b' -c user.name=x commit", "cd x\ngit commit -F - <<'E'\nTASK-1: x\nbacklog text\nE",
                    "GIT_X=1 git commit", 'bash -c "git commit -m x"', 'git commit -m "a\nbacklog b"', "if ! git commit -m x; then echo; fi"):
            self.assertEqual(calls(cmd), (True, False), cmd)
        for cmd in ("git log --grep commit; cat out.log", "git log -3 --format='%h commit %s'", "grep -rn 'git commit' logs; cat x.log", "git commit-tree x",
                    "cat <<E\ngit commit\nE", "cat scripts/check-backlog.sh"):
            self.assertEqual(calls(cmd), (False, False), cmd)
        for cmd in ("backlog task edit 1", "for i in 1 2; do backlog task edit $i -s Done; done", "FOO=1 backlog task list", "if ! backlog task edit 1; then :; fi",
                    "npx backlog task list", r"backlog task edit 1 --append-notes $'it\'s done; git commit abc'", "cd x && backlog task edit 1 --append-notes 'git commit; git commit'"):
            self.assertEqual(calls(cmd), (False, True), cmd)

    def test_long_commands_stay_fast(self):
        calls = runpy.run_path(str(SCRIPTS / "reject-stats.py"))["calls"]
        start = time.process_time()
        for cmd in ("git " + "--a=b " * 40 + "x", "git " + "-c " * 60 + "x", "\n" * 20000 + "x"): calls(cmd)
        self.assertLess(time.process_time() - start, 2)

    def test_refusals_of_the_cli_are_known(self):  # texts of Backlog.md 2.0.5
        kinds = runpy.run_path(str(SCRIPTS / "reject-stats.py"))["kinds"]
        for text in ("Acceptance criterion #7 not found. Available indexes: #1.", "Definition of Done item #9 not found.", "Invalid index: x.", "Invalid priority: z.",
                     "Dependencies not found in this project: 77.", "Task 99 not found.", "Something new.\nNo changes were applied.", "error: missing required argument 'title'"):
            self.assertEqual(kinds("backlog task edit 1", text), {"backlog CLI error"}, text)
        self.assertEqual(kinds("backlog task edit 1", "Unchecked acceptance criteria: 1.\nNo changes were applied."), {"open boxes"})
        self.assertEqual(kinds("backlog task edit 1", "Updated task TASK-1"), set())

    def test_silent_without_transcripts(self):
        self.assertEqual(self.stats("2026-12-23"), "")

    def test_retro_metrics_prints_the_numbers(self):
        self.task(1); self.commit("TASK-1 done")
        self.transcript(*self.CALLS)
        out = run(["bash", "scripts/retro-metrics.sh", "2000-01-01"], self.repo.resolve(), {**self.env, "HOME": str(self.tmp / "home")}).stdout
        self.assertIn("work turned back by commit hooks and backlog CLI: 7", out)

    def test_every_refusal_of_the_hooks_is_known(self):  # a reworded or new hook message must be added to reject-stats.py
        kinds = runpy.run_path(str(SCRIPTS / "reject-stats.py"))["kinds"]
        refusals = []
        for hook in ("pre-commit", "commit-msg"):
            refusals += re.findall(r'echo "(%s: [^"]*)' % hook, (SCRIPTS / "githooks" / hook).read_text())
        self.assertGreater(len(refusals), 8)
        self.assertEqual([m for m in refusals if not kinds("git commit", m)], [])


class ReviewLite(Sandbox):  # small-model review; a fake claude on PATH, no network
    TASK = ("---\nid: TASK-7\nstatus: In Progress\n---\n\n<!-- SECTION:DESCRIPTION:BEGIN -->\nIntent: synthetic intent\n<!-- SECTION:DESCRIPTION:END -->\n"
            "<!-- AC:BEGIN -->\n- [ ] #1 synthetic AC\n<!-- AC:END -->\n<!-- SECTION:NOTES:BEGIN -->\nprivate-note\n<!-- SECTION:NOTES:END -->\n")
    FINDING = {"file": "src/a.py", "line": 3, "claim": "off by one", "scenario": "n=0 -> -1", "severity": "high"}

    def setUp(self):
        super().setUp()
        self.repo, self.bin = self.tmp / "repo", self.tmp / "bin"
        self.bin.mkdir()
        self.put("backlog/tasks/task-7 - T.md", self.TASK)
        self.put("docs/agent/INVARIANTS.md", "- synthetic invariant\n")
        self.put("docs/agent/OPERATING_MODEL.md", "Typical review triggers include:\n\n- synthetic trigger\n\nrest\n")
        run(["git", "init", "-q", "-b", "main"], self.repo)
        self.commit("Initial commit")
        for tool in ("git", "python3"): (self.bin / tool).symlink_to(shutil.which(tool))
        fake = self.bin / "claude"
        fake.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
here = pathlib.Path({str(self.tmp)!r})
files = sorted(str(p.relative_to(".")) for p in pathlib.Path(".").rglob("*") if p.is_file())
(here / "call.json").write_text(json.dumps({{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "files": files, "cwd": os.getcwd()}}))
sys.stdout.write((here / "answer").read_text()); sys.stderr.write((here / "stderr").read_text())
sys.exit(int((here / "code").read_text()))
""")
        fake.chmod(0o755)
        self.answer([self.FINDING])

    def put(self, rel, text):
        p = self.repo / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)

    def lines(self, n, tag): return "".join(f"{tag}{i} = {i}\n" for i in range(n))

    def commit(self, subject):
        run(["git", "add", "-A"], self.repo); r = run(["git", "commit", "-q", "-m", subject], self.repo); self.assertEqual(r.returncode, 0, r.stderr)

    def config(self, **own): self.put("docs/agent/stem-config.json", json.dumps({"review_lite": own}))

    def answer(self, findings=None, code=0, raw=None, stderr="", **fields):
        out = {"type": "result", "is_error": bool(code), "total_cost_usd": 0.0123, "modelUsage": {"claude-haiku-9": {"outputTokens": 5}}}
        if findings is not None: out["result"] = "```json\n" + json.dumps({"findings": findings}) + "\n```"
        out.update(fields)
        (self.tmp / "answer").write_text(json.dumps({k: v for k, v in out.items() if v is not None}) if raw is None else raw)
        (self.tmp / "stderr").write_text(stderr); (self.tmp / "code").write_text(str(code))

    def tool(self, *args, env=None):
        return run([sys.executable, str(SCRIPTS / "review-lite.py"), *args], self.repo, {"PATH": str(self.bin), "STEM_TRON": "", **(env or {})})

    def review(self, **kw):
        r = self.tool("run", "TASK-7", **kw); self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout); return r.stdout

    def log(self): return [json.loads(x) for x in (self.repo / "docs/agent/review-lite.jsonl").read_text().splitlines()]

    def call(self): return json.loads((self.tmp / "call.json").read_text())

    def staged_code(self, n=20):
        self.put("src/a.py", self.lines(n, "a")); run(["git", "add", "-A"], self.repo)

    def test_default_filter_sends_code_only_and_the_model_sees_no_other_file(self):
        hidden = {"backlog/tool.py": "bl", "inputs/real.py": "inp", "src/data/rows.py": "dat", "secrets/x.py": "sec", "src/credentials.py": "cred", ".env.py": "env",
                  "docs/example.py": "doc", "test/fixtures/f.js": "fix", "scripts/run_stats.py": "stemowned", "notes.md": "md", "table.csv": "csv", "dump.sql": "sql",
                  "config.json": "json", "node_modules/x/i.js": "dep", "INPUTS2/Secrets/b.py": "upper", "Secret.PY": "usec"}
        for rel, tag in hidden.items(): self.put(rel, self.lines(30, tag))
        self.put("src/a.py", self.lines(12, "a")); self.put("scripts/local/t.py", self.lines(3, "loc"))
        self.commit("TASK-6, TASK-7: change")
        self.put("src/other.py", self.lines(30, "foreign")); self.commit("TASK-70: same leading digits")
        out = self.review(); call = self.call()
        self.assertEqual(self.log()[0]["code_lines"], 15)
        for text in ("a0 = 0", "loc0 = 0", "synthetic intent", "synthetic AC", "synthetic trigger", "synthetic invariant"): self.assertIn(text, call["stdin"])
        for tag in [*hidden.values(), "foreign", "private-note"]: self.assertNotIn(tag + ("0" if tag != "private-note" else ""), call["stdin"])
        self.assertEqual(call["files"], ["scripts/local/t.py", "src/a.py", "src/other.py"])
        self.assertNotIn(str(self.repo), call["cwd"]); self.assertFalse(os.path.exists(call["cwd"]), "temporary folder is removed")
        self.assertIn("left out by the path filter", out)

    def test_staged_change_counts_and_unstaged_does_not(self):
        self.staged_code(); self.put("src/b.py", self.lines(30, "unstaged"))
        self.review(); call = self.call()
        self.assertIn("a0 = 0", call["stdin"]); self.assertNotIn("unstaged", call["stdin"]); self.assertEqual(call["files"], ["src/a.py"])

    def test_link_and_pattern_name_reach_no_left_out_file(self):
        self.put("inputs/real.py", self.lines(30, "inp")); (self.repo / "src").mkdir(); (self.repo / "src/link.py").symlink_to("../inputs/real.py")
        self.put("i*/real.py", self.lines(20, "star")); self.commit("TASK-7: odd names")
        self.review(); call = self.call()
        self.assertIn("star0", call["stdin"]); self.assertNotIn("inp0", call["stdin"]); self.assertEqual(call["files"], ["i*/real.py"])

    def test_project_paths(self):
        self.config(code_paths=["app/", "src/data/"], deny_paths=["app/export*", "app/client", "//app/./kunde//", "app/[id]/*", "**/deep", "brain", "/top"], extensions=[".html"], min_lines=1)
        for rel in ("app/m.py", "app/p.html", "app/exports-old/e.py", "app/client/c.py", "app/KUNDE/k.py", "app/[id]/r.py", "app/x/deep/y.py", "app/x/brain/b.py", "app/top/t.py", "app/inputs/i.py", "app/.env.py", "src/data/d.py", "src/z.py", "application/n.py"):
            self.put(rel, self.lines(2, re.sub(r"\W", "_", rel)))
        self.commit("TASK-7: x"); self.review()
        self.assertEqual(self.call()["files"], ["app/m.py", "app/p.html", "app/top/t.py", "src/data/d.py"])

    def test_pattern_entry_allows_the_data_folder_it_names(self):
        self.config(code_paths=["src/config/*.py"], min_lines=1); self.put("src/config/a.py", "x = 1\n"); self.put("src/config/sub/b.py", "x = 1\n")
        self.commit("TASK-7: x"); self.review(); self.assertEqual(self.call()["files"], ["src/config/a.py"])

    def test_renamed_and_huge_files(self):
        self.put("inputs/real.py", self.lines(20, "a")); self.commit("Initial commit"); run(["git", "mv", "inputs/real.py", "moved.py"], self.repo)
        self.put("zbig.py", "#" * 500000); run(["git", "add", "zbig.py"], self.repo)
        self.review(); call = self.call(); self.assertIn("+a0 = 0", call["stdin"]); self.assertNotIn("inputs/", call["stdin"].split("## Diff")[1]); self.assertEqual(call["files"], ["moved.py"])

    def test_skip_text_names_the_real_reason(self):
        self.put("n.md", "x\n"); (self.repo / "u.cs").write_bytes("class A {}\n".encode("utf-16")); run(["git", "add", "-A"], self.repo)
        out = self.review(); self.assertNotIn("stage the change first", out); self.assertIn("not readable as text, not reviewed: 1 code file(s), e.g. u.cs", out)
        self.config(min_lines=0); self.assertIn("SKIPPED", self.review())

    def test_open_conflict_is_no_clean_result(self):
        self.put("src/a.py", "x = 0\n"); self.commit("Initial commit"); run(["git", "checkout", "-qb", "b"], self.repo); self.put("src/a.py", "x = 1\n"); self.commit("TASK-7: b")
        run(["git", "checkout", "-q", "main"], self.repo); self.put("src/a.py", "x = 2\n"); self.commit("TASK-7: c"); run(["git", "merge", "b"], self.repo)
        self.put("src/n.py", self.lines(20, "n")); run(["git", "add", "src/n.py"], self.repo)
        self.assertIn("SKIPPED, a merge conflict is open", self.review()); self.assertFalse((self.tmp / "call.json").exists())

    def test_odd_characters_and_unwritable_log_lose_no_result(self):
        self.staged_code()
        self.answer(raw='{"result": "sorry \\ud83d no list", "total_cost_usd": 0.02}'); self.review()
        self.assertEqual((self.log()[-1]["cause"], self.log()[-1]["cost_usd"]), ("bad-answer", 0.02))
        self.answer([{**self.FINDING, "claim": "a \ud83d \u2192 b"}]); self.assertIn("1 finding(s)", self.review(env={"PYTHONIOENCODING": "latin-1"}))
        self.assertEqual([e["status"] for e in self.log()], ["error", "ran"])
        log = self.repo / "docs/agent/review-lite.jsonl"; log.unlink(); log.mkdir()
        out = self.review(); self.assertIn("1 finding(s)", out); self.assertIn("result not recorded", out); self.assertNotIn("FAILED", out)

    def test_torn_last_log_line_costs_one_entry(self):
        self.staged_code(); (self.repo / "docs/agent/review-lite.jsonl").write_text('{"task": "TA'); self.review()
        self.assertIn("0 of 1 (0 %)", self.tool("report").stdout)

    def test_unclear_settings_stop_the_review(self):
        self.staged_code()
        for own in ({"deny_path": ["x/"]}, {"deny_paths": "x/"}, {"deny_paths": [""]}, {"code_paths": ["./"]}, {"deny_paths": ["../x"]}, {"enabled": "no"}, {"min_lines": True}):
            self.config(**own); self.assertIn("cause: config", self.review(), own)
        self.put("docs/agent/stem-config.json", "{broken"); self.assertIn("cause: config", self.review())
        self.assertFalse((self.tmp / "call.json").exists())

    def test_small_change_switch_off_and_tron_skip_visibly(self):
        self.assertIn("stage the change first", self.review())
        self.staged_code(14); self.assertRegex(self.review(), r"SKIPPED, 14 changed code lines, limit 15")
        self.staged_code(15); self.assertIn("SKIPPED", self.review(env={"STEM_TRON": "1"}))
        self.assertEqual([e["reason"] for e in self.log()], ["small", "small", "tron"])
        self.config(enabled=False); self.assertIn("SKIPPED, switched off", self.review())
        self.assertFalse((self.tmp / "call.json").exists())

    def test_without_claude_the_review_is_skipped_visibly(self):
        (self.bin / "claude").unlink(); self.staged_code()
        self.assertIn("SKIPPED, the claude command is not installed", self.review())
        self.assertEqual((self.log()[0]["status"], self.log()[0]["reason"], self.log()[0]["cost_usd"]), ("skipped", "no-claude", None))

    def test_call_is_read_only_and_confined(self):
        self.staged_code(); self.review(); argv = self.call()["argv"]
        self.assertEqual(argv[argv.index("--allowedTools") + 1:], ["Read(./**)", "Glob", "Grep"])
        for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence"): self.assertIn(flag, argv)
        for flag, value in {"--tools": "Read,Glob,Grep", "--permission-mode": "dontAsk", "--model": "haiku", "--max-budget-usd": "0.5", "--max-turns": "12"}.items():
            self.assertEqual(argv[argv.index(flag) + 1], value)

    def test_log_has_no_content_and_findings_stay_local(self):
        self.staged_code(); out = self.review()
        self.assertIn("#1 [high] src/a.py:3: off by one", out); self.assertIn("Check each one against the code yourself", out)
        e = self.log()[0]
        self.assertEqual(set(e), {"task", "ts", "status", "code_lines", "model", "cost_usd", "seconds", "findings"})
        self.assertEqual((e["status"], e["model"], e["cost_usd"], e["findings"]), ("ran", "claude-haiku-9", 0.0123, 1))
        self.assertNotIn("off by one", (self.repo / "docs/agent/review-lite.jsonl").read_text())
        self.assertEqual(json.loads((self.repo / ".agent-logs/review-lite/TASK-7.json").read_text())["findings"][0]["claim"], "off by one")

    def test_long_diff_says_that_it_was_cut(self):
        self.put("src/a.py", "x = 1  # " + "y" * 90 + "\n"); self.put("src/b.py", ("z = '" + "z" * 90 + "'\n") * 900); self.commit("TASK-7: x")
        self.assertIn("the rest was not reviewed", self.review()); self.assertTrue(self.log()[0]["cut"])

    def test_failure_cause_is_logged_without_content(self):
        cases = [("limit", dict(code=1, subtype="success", result="You've hit your weekly limit, resets 6am; a0 = 0")),
                 ("login", dict(code=1, subtype="success", result="Failed to authenticate: this login reached its time limit and cannot be renewed. a0 = 0")),
                 ("overloaded", dict(code=1, api_error_status=529, result="a0 = 0")), ("max-turns", dict(code=1, subtype="error_max_turns")),
                 ("budget", dict(code=1, subtype="error_max_budget_usd")), ("claude-too-old", dict(code=1, raw="", stderr="error: unknown option '--restricted'")),
                 ("network", dict(code=1, raw="", stderr="getaddrinfo ENOTFOUND")), ("unknown", dict(code=3, raw="", stderr="a0 = 0")),
                 ("bad-answer", dict(result="no list, a0 = 0")), ("bad-answer", dict(result='{"findings": 3}'))]
        self.staged_code()
        for cause, kw in cases:
            self.answer(**kw); out = self.review(); e = self.log()[-1]
            self.assertIn(f"FAILED, no review took place (cause: {cause})", out); self.assertEqual((e["status"], e["cause"]), ("error", cause))
            self.assertNotIn("a0 = 0", json.dumps(e))
        self.assertIn('{"findings": 3}', (self.repo / ".agent-logs/review-lite/TASK-7.error.txt").read_text())

    def test_unmeasured_cost_differs_from_zero(self):
        self.staged_code()
        self.answer(code=1, raw="", stderr="x"); self.review(); self.assertIsNone(self.log()[-1]["cost_usd"])
        self.answer(code=1, result="x", total_cost_usd=0); self.review(); self.assertEqual(self.log()[-1]["cost_usd"], 0)
        self.assertIn("cost 0 USD in total", self.tool("report").stdout); self.assertIn("cost unknown for 1 run(s)", self.tool("report").stdout)

    def test_verdicts_and_report(self):
        self.assertEqual(self.tool("report").stdout, "")
        self.staged_code(); self.review()
        self.assertEqual(self.tool("verdict", "TASK-7#1", "accepted", "abc123").returncode, 0)
        for bad in (("TASK-7#2", "accepted"), ("TASK-7#0", "accepted"), ("TASK-7#1", "maybe"), ("TASK-8#1", "accepted")): self.assertNotEqual(self.tool("verdict", *bad).returncode, 0)
        old = [{"task": "TASK-1", "ts": "2026-12-01T00:00:00Z", "status": "error", "cost_usd": 0.0}, {"task": "TASK-2", "ts": "2026-12-01T00:00:00Z", "status": "skipped"}]
        with open(self.repo / "docs/agent/review-lite.jsonl", "a") as f: f.write("<<<<<<< torn\n" + "".join(json.dumps(e) + "\n" for e in old))
        out = self.tool("report").stdout
        for text in ("accepted finding 1 of 1 (100 %)", "judged findings 1 of 1", "failed runs 1 of 2 (50 %): not recorded 1", "skipped 1: small 1", "median 0.012 USD", "cost unknown for 1 run"): self.assertIn(text, out)
        self.assertIn("failed runs 0 of 1", self.tool("report", "2026-12-02 00:00").stdout)

    def test_new_review_starts_with_open_verdicts(self):
        self.staged_code(); self.review(); self.tool("verdict", "TASK-7#1", "accepted")
        rows = self.log(); rows.append({**rows[0], "ts": "2099-01-01T00:00:00Z"}); write_jsonl(self.repo / "docs/agent/review-lite.jsonl", rows)
        self.assertIn("accepted finding 1 of 2 (50 %)", self.tool("report").stdout); self.assertIn("without verdict 1", self.tool("report").stdout)

    def test_retro_metrics_shows_the_report(self):
        shutil.copytree(SCRIPTS, self.repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        write_jsonl(self.repo / "docs/agent/review-lite.jsonl", [{"task": "TASK-7", "ts": now, "status": "error", "cause": "limit", "cost_usd": None}
                                                                 for now in (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "2020-01-01T00:00:00Z")])
        out = run(["bash", "scripts/retro-metrics.sh"], self.repo).stdout
        self.assertIn("small-model review (review-lite, R-REVIEW)", out); self.assertIn("failed runs 1 of 1 (100 %): limit 1", out)

    def test_outside_git_and_bad_task_id(self):
        r = run([sys.executable, str(SCRIPTS / "review-lite.py"), "run", "TASK-7"], self.tmp); self.assertEqual(r.returncode, 0); self.assertIn("SKIPPED", r.stdout)
        self.assertNotEqual(self.tool("run", "7; rm").returncode, 0)


class RunTimes(Sandbox):
    """run.sh records each run in runs.tsv; run_stats.py prints RUN TIME hints and the cost per label."""
    def history(self, *walls, label="t", status="PASS", start=1_790_000_000):
        path = self.tmp / "runs.tsv"
        with open(path, "a") as fh:
            for i, w in enumerate(walls):
                fh.write(f"{start + i}\t{label}\t{status}\t0\t{w}\t1.0\tx.log\n")
        return path

    def notice(self, *log):
        r = run([sys.executable, str(SCRIPTS / "run_stats.py"), "notice", str(self.tmp / "runs.tsv"), *log], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_run_sh_records_label_result_wall_and_cpu(self):
        env = {"AGENT_LOG_DIR": str(self.tmp / "logs")}
        r = run(["bash", str(SCRIPTS / "run.sh"), "my tests", "bash", "-c", "exit 3"], self.tmp, env)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("RUN TIME", r.stdout)
        f = (self.tmp / "logs/runs.tsv").read_text().rstrip("\n").split("\t")
        self.assertEqual(f[1:4], ["my_tests", "FAIL", "3"])
        self.assertGreaterEqual(float(f[4]), 0); self.assertGreaterEqual(float(f[5]), 0)
        self.assertTrue((self.tmp / "logs" / f[6]).is_file())

    def test_far_slower_run_gets_a_hint_and_normal_runs_do_not(self):
        self.history(*[70] * 10, 90)
        self.assertEqual(self.notice(), "")
        self.history(1300, status="FAIL")  # a hang usually ends as a failure
        self.assertIn("RUN TIME: t took 1300s, normal is 70s", self.notice())
        self.assertIn("\tNOTICE\tslow\t", (self.tmp / "runs.tsv").read_text())

    def test_parallel_runs_are_judged_by_their_own_log(self):
        self.history(*[70] * 10, label="a"); self.history(*[70] * 10, label="b")
        with open(self.tmp / "runs.tsv", "a") as fh:
            fh.write("1790000100\ta\tFAIL\t1\t1300\t1.0\ta.log\n1790000100\tb\tPASS\t0\t70\t1.0\tb.log\n")
        self.assertIn("RUN TIME: a took 1300s", self.notice("a.log"))
        self.assertEqual(self.notice("b.log"), "")
        self.assertEqual(self.notice("missing.log"), "")

    def test_killed_wrapper_is_recorded_at_once(self):
        logs = self.tmp / "logs"
        p = subprocess.Popen(["bash", str(SCRIPTS / "run.sh"), "hang", "sleep", "20"], cwd=self.tmp, env={**os.environ, "AGENT_LOG_DIR": str(logs)},
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            for _ in range(100):
                if list(logs.glob("*.log.time")): break
                time.sleep(0.05)
            time.sleep(0.2); p.terminate()
            self.assertNotEqual(p.wait(timeout=10), 0)
        finally:
            try: os.killpg(p.pid, 9)  # the orphaned sleep
            except ProcessLookupError: pass
        f = (logs / "runs.tsv").read_text().splitlines()
        self.assertEqual([x.split("\t")[1:4] for x in f], [["hang", "FAIL", "143"]])
        self.assertEqual(list(logs.glob("*.log.time")), [])

    def test_too_little_history_stays_silent(self):
        self.history(10, 10, 10, 900)
        self.assertEqual(self.notice(), "")

    def test_grown_label_gets_one_hint_per_30_days(self):
        self.history(*[11] * 30, *[44] * 10)
        self.assertIn("RUN TIME: t now takes 44s, earlier 11s", self.notice())
        self.history(44, start=1_790_100_000)
        self.assertEqual(self.notice(), "")
        self.history(44, start=1_790_000_000 + 31 * 86400)
        self.assertIn("now takes 44s", self.notice())

    def test_report_shows_cost_per_label(self):
        self.history(10, 20, 30, label="unit")
        self.history(*[70] * 10, 1300, label="e2e")
        self.notice()
        r = run([sys.executable, str(SCRIPTS / "run_stats.py"), "report", str(self.tmp / "runs.tsv")], self.tmp)
        self.assertIn("(14 runs, 34 min", r.stdout)
        self.assertIn("run time notices: 1 slow, 0 grown", r.stdout)
        self.assertIn("e2e: 11 runs, 33.3 min, median 70s, outliers 1 (longest 1300s)", r.stdout)
        self.assertIn("unit: 3 runs, 1.0 min, median 20s, outliers 0", r.stdout)


class RetroTopicsBase(Sandbox):
    """A project with a small topic catalog."""
    def setUp(self):
        super().setUp()
        run(["git", "init", "-q", "-b", "main"], self.tmp)
        (self.tmp / "docs/agent").mkdir(parents=True)
        (self.tmp / "backlog/tasks").mkdir(parents=True)
        self.topics = [
            {"id": "once-a", "kind": "once", "title": "Once A", "ask": "qa"},
            {"id": "rep-b", "kind": "repeatable", "title": "Rep B", "ask": "qb"},
            {"id": "rep-c", "kind": "repeatable", "title": "Rep C", "ask": "qc"},
            {"id": "wip", "kind": "repeatable", "title": "WIP", "ask": "qw", "signal": {"type": "status_count", "status": "In Progress", "min": 2}},
            {"id": "due12", "kind": "once", "title": "Due", "ask": "qd", "trigger": {"type": "done_total", "min": 3}},
        ]

    def catalog(self, topics=None, local=None, cooldown=1):
        topics = [dict({"cooldown_retros": cooldown} if cooldown is not None else {}, **t) for t in topics or self.topics]  # tests rotate fast unless they test the default
        (self.tmp / "docs/agent/retro-topics.json").write_text(json.dumps({"topics": topics}))
        if local is not None:
            (self.tmp / "docs/agent/retro-topics.local.json").write_text(json.dumps({"topics": local}))

    def task(self, n, status, updated="2026-10-20 10:00", labels=()):
        lab = "labels:\n" + "".join(f"  - {x}\n" for x in labels) if labels else ""
        (self.tmp / f"backlog/tasks/task-{n} - x.md").write_text(f"---\nid: TASK-{n}\ntitle: x\nstatus: {status}\nupdated_date: '{updated}'\n{lab}---\n")

    def topics_of(self, *args, **kw):
        r = run([sys.executable, str(SCRIPTS / "retro-topics.py"), "--root", str(self.tmp), "--now", kw.get("now", "2026-10-30"), *args], self.tmp)
        return r, re.findall(r"^TOPIC (\S+) \[(\S+)\]", r.stdout, re.M)

    def state(self):
        return json.loads((self.tmp / "docs/agent/retro-topics-state.json").read_text())


class RetroTopics(RetroTopicsBase):
    """scripts/retro-topics.py: selection order, rotation, resumability, local overrides, bad input."""
    def test_run_time_signals_need_measurements(self):  # run_stats.py record
        self.catalog([{"id": "m", "kind": "repeatable", "title": "M", "ask": "q", "signal": {"type": "run_minutes", "days": 14, "min": 240}},
                      {"id": "n", "kind": "repeatable", "title": "N", "ask": "q", "signal": {"type": "run_notices", "days": 14, "min": 2}}], cooldown=None)
        self.assertEqual([g for g in self.topics_of("--dry-run")[1] if g[1] == "signal"], [])  # no record
        (self.tmp / ".agent-logs").mkdir()
        at = int(time.mktime((2026, 10, 25, 12, 0, 0, 0, 0, -1)))
        old = at - 30 * 86400
        rows = [f"{at}\tt\tPASS\t0\t15000.0\t1.0\tx.log", f"{old}\tt\tNOTICE\tslow\t900.0\t70.0\tx.log",
                f"{at}\tt\tNOTICE\tslow\t900.0\t70.0\tx.log"]
        (self.tmp / ".agent-logs/runs.tsv").write_text("\n".join(rows) + "\n")
        r, got = self.topics_of("--dry-run")
        self.assertIn(("m", "signal"), got)
        self.assertNotIn(("n", "signal"), got)  # one notice in the window, the old one does not count
        with open(self.tmp / ".agent-logs/runs.tsv", "a") as fh: fh.write(rows[-1] + "\n")
        r, got = self.topics_of("--dry-run")
        self.assertIn(("n", "signal"), got)
        self.assertIn("2 RUN TIME notices (t; threshold 2)", r.stdout)

    def test_waiting_label_is_not_counted_as_in_progress(self):
        self.catalog([t for t in self.topics if t["id"] == "wip"], cooldown=None)
        for n in (1, 2, 3): self.task(n, "In Progress", labels=["size-S", "waiting"])
        self.task(4, "In Progress", labels=["size-S"])
        self.assertNotIn(("wip", "signal"), self.topics_of("--dry-run")[1])  # 1 unlabelled task, threshold is more than 2
        for n in (5, 6): self.task(n, "In Progress")
        r, got = self.topics_of("--retro", "r2")
        self.assertIn(("wip", "signal"), got)
        self.assertIn("3 tasks 'In Progress' without label waiting", r.stdout)

    def test_signal_and_due_come_first_then_fill_once(self):
        self.catalog()
        for n in (1, 2, 3): self.task(n, "Done")
        for n in (4, 5, 6): self.task(n, "In Progress")
        r, got = self.topics_of()
        self.assertEqual(got, [("due12", "due"), ("wip", "signal")])  # two forced topics, already at the fill target
        self.assertIn("3 Done tasks in total", r.stdout)
        self.assertIn("3 tasks 'In Progress'", r.stdout)

    def test_cap_keeps_the_strongest_and_holds_back_the_rest(self):
        self.catalog(self.topics + [{"id": "wip-low", "kind": "repeatable", "title": "WIP low", "ask": "q", "signal": {"type": "status_count", "status": "In Progress", "min": 1}}])
        for n in (1, 2, 3): self.task(n, "Done")
        for n in (4, 5, 6): self.task(n, "In Progress")
        r, got = self.topics_of("--retro", "r1")
        self.assertEqual(got, [("due12", "due"), ("wip-low", "signal")])  # due first, then the stronger signal (3/1 > 3/2)
        self.assertIn("held back by the cap of 2 (ranked first next retro): wip", r.stdout)
        self.assertEqual(self.state()["runs"][0]["topics"], ["due12", "wip-low"])
        self.assertEqual(self.topics_of("--retro", "r2", now="2026-10-31")[1][0], ("wip", "signal"))  # held-back topic returns

    def test_once_is_given_once_and_repeatable_waits_for_all_once(self):
        self.catalog([t for t in self.topics if t["id"] in ("once-a", "rep-b", "rep-c")])
        _, got = self.topics_of("--retro", "r1")
        self.assertEqual(got, [("once-a", "once")])  # repeatable topics wait while a once topic was not yet given
        _, got = self.topics_of("--retro", "r2", now="2026-10-31")
        self.assertEqual(got, [("rep-b", "rotation"), ("rep-c", "rotation")])
        _, got = self.topics_of("--retro", "r3", now="2026-11-01")
        self.assertNotIn("once-a", [g[0] for g in got])  # never again
        self.assertEqual(len(self.state()["runs"]), 3)

    def test_rotation_prefers_longest_ago(self):
        self.catalog([t for t in self.topics if t["id"] in ("rep-b", "rep-c")])
        self.topics_of("--retro", "r1", "--fill", "1")
        _, got = self.topics_of("--retro", "r2", "--fill", "1", now="2026-10-31")
        self.assertEqual(got, [("rep-c", "rotation")])  # rep-b ran first, so rep-c is next
        _, got = self.topics_of("--retro", "r3", "--fill", "1", now="2026-11-01")
        self.assertEqual(got, [("rep-b", "rotation")])

    def test_same_retro_label_repeats_the_answer(self):
        self.catalog()
        _, first = self.topics_of("--retro", "r1")
        r, again = self.topics_of("--retro", "r1")
        self.assertEqual([g[0] for g in first], [g[0] for g in again])
        self.assertIn("already given", r.stdout)
        self.assertEqual(len(self.state()["runs"]), 1)

    def test_dry_run_records_nothing(self):
        self.catalog()
        self.topics_of("--dry-run")
        self.assertFalse((self.tmp / "docs/agent/retro-topics-state.json").exists())

    def test_signal_not_repeated_in_consecutive_retros(self):
        self.catalog([t for t in self.topics if t["id"] == "wip"], cooldown=None)
        for n in (4, 5, 6): self.task(n, "In Progress")
        self.assertEqual(self.topics_of("--retro", "r1")[1], [("wip", "signal")])
        for i in (2, 3, 4):  # default cooldown: three retros
            self.assertEqual(self.topics_of("--retro", f"r{i}", now=f"2026-11-0{i}")[1], [], f"r{i}")
        self.assertEqual(self.topics_of("--retro", "r5", now="2026-11-05")[1], [("wip", "signal")])

    def test_below_threshold_gives_no_signal(self):
        self.catalog([t for t in self.topics if t["id"] == "wip"])
        self.task(4, "In Progress"); self.task(5, "In Progress")  # exactly the threshold: not "more than"
        r, got = self.topics_of()
        self.assertEqual(got, [("wip", "rotation")])  # only as rotation filler
        self.assertIn("rotation", r.stdout)

    def test_shipped_catalog_has_ac_profile_once_topic(self):
        t = {x["id"]: x for x in json.loads((ROOT / "docs/agent/retro-topics.json").read_text())["topics"]}["ac-profile"]
        self.assertEqual((t["kind"], t["trigger"]["type"]), ("once", "done_total"))
        self.assertTrue((ROOT / "docs/agent/AC_PROFILES.md").exists())

    def test_local_catalog_adds_replaces_and_disables(self):
        self.catalog(local=[{"id": "rep-b", "disabled": True},
                            {"id": "wip", "kind": "repeatable", "title": "WIP local", "ask": "q", "signal": {"type": "status_count", "status": "In Progress", "min": 0}},
                            {"id": "mine", "kind": "once", "title": "Mine", "ask": "q", "trigger": {"type": "done_total", "min": 1}}])
        self.task(1, "Done"); self.task(2, "In Progress")
        r, got = self.topics_of("--fill", "0")
        self.assertEqual({g[0] for g in got}, {"due12", "mine", "wip"} - {"due12"})
        self.assertIn("WIP local", r.stdout)
        self.assertNotIn("rep-b", r.stdout)

    def test_done_since_commit_trigger(self):
        self.catalog([{"id": "audit", "kind": "once", "title": "Audit", "ask": "q", "trigger": {"type": "done_since_commit", "commit": "HEAD", "min": 2}}])
        (self.tmp / "f").write_text("x"); run(["git", "add", "."], self.tmp)
        run(["git", "commit", "-qm", "base"], self.tmp, {"GIT_COMMITTER_DATE": "2026-10-10T10:00:00", "GIT_AUTHOR_DATE": "2026-10-10T10:00:00"})
        self.task(1, "Done", "2026-10-09 10:00")  # before the commit: not counted
        self.task(2, "Done", "2026-10-12 10:00")
        self.assertEqual(self.topics_of("--dry-run")[1], [])
        self.task(3, "Done", "2026-10-13 10:00")
        self.assertEqual(self.topics_of("--dry-run")[1], [("audit", "due")])

    def test_file_pct_and_growth_signals(self):
        (self.tmp / "AGENTS.md").write_text("x" * 95)
        self.catalog([{"id": "dup", "kind": "repeatable", "title": "Dup", "ask": "q", "signal": {"type": "file_pct", "path": "AGENTS.md", "limit_bytes": 100, "min_pct": 90}},
                      {"id": "grow", "kind": "repeatable", "title": "Grow", "ask": "q", "signal": {"type": "files_growth", "paths": ["AGENTS.md"], "min_pct": 20}}])
        r, got = self.topics_of("--retro", "r1", "--fill", "0")
        self.assertEqual(got, [("dup", "signal")])  # growth has no earlier record, so no signal
        (self.tmp / "AGENTS.md").write_text("x" * 130)
        self.state_sizes = self.topics_of("--retro", "r2", "--fill", "2", now="2026-10-31")  # records sizes of rotation picks
        self.assertEqual(self.state()["sizes"].get("grow", {}).get("AGENTS.md"), 130)
        (self.tmp / "AGENTS.md").write_text("x" * 200)
        self.topics_of("--retro", "r3", "--fill", "0", now="2026-11-01")  # cooldown retro: grow was given in r2
        _, got = self.topics_of("--retro", "r4", "--fill", "0", now="2026-11-02")
        self.assertIn(("grow", "signal"), got)

    def test_bad_catalog_and_state_fail_with_exit_2(self):
        r, _ = self.topics_of()
        self.assertEqual((r.returncode, "catalog missing" in r.stderr), (2, True))
        self.catalog([{"id": "x", "kind": "sometimes", "title": "t", "ask": "q"}])
        self.assertIn("kind must be", self.topics_of()[0].stderr)
        self.catalog([{"id": "x", "kind": "once", "title": "t", "ask": "q", "signal": {"type": "nope"}}])
        self.assertIn("unknown signal type", self.topics_of()[0].stderr)
        self.catalog()
        (self.tmp / "docs/agent/retro-topics-state.json").write_text("{broken")
        r = self.topics_of()[0]
        self.assertEqual((r.returncode, "not valid JSON" in r.stderr), (2, True))

    def test_days_signal_needs_a_first_run_and_finished_milestones_are_not_starved(self):
        self.catalog([{"id": "d", "kind": "repeatable", "title": "D", "ask": "q", "signal": {"type": "days_since_topic", "min": 5}},
                      {"id": "vis", "kind": "repeatable", "title": "V", "ask": "q", "signal": {"type": "vision", "max_age_days": 9999}}])
        (self.tmp / "backlog/docs").mkdir(); (self.tmp / "backlog/docs/doc-1 - Vision.md").write_text("v")
        (self.tmp / "backlog/milestones").mkdir()
        (self.tmp / "backlog/milestones/m-0.md").write_text("---\nid: m-0\n---\n")
        (self.tmp / "backlog/milestones/m-1.md").write_text("---\nid: m-1\n---\n")
        for n, st, ms in ((1, "Done", "m-0"), (2, "In Progress", "m-1")):
            (self.tmp / f"backlog/tasks/task-{n} - x.md").write_text(f"---\nid: TASK-{n}\nstatus: {st}\nmilestone: {ms}\nupdated_date: '2026-10-01 10:00'\n---\n")
        run(["git", "add", "."], self.tmp); run(["git", "commit", "-qm", "v"], self.tmp)
        r, got = self.topics_of("--retro", "r1", "--fill", "0")
        self.assertEqual(got, [("vis", "signal")])  # d has no clock yet; only m-1 lacks To Do tasks
        self.assertIn("m-1", r.stdout); self.assertNotIn("m-0", r.stdout)
        _, got = self.topics_of("--retro", "r2", "--fill", "0", now="2026-10-31")
        self.assertEqual(got, [])
        _, got = self.topics_of("--retro", "r3", "--fill", "2", now="2026-11-01")
        self.assertEqual(got, [("vis", "signal"), ("d", "rotation")])  # signal first, then the never-given topic by rotation

    def test_rotating_open_question_is_an_extra_slot_and_rotates(self):
        rot = [{"id": f"q{i}", "kind": "rotating", "title": f"Q{i}", "ask": f"ask{i}"} for i in (1, 2)]
        self.catalog([t for t in self.topics if t["id"] in ("once-a", "rep-b")] + rot)
        _, got = self.topics_of("--retro", "r1", "--fill", "2")
        self.assertEqual(got, [("once-a", "once"), ("q1", "open-question")])  # extra slot on top of the fills (repeatables wait until no once topic is left)
        _, got = self.topics_of("--retro", "r2", "--fill", "0", "--max", "0", now="2026-10-31")
        self.assertEqual(got, [("q2", "open-question")])  # not capped; the one given longest ago (never) comes next
        _, got = self.topics_of("--retro", "r3", "--fill", "0", now="2026-11-01")
        self.assertEqual(got, [("q1", "open-question")])  # wraps around
        _, again = self.topics_of("--retro", "r3", "--fill", "0", now="2026-11-02")
        self.assertEqual(again, [("q1", "given-before")])  # resumable

    def test_min_retro_gates_a_topic_until_that_retro(self):
        self.catalog([{"id": "late", "kind": "repeatable", "title": "Late", "ask": "q", "min_retro": 3},
                      {"id": "rep-b", "kind": "repeatable", "title": "Rep B", "ask": "qb"}], cooldown=None)
        for n, label in ((1, "r1"), (2, "r2")):
            _, got = self.topics_of("--retro", label, "--fill", "1", now=f"2026-10-{20 + n}")
            self.assertNotIn("late", [i for i, _ in got])  # retros 1 and 2: gated
        _, got = self.topics_of("--retro", "r3", "--fill", "2", now="2026-10-25")
        self.assertIn(("late", "rotation"), got)  # retro 3: offered (never given, so first by rotation)

    def test_min_retro_must_be_an_integer(self):
        self.catalog([{"id": "bad", "kind": "once", "title": "B", "ask": "q", "min_retro": "3"}])
        r, _ = self.topics_of("--dry-run")
        self.assertEqual(r.returncode, 2)

    def test_shipped_catalog_is_valid_and_has_reasons(self):
        shutil.copy(ROOT / "docs/agent/retro-topics.json", self.tmp / "docs/agent/retro-topics.json")
        r, got = self.topics_of("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads((ROOT / "docs/agent/retro-topics.json").read_text())["topics"]
        self.assertGreaterEqual(len(data), 10)
        by = {t["id"]: t for t in data}
        self.assertEqual(by["test-methodology"]["min_retro"], 3)
        self.assertGreaterEqual(len([t for t in data if t["kind"] == "rotating"]), 6)
        self.assertTrue(all(t.get("why") for t in data), "every threshold needs a documented reason")


class CodeSignals(RetroTopicsBase):
    """scripts/code_facts.py and the linter and documentation topics: what counts as own code, when they fire, facts, refusals, fairness."""
    LINT = {"id": "lint", "kind": "repeatable", "signal_only": True, "title": "L", "ask": "q", "signal": {"type": "unlinted_code", "min": 3}}
    DOCS = {"id": "docs", "kind": "repeatable", "signal_only": True, "title": "D", "ask": "q",
            "signal": [{"type": "no_module_map", "min_files": 3}, {"type": "map_drift", "min": 2}, {"type": "readme_age", "min_days": 60, "min_commits": 2}]}

    def files(self, *paths, text="x = 1\n", date="2026-10-01"):
        for f in paths:
            (self.tmp / f).parent.mkdir(parents=True, exist_ok=True)
            (self.tmp / f).write_text(text)
        run(["git", "add", "-A"], self.tmp)
        r = run(["git", "commit", "-qm", "c"], self.tmp, {"GIT_COMMITTER_DATE": f"{date}T12:00:00", "GIT_AUTHOR_DATE": f"{date}T12:00:00"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def facts(self):
        r = run([sys.executable, str(SCRIPTS / "code_facts.py"), "--root", str(self.tmp)], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def fired(self, *args, **kw):
        r, got = self.topics_of("--dry-run", "--fill", "2", *args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout, [i for i, _ in got]

    def test_stem_script_names_are_complete(self):
        sys.path.insert(0, str(SCRIPTS))
        try: import code_facts
        finally: sys.path.pop(0)
        shipped = {f.relative_to(SCRIPTS).as_posix() for f in SCRIPTS.iterdir() if f.is_file()}
        self.assertEqual(shipped - code_facts.STEM_SCRIPTS, set(), "add new STEM scripts to STEM_SCRIPTS in scripts/code_facts.py")

    def test_foreign_generated_and_stem_files_do_not_count(self):
        self.files("src/a.py", "scripts/own.py", "scripts/local/b.sh", "research/lib/c.js")
        self.files("research/vendor/x.js", "web/node_modules/y.js", "dist/z.js", "src/z.min.js", "scripts/run.sh", "scripts/hooks/h.py", ".claude/h.py", "docs/agent/t.py", "copied/k.js")
        self.files("src/gen.py", text="# Code generated by tool. DO NOT EDIT.\n")
        (self.tmp / ".gitattributes").write_text("copied/** linguist-vendored\n")
        self.files("notes.md")
        f = self.facts()
        self.assertEqual((f["own_code"], f["by_language"]), (4, {"py": 2, "sh": 1, "js": 1}))
        self.catalog([self.LINT])
        self.topics_of("--set", "ignore_code=research/lib, scripts/own.py")
        self.assertEqual(self.facts()["own_code"], 2)

    def test_linter_fires_from_the_threshold_and_never_by_rotation(self):
        self.catalog([self.LINT])
        self.files("a.py", "b.py", *[f"vendor/v{i}.py" for i in range(9)])
        self.assertEqual(self.fired()[1], [])
        self.files("c.js")
        out, got = self.fired()
        self.assertEqual(got, ["lint"])
        self.assertIn("3 own code files without a linter (py 2, js 1; threshold 3)", out)

    def test_linters_are_found_by_configuration_or_call(self):
        self.files("a.py", "a.js", "a.php", "a.sh")
        for path, text, language in (("eslint.config.mjs", "", "js"), (".eslintrc.json", "", "js"), ("web/biome.json", "", "js"), ("ruff.toml", "", "py"),
                                     ("pyproject.toml", "[tool.ruff]\n", "py"), ("phpcs.xml.dist", "", "php"), ("phpstan.neon", "", "php"), (".shellcheckrc", "", "sh"),
                                     (".github/workflows/ci.yml", "run: shellcheck x.sh\n", "sh"), ("package.json", '{"scripts": {"lint": "eslint ."}}', "js")):
            self.files(path, text=text or "\n")
            self.assertEqual(self.facts()["linted"], [language], path)
            (self.tmp / path).unlink(); self.files("n.md", text=path)
        self.files("scripts/local/x.sh", text="# shellcheck disable=SC2086\n")
        self.assertEqual(self.facts()["linted"], [])  # a directive is no linter run
        self.files("scripts/local/d.js", text="// eslint-disable-next-line no-console\n/* biome-ignore lint: x */\n")
        self.files("scripts/local/d.py", text="# pylint: disable=C0114\n# ruff: noqa\n")
        self.files("scripts/local/d.php", text="// phpcs:ignore\n// @phpstan-ignore-next-line\n")
        self.assertEqual(self.facts()["linted"], [])
        self.files("node_modules/p/.eslintrc.json")
        self.assertEqual(self.facts()["linted"], [])  # a linter of a dependency
        self.catalog([self.LINT])
        self.topics_of("--set", "linter=py,sh")
        self.assertEqual(self.facts()["unlinted"], {"js": 2, "php": 2})
        self.assertEqual(self.topics_of("--set", "linter=cobol")[0].returncode, 2)

    def test_module_map_missing_elsewhere_and_outdated(self):
        self.catalog([self.DOCS])
        self.files("a.py", "b.py", "c.py")
        self.assertIn("no module map found", self.fired()[0])
        self.files("wiki/where.md")
        self.assertEqual(self.topics_of("--set", "module_map=wiki/none.md")[0].returncode, 2)
        self.topics_of("--set", "module_map=wiki/where.md")
        self.assertEqual(self.fired()[1], [])
        self.topics_of("--set", "module_map=")
        self.files("docs/agent/CODEMAP.md")
        self.assertEqual(self.facts()["module_map"], "docs/agent/CODEMAP.md")
        self.files("d.py", "vendor/e.py"); self.files("a.py", text="y = 2\n")
        self.assertEqual(self.fired()[1], [])  # one new own file; edits and vendored files do not outdate the map
        self.files("f.py")
        self.assertIn("2 own code files added, removed or renamed since docs/agent/CODEMAP.md", self.fired()[0])

    def test_readme_counts_only_with_external_readers_who_are_asked_for_once(self):
        self.catalog([self.DOCS])
        self.files("README.md", date="2026-08-01")
        self.files("page.html", date="2026-08-02"); self.files("backlog/tasks/n.txt", date="2026-08-03")
        out, got = self.fired()
        self.assertEqual(got, []); self.assertIn("ASK ONCE external_readers", out)
        self.assertEqual(self.topics_of("--set", "external_readers=maybe")[0].returncode, 2)
        self.topics_of("--set", "external_readers=yes")
        out, got = self.fired()
        self.assertEqual(got, []); self.assertNotIn("ASK ONCE", out)  # task files are no content commit: 1 of 2
        self.files("page.html", text="2", date="2026-08-04")
        self.assertIn("README unchanged for 90 days and 2 content commits", self.fired()[0])
        self.assertEqual(self.fired(now="2026-09-01")[1], [])  # 31 days
        self.topics_of("--set", "external_readers=no")
        out, got = self.fired()
        self.assertEqual(got, []); self.assertNotIn("ASK ONCE", out)

    def test_refusal_needs_a_reason_and_lasts_until_the_project_has_grown(self):
        self.catalog([self.LINT, self.DOCS, self.topics[1]])
        self.files("docs/ARCHITECTURE.md", *[f"m{i}.py" for i in range(4)])
        self.assertEqual(self.topics_of("--decline", "lint")[0].returncode, 2)
        self.assertEqual(self.topics_of("--decline", "rep-b", "--reason", "x")[0].returncode, 2)
        self.assertEqual(self.topics_of("--decline", "docs", "--reason", "x")[0].returncode, 2)  # nothing fires
        r, _ = self.topics_of("--decline", "lint", "--reason", "too small")
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("until the project has 29 own code files (now 4)", r.stdout)
        out, got = self.fired()
        self.assertNotIn("lint", got); self.assertIn("lint/unlinted_code (too small)", out)
        self.files(*[f"n{i}.py" for i in range(24)])
        out, got = self.fired()
        self.assertNotIn("lint", got); self.assertIn("docs", got)  # 28 files; the map drift was never declined
        self.files("last.py")
        self.assertIn("lint", self.fired()[1])

    def test_foreign_files_neither_outdate_the_map_nor_bring_a_linter(self):
        (self.tmp / ".gitattributes").write_text("copied/** linguist-vendored\n")
        self.files("a.js", "docs/ARCHITECTURE.md")
        self.files("copied/b.js", "copied/.eslintrc.json", "mine/.eslintrc.json")
        self.files("gen/c.py", text="# Code generated by x. DO NOT EDIT\n")
        self.catalog([self.LINT]); self.topics_of("--set", "ignore_code=./mine")
        f = self.facts()
        self.assertEqual((f["map_drift"], f["linted"], f["unlinted"]), (0, [], {"js": 1}))

    def test_all_firing_reasons_are_shown_and_each_refusal_keeps_its_own_count(self):
        self.catalog([self.DOCS])
        self.files("README.md", "a.py", "b.py", "c.py", date="2026-08-01")
        self.topics_of("--set", "external_readers=yes")
        self.topics_of("--decline", "docs", "--reason", "no map")  # returns at 28
        for i in (1, 2): self.files(f"p{i}.html", date=f"2026-08-0{i + 1}")
        self.files(*[f"n{i}.py" for i in range(20)], date="2026-08-04")
        self.topics_of("--decline", "docs", "--reason", "readme fine")
        d = self.state()["declined"]["docs"]
        self.assertEqual({k: (v["reason"], v["code_files"]) for k, v in d.items()}, {"no_module_map": ("no map", 3), "readme_age": ("readme fine", 23)})
        self.files(*[f"o{i}.py" for i in range(5)], date="2026-08-05")
        out, got = self.fired()
        self.assertEqual(got, ["docs"]); self.assertIn("no module map", out); self.assertNotIn("README unchanged", out)
        self.files(*[f"q{i}.py" for i in range(20)], date="2026-08-06")
        out = self.fired()[0]
        self.assertIn("no module map", out); self.assertIn("README unchanged", out)

    def test_moved_map_subfolder_project_and_quoted_names(self):
        self.catalog([self.DOCS])
        self.files("wiki/m.md"); self.topics_of("--set", "module_map=wiki/m.md")
        run(["git", "mv", "wiki/m.md", "ARCHITECTURE.md"], self.tmp); self.files("README.md")
        self.assertEqual(self.facts()["module_map"], "ARCHITECTURE.md")
        self.files('backlog/tasks/a "q" ü.md')
        self.assertEqual(self.facts()["readme_days_commits"][1], 0)
        self.files("app/ARCHITECTURE.md", "app/README.md"); self.files("other/x.py", "app/docs/agent/y.py"); self.files("app/z.py")
        r = run([sys.executable, str(SCRIPTS / "code_facts.py"), "--root", str(self.tmp / "app")], self.tmp)
        f = json.loads(r.stdout)
        self.assertEqual((f["own_code"], f["map_drift"], f["readme_days_commits"][1]), (1, 1, 1))

    def test_a_topic_held_by_the_cap_comes_first_next_time(self):
        loud = [{"id": f"loud{i}", "kind": "repeatable", "title": "T", "ask": "q", "signal": {"type": "done_total", "min": 1}} for i in (1, 2, 3, 4)]
        self.catalog(loud[:2] + [self.LINT])
        for n in range(1, 10): self.task(n, "Done")
        self.files("a.py", "b.py", "c.py")
        r, got = self.topics_of("--retro", "r1")
        self.assertEqual([i for i, _ in got], ["loud1", "loud2"]); self.assertIn("held back by the cap of 2 (ranked first next retro): lint", r.stdout)
        self.assertEqual(self.state()["runs"][-1]["held"], ["lint"])
        self.catalog(loud + [self.LINT])  # two new topics, both nine times stronger than lint
        _, got = self.topics_of("--retro", "r2", now="2026-10-31")
        self.assertEqual([i for i, _ in got], ["lint", "loud3"])

    def test_the_picker_works_without_the_counting_script(self):
        (self.tmp / "scripts/lib").mkdir(parents=True)
        shutil.copy(SCRIPTS / "retro-topics.py", self.tmp / "scripts"); shutil.copy(SCRIPTS / "lib/stem_status.py", self.tmp / "scripts/lib")
        self.catalog([self.LINT, self.DOCS])
        r = run([sys.executable, "scripts/retro-topics.py", "--dry-run"], self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertNotIn("TOPIC", r.stdout)


class ProofBlock(Sandbox):
    OK = ["--rule", "R-BATCHING", "--metric", "cache_read_per_task", "--before", "6766", "--after", "4800", "--unit", "k", "--n", "12",
          "--models", "opus-5-5,sonnet-5-5", "--effort", "medium", "--stem-version", "1.9.0", "--grade", "G2"]

    def go(self, args):
        return run([sys.executable, str(SCRIPTS / "proof-block.py")] + args, self.tmp)

    def test_valid_fields_give_one_table_row(self):
        r = self.go(self.OK)
        self.assertEqual(r.returncode, 0)
        self.assertIn("| R-BATCHING | cache_read_per_task | 6766k | 4800k | 12 | opus-5-5,sonnet-5-5 | medium | 1.9.0 | G2 |", r.stdout)

    def test_free_text_path_and_email_are_refused(self):
        for field, bad in (("--metric", "my project log"), ("--models", "/Users/x/a"), ("--rule", "acme-secret"), ("--grade", "t@t.de")):
            args = list(self.OK); args[args.index(field) + 1] = bad
            r = self.go(args)
            self.assertEqual(r.returncode, 2, field)
            self.assertEqual(r.stdout, "")

    def test_missing_field_is_refused(self):
        self.assertEqual(self.go(self.OK[:-2]).returncode, 2)


class ModulePointers(Sandbox):
    """TASK-356: .github/module-pointers.py fails on pointers to archived (off) module files."""
    def check(self, root):
        return run([sys.executable, str(ROOT / ".github/module-pointers.py"), str(root)], self.tmp)

    def copy_with_off(self, *names):
        copy = self.tmp / "copy"
        shutil.copytree(ROOT, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__", "local", ".agent-logs"))
        for n in names:
            r = run([sys.executable, str(SCRIPTS / "module.py"), "disable", n, "--root", str(copy)], copy)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return copy

    def test_current_product_passes(self):
        self.assertEqual(self.check(ROOT).returncode, 0)

    def test_clean_after_module_disable(self):
        r = self.check(self.copy_with_off("tron", "ux-designer", "market-analysis"))
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_stale_reference_row_and_path_pointer_fail(self):
        copy = self.copy_with_off("tron")
        adv = copy / "docs/agent/ADVANCED.md"
        row = "| `R-TRON` | Tron mode (optional module): rule is in `docs/agent/TRON.md`, not here |"
        adv.write_text(adv.read_text() + row + "\n")  # what a plain copy update left behind
        ag = copy / "AGENTS.md"
        ag.write_text(ag.read_text() + "\nSee `scripts/tron.py`.\n")
        r = self.check(copy)
        self.assertEqual(r.returncode, 1)
        self.assertIn("docs/agent/ADVANCED.md:", r.stdout)
        self.assertIn("reference row of off module tron", r.stdout)
        self.assertIn("AGENTS.md:", r.stdout)
        self.assertIn("points to archived tron file scripts/tron.py", r.stdout)

    def test_active_module_may_be_named(self):
        self.assertEqual(self.check(self.copy_with_off("ux-designer")).returncode, 0)


class RetiredNames(Sandbox):
    def check(self, root):
        return run([sys.executable, str(ROOT / ".github/retired-names.py"), str(root)], self.tmp)

    def test_current_product_passes(self):
        self.assertEqual(self.check(ROOT).returncode, 0)

    def test_planted_reference_fails_with_file_line(self):
        (self.tmp / "docs").mkdir()
        (self.tmp / "docs/a.md").write_text("ok\nsee LEARNINGS.md and kit-update\n")
        (self.tmp / "CHANGELOG.md").write_text("renamed KIT_VERSION\n")  # history may keep old names
        (self.tmp / "b.md").write_text("design-alignments and my-kit-check-x are other words\n")
        r = self.check(self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertIn("docs/a.md:2: LEARNINGS.md", r.stdout)
        self.assertIn("docs/a.md:2: kit-update", r.stdout)
        self.assertNotIn("CHANGELOG", r.stdout)
        self.assertNotIn("b.md", r.stdout)


class TaskIdsInProjectTexts(Sandbox):
    """TASK-623: .github/task-ids.py fails when a text for projects names a task of STEM's own backlog."""
    def check(self, root):
        return run([sys.executable, str(ROOT / ".github/task-ids.py"), str(root)], self.tmp)

    def test_current_product_passes(self):
        r = self.check(ROOT)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_planted_ids_fail_and_comments_examples_history_pass(self):
        for d in ("docs/agent", "scripts", ".github/tests"): (self.tmp / d).mkdir(parents=True)
        (self.tmp / "docs/agent/A.md").write_text("ok\nrule (TASK-622)\nuse TASK-<n> or TASK-7\n")
        (self.tmp / "docs/agent/topics.json").write_text('{"why": "decided in TASK-505.3"}\n')
        (self.tmp / "scripts/a.py").write_text('"""doc TASK-100"""\n# note TASK-101\nprint("hint (TASK-102)")\n')
        (self.tmp / "scripts/a.sh").write_text('# note TASK-103\necho "hint TASK-104"  # why TASK-105\n')
        (self.tmp / ".github/tests/t.md").write_text("TASK-106\n")
        (self.tmp / "CHANGELOG.md").write_text("TASK-107\n")
        r = self.check(self.tmp)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout.splitlines()[1:], [
            "docs/agent/A.md:2: TASK-622", "docs/agent/topics.json:1: TASK-505.3", "scripts/a.py:3: TASK-102", "scripts/a.sh:2: TASK-104"])


class LargeReadWarn(Sandbox):
    """scripts/large-read-warn.py: warns on whole-file Read or cat (also in compound commands) above the limit, silent otherwise, never fails."""
    def hook(self, data, env=None):
        return run([sys.executable, str(SCRIPTS / "large-read-warn.py")], self.tmp, env, stdin=json.dumps(data))

    def test_warns_only_for_whole_reads_of_large_files(self):
        big, small = self.tmp / "big.py", self.tmp / "small.py"
        big.write_text("x" * 9000); small.write_text("x" * 100)
        for data in ({"tool_name": "Read", "tool_input": {"file_path": str(big)}}, {"tool_name": "Bash", "tool_input": {"command": f"cat {big}"}}):
            r = self.hook(data)
            self.assertEqual(r.returncode, 0)
            self.assertIn("Large read: big.py is 8 KB", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"])
        for data in ({"tool_name": "Read", "tool_input": {"file_path": str(big), "limit": 50}},
                     {"tool_name": "Read", "tool_input": {"file_path": str(small)}},
                     {"tool_name": "Bash", "tool_input": {"command": f"cat {big} | head -5"}},
                     {"tool_name": "Bash", "tool_input": {"command": f"grep x {big}"}}):
            self.assertEqual(self.hook(data).stdout, "")

    def test_compound_bash_commands(self):
        sub = self.tmp / "sub"; sub.mkdir()
        (sub / "big.md").write_text("x" * 9000); (sub / "big2.py").write_text("x" * 20000); (sub / "small.md").write_text("x")
        warned = {f"cd {sub} && cat big.md": ["big.md is 8 KB"],
                  f"cd {sub}; cat small.md; cat big2.py": ["big2.py is 19 KB"],
                  f"ls | wc -l && cat {sub}/big.md {sub}/big2.py": ["big.md is 8 KB", "big2.py is 19 KB"],
                  f"cd {sub}\ncat 'big.md' || true": ["big.md is 8 KB"]}
        for cmd, parts in warned.items():
            r = self.hook({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.tmp)})
            self.assertEqual(r.returncode, 0)
            msg = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
            for part in parts: self.assertIn(part, msg, cmd)
        for cmd in (f"cd {sub} && head -50 big.md", f"cd {sub} && sed -n 1,20p big.md; grep x big.md", f"cd {sub} && cat small.md",
                    f"cd {sub} && cat big.md | head -5", f"cd {sub} && cat big.md > copy.md", f"cat -n {sub}/big.md",
                    f"cat <<EOF > {sub}/new.md\ncat {sub}/big.md\nEOF", f"cd {sub} && cat $F", "cat 'unclosed"):
            r = self.hook({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.tmp)})
            self.assertEqual((r.returncode, r.stdout), (0, ""), cmd)

    def test_cat_after_heredoc_is_found(self):
        big = self.tmp / "big.py"; big.write_text("x" * 9000)
        for cmd in (f"python3 - <<'E'\nprint(1)\nE\ncat {big}", f"python3 - <<E && cat {big}\nprint(1)\nE\n", f"echo '<<X'; cat {big}"):
            r = self.hook({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.tmp)})
            self.assertIn("Large read: big.py is 8 KB", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"], cmd)
        r = self.hook({"tool_name": "Bash", "tool_input": {"command": f"cat > /dev/null <<'E'\ncat {big}\nE\n"}, "cwd": str(self.tmp)})
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_heredoc_edge_cases(self):
        big = self.tmp / "big.py"; big.write_text("x" * 9000)
        for cmd in (f"cat <<A <<B\na\nA\nb\nB\ncat {big}", f"cat <<< foo\nfoo\ncat {big}", f"cat <<< foo; cat {big}"):
            r = self.hook({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(self.tmp)})
            self.assertIn("Large read: big.py is 8 KB", json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"], cmd)

    def test_silent_on_bad_input(self):
        for stdin in ("not json", "{}", json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/missing/file"}})):
            r = run([sys.executable, str(SCRIPTS / "large-read-warn.py")], self.tmp, stdin=stdin)
            self.assertEqual((r.returncode, r.stdout), (0, ""))


class PrePush(SandboxRepo):
    """pre-push guard: force pushes and remote branch deletion are refused for every agent."""
    def setUp(self):
        super().setUp()
        self.remote = self.tmp / "remote.git"; run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], self.tmp)
        run(["git", "config", "core.hooksPath", "scripts/githooks"], self.repo); run(["git", "remote", "add", "origin", str(self.remote)], self.repo)
        (self.repo / "a.txt").write_text("1\n"); self.assertEqual(self.commit("TASK-1: one").returncode, 0)

    def push(self, *args):
        return run(["git", "push", "-q", *args], self.repo, self.env)

    def test_normal_pushes_and_new_branches_pass(self):
        self.assertEqual(self.push("origin", "main").returncode, 0)
        (self.repo / "a.txt").write_text("2\n"); self.commit("TASK-1: two")
        self.assertEqual(self.push("origin", "main").returncode, 0)
        run(["git", "checkout", "-q", "-b", "feature"], self.repo)
        self.assertEqual(self.push("origin", "feature").returncode, 0)
        run(["git", "tag", "v1"], self.repo); self.assertEqual(self.push("origin", "v1").returncode, 0)

    def test_force_push_is_refused_and_can_be_overridden(self):
        self.push("origin", "main"); (self.repo / "a.txt").write_text("2\n"); self.commit("TASK-1: two"); self.push("origin", "main")
        run(["git", "reset", "-q", "--hard", "HEAD~1"], self.repo); (self.repo / "a.txt").write_text("3\n"); self.commit("TASK-1: other")
        r = self.push("--force", "origin", "main")
        self.assertNotEqual(r.returncode, 0); self.assertIn("not a fast-forward", r.stderr)
        self.assertEqual(self.push("--force", "--no-verify", "origin", "main").returncode, 0)

    def test_remote_branch_deletion_is_refused(self):
        self.push("origin", "main"); run(["git", "checkout", "-q", "-b", "feature"], self.repo); self.push("origin", "feature")
        r = self.push("origin", "--delete", "feature")
        self.assertNotEqual(r.returncode, 0); self.assertIn("deletes the branch", r.stderr)


class AgentLogs(Sandbox):
    """agent-logs.py (R-XL, taking over): state, range and written files of a session's subagents from Claude Code and Codex logs."""
    SID = "aaaaaaaa-1111-2222-3333-444444444444"

    def setUp(self):
        super().setUp()
        self.env = {"CLAUDE_CONFIG_DIR": str(self.tmp / "c"), "CODEX_HOME": str(self.tmp / "x"), "CODEX_THREAD_ID": "", "CLAUDE_CODE_SESSION_ID": ""}

    def logs(self, *args): return run([sys.executable, str(SCRIPTS / "agent-logs.py"), *args], self.tmp, self.env)

    def old(self, p): os.utime(p, (time.time() - 900,) * 2)

    def claude(self, name, records, sid=SID, description=""):
        d = self.tmp / "c/projects/-p" / sid / "subagents"; d.mkdir(parents=True, exist_ok=True); p = d / f"agent-{name}.jsonl"
        write_jsonl(p, records); self.old(p)
        if description: (d / f"agent-{name}.meta.json").write_text(json.dumps({"description": description}))
        return p

    def codex(self, i, parent, records, spawn=True, forked=True):
        d = self.tmp / "x/sessions/2026/12/29"; d.mkdir(parents=True, exist_ok=True); p = d / f"rollout-2026-12-29T10-00-00-{i}.jsonl"
        src = "vscode" if not parent else {"subagent": {"thread_spawn": {"parent_thread_id": parent, "agent_path": "/root/" + i[:4]}} if spawn else "review"}
        write_jsonl(p, [{"type": "session_meta", "timestamp": "2026-12-29T10:00:00Z", "payload": {"id": i, "forked_from_id": (parent or None) if forked else None, "timestamp": "2026-12-29T10:00:00Z", "source": src}}, *records]); self.old(p)
        return p

    @staticmethod
    def user(content): return {"type": "user", "timestamp": "2026-12-29T10:00:00Z", "message": {"content": content}}

    @staticmethod
    def use(name, **inp): return [{"type": "tool_use", "name": name, "input": inp}]

    def test_claude_states_ranges_and_files(self):
        result = self.user([{"type": "tool_result", "content": "ok"}]); say = [{"type": "text", "text": "All\n\x1b[31mdone"}]
        self.claude("done", [self.user("Range A"), assistant("m", 1, content=self.use("Write", file_path="/r/a.md")), result, assistant("m", 1, content=say)], description="Part A")
        self.claude("hand", [self.user("Range B"), assistant("m", 1, content=self.use("SubagentHandback", message="Handed over")), result])
        cut = self.claude("cut", [self.user([{"type": "text", "text": "Range C"}]), assistant("m", 1, content=self.use("Bash", command="python3 a.py 2>/dev/null > out/c.json; x=$((a>b.c))")), result])
        cut.write_text(cut.read_text() + '{"type": "assist'); self.old(cut)   # half-written last line
        self.claude("limit", [self.user("Range D"), assistant("m", 1, content=say), assistant("<synthetic>", 0, content=[{"type": "text", "text": "limit reached"}])])
        self.claude("again", [self.user("Range E"), assistant("m", 1, content=say), self.user("go on")])
        r = self.logs(self.SID); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("5 subagent(s), 2 finished, 3 cut off", r.stdout)
        blocks = {n: next(b for b in r.stdout.split("\n\n") if f"range: Range {n}" in b) for n in "ABCDE"}
        self.assertIn("[finished] Part A (2 calls", blocks["A"]); self.assertIn("wrote: /r/a.md", blocks["A"]); self.assertIn("last answer: All [31mdone", blocks["A"])
        self.assertIn("last answer: Handed over", blocks["B"])
        self.assertIn("[cut off]", blocks["C"]); self.assertIn("wrote: out/c.json\n", blocks["C"]); self.assertIn("agent-cut.jsonl", blocks["C"])
        self.assertIn("[cut off]", blocks["D"]); self.assertNotIn("limit reached", blocks["D"]); self.assertIn("[cut off]", blocks["E"])
        self.assertLess(r.stdout.index("Range C"), r.stdout.index("Range A"))   # open work first
        os.utime(cut); self.assertIn("1 active?", self.logs(self.SID[:8]).stdout)

    def test_codex_parent_reference_and_nested_agents(self):
        ev = lambda k, **p: {"type": "event_msg", "timestamp": "2026-12-29T10:01:00Z", "payload": dict(p, type=k)}
        born = 1798538400   # 2026-12-29T10:00:00Z; a fork copies its parent's turns with new timestamps, only started_at stays
        copied = [ev("task_started", started_at=born - 40), ev("custom_tool_call", input="*** Add File: parent.md\n"), ev("turn_aborted")]
        patch = ev("custom_tool_call", input="*** Begin Patch\n*** Add File: res/b.md\n+x")
        self.codex("root0000-1", "", []); self.codex("kid10000-1", "root0000-1", [*copied, ev("task_started", started_at=born), patch, ev("task_complete", last_agent_message="B done")])
        self.codex("kid20000-1", "kid10000-1", [ev("task_started")]); self.codex("kid30000-1", "root0000-1", [], spawn=False); self.codex("other000-1", "zzz", [])
        r = self.logs("root0000"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Codex session root0000-1: 2 subagent(s), 1 finished, 1 cut off", r.stdout)
        self.assertIn("wrote: res/b.md\n", r.stdout, r.stdout[-300:]); self.assertIn("last answer: B done", r.stdout); self.assertNotIn("parent.md", r.stdout)

        self.assertIn("range: not readable in Codex logs", r.stdout)

    def test_usage_snapshots_are_not_summed_or_inherited(self):
        self.codex("root0000-1", "", [])
        def snapshot(n):
            return {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
                "input_tokens": n, "cached_input_tokens": 1, "output_tokens": 2, "total_tokens": n+2}}}}
        records = [{"type": "event_msg", "payload": {"type": "task_started"}}, snapshot(4), snapshot(9), snapshot(9)]
        self.codex("kid10000-1", "root0000-1", records, forked=False)
        self.codex("kid20000-1", "root0000-1", records)
        active = self.codex("kid30000-1", "root0000-1", [])
        os.utime(active)
        r = self.logs("--usage", "root0000")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(("kid30000-1", "active?"), [(a["id"], a["state"]) for a in json.loads(r.stdout)])
        rows = {a["id"]: a["usage"] for a in json.loads(r.stdout)}
        self.assertEqual(rows["kid10000-1"]["total_tokens"], 11)
        self.assertIsNone(rows["kid20000-1"])
        self.assertIsNone(rows["kid30000-1"])

    def test_codex_compressed_and_archived_logs(self):
        arch = self.tmp / "x/archived_sessions"; arch.mkdir(parents=True)
        self.codex("root0000-1", "", []); self.codex("kid10000-1", "root0000-1", [])
        for p in (self.tmp / "x/sessions/2026/12/29").glob("*.jsonl"): p.rename(arch / p.name)
        self.assertIn("1 subagent(s)", self.logs("root0000").stdout)
        kid = next(arch.glob("*kid1*")); kid.with_name(kid.name + ".zst").write_text("x"); kid.unlink()
        bin_ = self.tmp / "bin"; bin_.mkdir(); self.env["PATH"] = str(bin_); r = self.logs("root0000")
        self.assertIn("0 subagent(s)", r.stdout); self.assertIn("1 compressed Codex log(s) not read", r.stderr)
        fake = bin_ / "zstd"; meta = {"type": "session_meta", "payload": {"id": "kid10000-1", "source": {"subagent": {"thread_spawn": {"parent_thread_id": "root0000-1"}}}}}
        fake.write_text("#!/bin/sh\necho '" + json.dumps(meta) + "'\n"); fake.chmod(0o755)
        r = self.logs("root0000"); self.assertIn("1 subagent(s)", r.stdout); self.assertEqual(r.stderr, "")

    def test_odd_records_failed_writes_and_control_characters(self):
        denied = assistant("m", 1, content=[{"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": "/r/denied.md"}}])
        self.claude("red", [self.user("Range R"), assistant("m", 1, content=[{"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "pytest > res/out.txt"}}]),
                            self.user([{"type": "tool_result", "tool_use_id": "t2", "is_error": True, "content": "Exit code 1"}])])
        self.assertIn("wrote: res/out.txt", self.logs(self.SID).stdout)   # the command ran, only its result was red
        p = self.claude("odd", [self.user("cut \ud83d \u2192 emoji"), denied, self.user([{"type": "tool_result", "tool_use_id": "t1", "is_error": True}]),
                                dict(self.user("x"), message={"id": {"a": 1}, "content": [3, None]}), assistant("m", 1, content=[{"type": "tool_use", "name": "SubagentHandback", "input": "text"}])])
        lines = p.read_text().splitlines(); first = json.loads(lines[0]); first["timestamp"] = "\x1b]0;pwned\x07"
        p.write_text("\n".join([json.dumps(first), "[" * 200000, *lines[1:]]) + "\n")
        r = subprocess.run([sys.executable, str(SCRIPTS / "agent-logs.py"), self.SID], cwd=self.tmp, env=dict(os.environ, **self.env, PYTHONIOENCODING="cp1252"), capture_output=True)
        out = r.stdout.decode("utf-8"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("\u2192 emoji", out); self.assertIn("wrote: nothing seen", out); self.assertNotIn("\x1b", out); self.assertNotIn("\x07", out)

    def test_unknown_ambiguous_and_bad_ids(self):
        r = self.logs(self.SID); self.assertEqual(r.returncode, 1); self.assertIn("no session", r.stderr)
        self.claude("a", [self.user("x")]); self.claude("b", [self.user("x")], sid=self.SID[:-1] + "5")
        r = self.logs("aaaaaaaa"); self.assertEqual(r.returncode, 1); self.assertIn("matches 2 sessions", r.stderr)
        for bad in ((), ("../../etc",), ("*" * 9,), ("short",)): self.assertEqual(self.logs(*bad).returncode, 1)

    def test_own_id(self):
        self.assertEqual(self.logs("--id").returncode, 1); self.env["CLAUDE_CODE_SESSION_ID"] = "s1"; self.assertEqual(self.logs("--id").stdout, "s1\n")
        self.env["CODEX_THREAD_ID"] = "t1"; self.assertEqual(self.logs("--id").stdout, "t1\n")


class RunWrapperContextNotice(Sandbox):
    """run.sh prints the context notice when the agent's session log is findable, and nothing otherwise."""
    def runsh(self, tokens, claudecode=""):
        work = self.tmp / "work"; work.mkdir(exist_ok=True); conf = self.tmp / "claude"
        env = {"AGENT_LOG_DIR": str(self.tmp / "logs"), "TMPDIR": str(self.tmp / "t"), "CLAUDE_CONFIG_DIR": str(conf), "CODEX_THREAD_ID": "", "CLAUDECODE": claudecode}
        if tokens:
            d = conf / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(work.resolve())); d.mkdir(parents=True, exist_ok=True)
            write_jsonl(d / "sess1.jsonl", [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", tokens)])
        return run(["bash", str(SCRIPTS / "run.sh"), "x", "true"], work.resolve(), env)

    def test_silent_without_a_session_log_and_below_the_threshold(self):
        for tokens in (0, 30000):
            r = self.runsh(tokens)
            self.assertEqual(r.returncode, 0); self.assertNotIn("CONTEXT", r.stdout); self.assertNotIn("context check", r.stdout)

    def test_notice_once_above_the_threshold_and_exit_code_kept(self):
        r = self.runsh(140000)
        self.assertIn("CONTEXT NOTICE (run.sh)", r.stdout); self.assertIn("status: PASS", r.stdout)
        self.assertNotIn("CONTEXT NOTICE", self.runsh(90000).stdout)  # again only after +30k, like the hook
        f = run(["bash", str(SCRIPTS / "run.sh"), "x", "false"], self.tmp, {"AGENT_LOG_DIR": str(self.tmp / "logs")})
        self.assertEqual(f.returncode, 1)

    def test_silent_in_claude_code_where_the_hook_covers_the_main_session(self):
        r = self.runsh(140000, "1"); self.assertIn("status: PASS", r.stdout); self.assertNotIn("CONTEXT", r.stdout)
        self.assertIn("CONTEXT NOTICE (run.sh)", self.runsh(140000).stdout)   # and the notice was not used up

    def test_notice_only_mode_is_silent_without_a_log(self):
        r = run([sys.executable, str(SCRIPTS / "context-check.py"), "--auto", "--notice-only"], self.tmp, {"CLAUDE_CONFIG_DIR": str(self.tmp / "none"), "CODEX_THREAD_ID": ""})
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class ModelClass(SandboxRepo):
    """Model class at session start (R-ROUTING, Model classes): lean only for a known top-tier family, everything else standard."""
    def setUp(self):
        super().setUp()
        (self.repo / "docs/agent").mkdir(parents=True); shutil.copy(ROOT / "docs/agent/model-classes.json", self.repo / "docs/agent/model-classes.json")
        (self.repo / "AGENTS.md").write_text("## Project specifics\n- Model: mid-tier\n")

    def start(self, hook=None, env=None):
        e = {**self.env, "STEM_OFFLINE": "1", "CLAUDE_EFFORT": "", **(env or {})}
        return run(["bash", "scripts/session-start.sh"], self.repo, e, stdin=json.dumps(hook) if hook is not None else "").stdout

    def test_top_tier_claude_model_gets_the_lean_line(self):
        out = self.start({"hook_event_name": "SessionStart", "session_id": "s-lean", "model": "claude-fable-5-2", "transcript_path": "/u/.claude/projects/p/s.jsonl"})
        self.assertIn("MODEL CLASS lean (claude-fable-5-2;", out); self.assertIn("also covers size-M", out); self.assertIn("settled with the user before implementing", out)
        self.assertIn("## handoff", out)  # the rest of the summary is unchanged

    def test_standard_unknown_missing_and_low_effort_print_nothing(self):
        for hook, env in (({"model": "claude-sonnet-5-5"}, None), ({"model": "gpt-6.1-sol", "transcript_path": "/u/.codex/sessions/r.jsonl"}, None),
                          ({"source": "clear"}, None), (None, None), ({"model": "claude-fable-5-2"}, {"CLAUDE_EFFORT": "low"})):
            self.assertNotIn("MODEL CLASS", self.start(hook, env), (hook, env))

    def test_sed_hint_only_on_macos(self):
        import platform
        self.assertEqual("macOS: in-place sed is `sed -i '' -e" in self.start({}), platform.system() == "Darwin")

    def test_model_line_only_when_the_agent_names_the_model(self):
        self.assertIn("MODEL IN USE: some-mid-model (from the agent", self.start({"model": "some-mid-model", "session_id": "m"}))
        self.assertNotIn("MODEL IN USE", self.start({"session_id": "m"}))

    def test_astra_family_is_lean_and_its_siblings_are_not(self):
        for model, lean in (("gpt-6-astra", True), ("gpt-6.1-astra", True), ("GPT-6-Astra", True), ("gpt-6-sol", False), ("gpt-6.1-terra", False), ("gpt-6-luna", False)):
            self.assertEqual("MODEL CLASS lean" in self.start({"model": model, "session_id": "a"}), lean, model)

    def test_project_line_overrides_the_table_both_ways(self):
        (self.repo / "AGENTS.md").write_text("## Project specifics\n- Model class: lean\n")
        self.assertIn("MODEL CLASS lean", self.start({"model": "some-local-model"}))
        (self.repo / "AGENTS.md").write_text("## Project specifics\n- **Model class:** standard\n")
        self.assertNotIn("MODEL CLASS", self.start({"model": "claude-fable-5-2"}))

    def test_no_model_names_in_rule_text(self):
        for f in ("AGENTS.md", "docs/agent/OPERATING_MODEL.md", "docs/agent/ADVANCED.md"):
            self.assertNotRegex((ROOT / f).read_text(), r"(?i)\b(fable|mythos|opus|gpt-\d)", f)

    def test_detach_reminder_is_silent_for_lean_sessions(self):
        self.start({"session_id": "s-lean2", "model": "claude-fable-5-2"}); self.start({"session_id": "s-std", "model": "claude-sonnet-5-5"})
        hook = lambda sid: run([sys.executable, "scripts/detach-reminder.py"], self.repo, self.env, stdin=json.dumps(
            {"session_id": sid, "tool_name": "mcp__ccd_session__start_session", "tool_response": {"text": "Session started: local_9fba1ca7-f86e-4b22-8699-7acdf0890fa8"}})).stdout
        self.assertEqual(hook("s-lean2"), ""); self.assertIn("detach_session", hook("s-std")); self.assertIn("detach_session", hook("unseen"))


class DenyGuard(Sandbox):
    """Deny guard for agents without permission rules (wired for Codex)."""
    def guard(self, command, tool="Bash"):
        r = run([sys.executable, str(SCRIPTS / "deny-guard.py")], self.tmp, stdin=json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {"command": command}}))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout else None

    def test_destructive_git_and_secret_reads_are_denied(self):
        for c in ("git push --force origin main", "git push -f", "git push origin +main", "git push origin --delete x", "git push origin :x",
                  "git reset --hard HEAD~1", "cd sub && git clean -fd", "git checkout .", "git restore .", "git branch -D old",
                  "git commit --no-verify -m x", "git -C repo push --no-verify", "cat .env", "grep KEY config/.env.local", "head ~/.ssh/id_ed25519",
                  ["bash", "-lc", "git reset --hard"]):
            out = self.guard(c)
            self.assertIsNotNone(out, c); self.assertEqual(out["permissionDecision"], "deny", c); self.assertIn("STEM guard", out["permissionDecisionReason"])

    def test_ordinary_commands_pass(self):
        for c in ("git push origin main", "git reset --soft HEAD~1", "git clean -n", "git checkout main", "git restore --staged .", "git branch -d merged",
                  'git commit -m "explain git reset --hard and cat .env in the docs"', "cat .env.example", "git add .env.example", "ls -la", "echo .env",
                  "git status && git diff", "not 'parsable"):
            self.assertIsNone(self.guard(c), c)
        self.assertIsNone(self.guard("git reset --hard", tool="Read"))

    def test_codex_wiring_comes_from_the_manifest(self):
        codex = json.loads((ROOT / ".codex/hooks.json").read_text())["hooks"]["PreToolUse"]
        cmds = " ".join(h["command"] for e in codex for h in e["hooks"])
        self.assertIn("scripts/deny-guard.py", cmds); self.assertIn("scripts/large-read-warn.py", cmds)
        self.assertEqual({e["matcher"] for e in codex}, {"^Bash$"})

    def codex_hooks(self):
        codex = json.loads((ROOT / ".codex/hooks.json").read_text())["hooks"]["PreToolUse"]
        return {h["command"].split("python3 ")[1].split()[0]: h for e in codex for h in e["hooks"]}

    def test_codex_blocks_when_the_guard_fails_and_only_then(self):
        hooks = self.codex_hooks()
        guard = hooks["scripts/deny-guard.py"]
        self.assertEqual(guard["onFailure"], "block")
        self.assertEqual(guard["commandWindows"], "exit 0")  # sh syntax fails in cmd.exe: it would block every command
        self.assertNotIn("onFailure", hooks["scripts/large-read-warn.py"])  # a warning never blocks

    def codex_run(self, guard_source, folder="proj"):
        """The shipped Codex command line, run by sh in a project without git."""
        p = self.tmp / folder; shutil.copytree(SCRIPTS, p / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        if guard_source is not None: (p / "scripts/deny-guard.py").write_text(guard_source)
        data = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}}
        return run(["sh", "-c", self.codex_hooks()["scripts/deny-guard.py"]["command"]], p, {"GIT_CEILING_DIRECTORIES": str(self.tmp)}, stdin=json.dumps(data))

    def test_codex_command_keeps_the_exit_code_of_a_broken_guard(self):
        self.assertNotEqual(self.codex_run("raise SystemExit(1)\n").returncode, 0)

    def test_codex_command_passes_without_git(self):
        r = self.codex_run(None)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def test_a_crash_inside_the_guard_blocks(self):
        # exit 2 with a reason on stderr blocks in every Codex version, also before onFailure existed
        source = (SCRIPTS / "deny-guard.py").read_text().replace("def reason(command):\n", "def reason(command):\n    raise RuntimeError('boom')\n")
        r = self.codex_run(source)
        self.assertEqual(r.returncode, 2, r.stderr); self.assertIn("STEM guard crashed", r.stderr)


class StemConfig(Sandbox):
    """Project choices in docs/agent/stem-config.json switch guards off without touching hook files."""
    def project(self, cfg):
        p = self.tmp / "proj"; shutil.copytree(SCRIPTS, p / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (p / "AGENTS.md").write_text("x\n"); (p / "docs/agent").mkdir(parents=True)
        if cfg is not None: (p / "docs/agent/stem-config.json").write_text(cfg)
        big = p / "big.md"; big.write_text("x" * 20000)
        t = p / "t.jsonl"; write_jsonl(t, [assistant("claude-sonnet-5-5", 10000), assistant("claude-sonnet-5-5", 140000)])
        return p, json.dumps({"tool_name": "Read", "tool_input": {"file_path": str(big)}}), json.dumps({"transcript_path": str(t), "session_id": "s"})

    def outputs(self, cfg):
        p, read, prompt = self.project(cfg); env = {"TMPDIR": str(self.tmp / ("tmp-%s" % hash(cfg)))}
        return (run([sys.executable, "scripts/large-read-warn.py"], p, env, stdin=read).stdout,
                run([sys.executable, "scripts/context-check.py"], p, env, stdin=prompt).stdout)

    def test_guards_are_on_without_a_config_and_with_a_broken_one(self):
        for cfg in (None, "not json", "{}"):
            read, ctx = self.outputs(cfg)
            self.assertIn("Large read", read, cfg); self.assertIn("CONTEXT NOTICE", ctx, cfg)
            shutil.rmtree(self.tmp / "proj")

    def test_each_guard_can_be_switched_off(self):
        read, ctx = self.outputs('{"context_warning": false}')
        self.assertIn("Large read", read); self.assertEqual(ctx, "")
        shutil.rmtree(self.tmp / "proj")
        read, ctx = self.outputs('{"large_read_warning": false}')
        self.assertEqual(read, ""); self.assertIn("CONTEXT NOTICE", ctx)

    def test_context_warning_off_silences_the_post_tool_use_hook_too(self):
        p, _, prompt = self.project('{"context_warning": false}')
        d = json.loads(prompt); d["hook_event_name"] = "PostToolUse"
        self.assertEqual(run([sys.executable, "scripts/context-check.py"], p, {"TMPDIR": str(self.tmp / "tmp-pt")}, stdin=json.dumps(d)).stdout, "")

    def test_setup_writes_the_backlog_in_the_users_language_without_asking(self):
        s = (ROOT / "SETUP.md").read_text()
        self.assertNotIn("Backlog language", s); self.assertNotIn("Default: no (English)", s)
        self.assertIn("(the user reads the backlog)", (ROOT / "AGENTS.md").read_text())

    def test_setup_does_not_tell_the_agent_to_edit_hook_files(self):
        s = (ROOT / "SETUP.md").read_text()
        self.assertNotIn("hook entry and `scripts/context-check.py`", s); self.assertIn("docs/agent/stem-config.json", s)


class EconomicalTests(unittest.TestCase):  # TASK-644
    def read(self, rel): return (ROOT / rel).read_text()

    def test_setup_and_template_use_the_same_two_labels(self):
        agents, setup = self.read("AGENTS.md"), self.read("SETUP.md")
        for label in ("Affected tests", "All tests"):
            self.assertRegex(agents, "(?m)^- " + label); self.assertIn("`" + label + "`", setup)
        self.assertNotIn("final verification", setup)

    def test_rules_do_not_ask_for_the_full_suite_at_a_task(self):
        model = self.read("docs/agent/OPERATING_MODEL.md")
        self.assertNotIn("final verification", model)
        rule = model.split("<!-- RULE:R-VERIFY:START -->")[1].split("<!-- RULE:R-VERIFY:END -->")[0]
        for text in ("only the tests affected", "slow tests", "time limit", "not the compute"): self.assertIn(text, rule)

    def test_stem_update_check_finds_the_template_line_but_not_an_old_project(self):
        cmd = re.search(r"`grep -n '([^']+)' AGENTS\.md`", self.read(".claude/skills/stem-update/SKILL.md"))
        self.assertIsNotNone(cmd)
        self.assertRegex(self.read("AGENTS.md"), "(?m)" + cmd.group(1))
        self.assertNotRegex("- Goal: x\n- Verify: `scripts/run.sh test npm test`\n", "(?m)" + cmd.group(1))


class HookLib(Sandbox):
    """Shared hook input reader: the same fields for Claude Code and Codex input."""
    def lib(self):
        sys.path.insert(0, str(SCRIPTS)); self.addCleanup(sys.path.remove, str(SCRIPTS))
        import importlib, hooklib
        return importlib.reload(hooklib)

    def test_claude_and_codex_input_give_the_same_fields(self):
        h = self.lib()
        claude = h.fields({"hook_event_name": "PreToolUse", "session_id": "s1", "transcript_path": "/u/.claude/projects/p/s1.jsonl", "cwd": "/w",
                           "tool_name": "Bash", "tool_input": {"command": "cat big.md"}}, env={})
        codex = h.fields({"hook_event_name": "PreToolUse", "session_id": "s2", "transcript_path": "/u/.codex/sessions/r.jsonl", "cwd": "/w", "model": "gpt-x",
                          "tool_name": "Bash", "tool_input": {"command": ["bash", "-lc", "cat big.md"]}}, env={})
        self.assertEqual((claude["agent"], codex["agent"]), ("claude-code", "codex"))
        self.assertEqual((claude["tool"], claude["command"]), (codex["tool"], codex["command"]))
        self.assertEqual((claude["model"], codex["model"]), ("", "gpt-x"))  # Claude Code sends the model only at session start, and not always

    def test_bad_or_missing_input_is_empty(self):
        for stdin in ("not json", "", "[1]"):
            r = run([sys.executable, "-c", "import hooklib; print(hooklib.read_input())"], SCRIPTS, stdin=stdin)
            self.assertEqual(r.stdout.strip(), "{}")
        self.assertEqual(self.lib().fields(None, env={})["agent"], "unknown")

    def test_output_form_follows_the_event(self):
        import io
        h, plain, js = self.lib(), io.StringIO(), io.StringIO()
        h.emit_context("UserPromptSubmit", "note", plain); h.emit_context("PreToolUse", "note", js)
        self.assertEqual(plain.getvalue(), "note\n")
        self.assertEqual(json.loads(js.getvalue())["hookSpecificOutput"], {"hookEventName": "PreToolUse", "additionalContext": "note"})


class HooksSync(Sandbox):
    """Hook manifest and generator: the shipped config files come from the manifest; the user's own entries survive."""
    def project(self):
        p = self.tmp / "proj"; shutil.copytree(SCRIPTS, p / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        for f in (".claude/settings.json", ".codex/hooks.json", ".deutschlandgpt/settings.json", "docs/agent/HOOKS.md", "dgpt.md"):
            (p / f).parent.mkdir(parents=True, exist_ok=True); shutil.copy(ROOT / f, p / f)
        return p

    def sync(self, p, *args):
        return run([sys.executable, "scripts/hooks-sync.py", *args], p)

    def test_check_reports_drift_and_sync_repairs_it(self):
        p = self.project(); s = p / ".claude/settings.json"; d = json.loads(s.read_text())
        d["hooks"]["PreToolUse"][0]["matcher"] = "Read"; s.write_text(json.dumps(d))
        r = self.sync(p, "--check")
        self.assertEqual(r.returncode, 1); self.assertIn(".claude/settings.json", r.stdout); self.assertNotIn(".codex/hooks.json", r.stdout)
        self.assertEqual(self.sync(p).returncode, 0)
        self.assertEqual(json.loads(s.read_text()), json.loads((ROOT / ".claude/settings.json").read_text()))

    def test_user_hooks_and_permissions_are_kept(self):
        p = self.project(); s = p / ".claude/settings.json"; d = json.loads(s.read_text())
        d["hooks"]["Stop"] = [{"hooks": [{"type": "command", "command": "say done"}]}]
        d["hooks"]["PreToolUse"].append({"matcher": "Write", "hooks": [{"type": "command", "command": "my-lint.sh"}]})
        d["permissions"]["allow"].append("Bash(npm test)"); d["outputStyle"] = "Concise"; s.write_text(json.dumps(d))
        (p / ".codex/hooks.json").unlink()  # a missing file is created
        self.assertEqual(self.sync(p).returncode, 0)
        out = json.loads(s.read_text())
        self.assertEqual(out["hooks"]["Stop"], d["hooks"]["Stop"])
        self.assertIn({"matcher": "Write", "hooks": [{"type": "command", "command": "my-lint.sh"}]}, out["hooks"]["PreToolUse"])
        self.assertEqual((out["permissions"], out["outputStyle"]), (d["permissions"], "Concise"))
        self.assertEqual((p / ".codex/hooks.json").read_text(), (ROOT / ".codex/hooks.json").read_text())  # byte-identical: keeps Codex hook trust
        self.assertEqual(self.sync(p, "--check").returncode, 0)

    def test_unchanged_files_are_not_rewritten(self):
        p = self.project(); before = {f: (p / f).stat().st_mtime_ns for f in (".claude/settings.json", ".codex/hooks.json")}
        self.sync(p)
        self.assertEqual(before, {f: (p / f).stat().st_mtime_ns for f in before})

    def test_dgpt_md_is_not_recreated_when_the_project_has_none(self):  # TASK-565
        p = self.project(); (p / "dgpt.md").unlink()
        settings = p / ".deutschlandgpt/settings.json"; settings.write_text('{"projectOwn":true}\n')
        self.assertEqual(self.sync(p, "--check").returncode, 0)
        self.assertEqual(self.sync(p).returncode, 0)
        self.assertEqual(settings.read_text(), '{"projectOwn":true}\n')
        settings.unlink()
        self.assertEqual(self.sync(p).returncode, 0)
        self.assertFalse((p / "dgpt.md").exists()); self.assertFalse(settings.exists())

    def test_dgpt_hooks_repair_drift_and_preserve_user_settings(self):
        p = self.project(); rel = ".deutschlandgpt/settings.json"; s = p / rel
        shipped = json.loads((ROOT / rel).read_text())
        self.assertEqual(set(shipped), {"hooks"})
        self.assertEqual(set(shipped["hooks"]), {"SessionStart", "PreToolUse"})
        user_hook = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo scripts/deny-guard.py"}]}
        d = json.loads(s.read_text()); d["hooks"]["PreToolUse"][0]["matcher"] = "Read"
        d["hooks"]["PreToolUse"].append(user_hook)
        d["permissions"] = {"deny": ["Bash(example)"]}; d["projectOwn"] = True; s.write_text(json.dumps(d))
        check = self.sync(p, "--check")
        self.assertEqual(check.returncode, 1); self.assertIn(rel, check.stdout)
        self.assertEqual(self.sync(p).returncode, 0)
        shipped["hooks"]["PreToolUse"].append(user_hook)
        self.assertEqual(json.loads(s.read_text()), {**shipped, "permissions": d["permissions"], "projectOwn": True})
        self.assertEqual(self.sync(p, "--check").returncode, 0)
        s.write_text('{bad json')
        self.assertEqual(self.sync(p).returncode, 1); self.assertEqual(s.read_text(), '{bad json')

    def test_dgpt_md_is_generated_from_the_no_hook_lines(self):
        p = self.project(); d = p / "dgpt.md"; d.write_text(d.read_text() + "- hand-edited line\n")
        r = self.sync(p, "--check")
        self.assertEqual(r.returncode, 1); self.assertIn("dgpt.md", r.stdout)
        self.assertEqual(self.sync(p).returncode, 0)
        text = d.read_text(); self.assertEqual(text, (ROOT / "dgpt.md").read_text()); self.assertNotIn("hand-edited", text)
        m = json.loads((SCRIPTS / "hooks/manifest.json").read_text())
        for g in m["guards"]:
            if g.get("no_hook_line") and not g["wiring"].get("deutschlandgpt"):
                self.assertIn(g["no_hook_line"], text)
        self.assertIn("If no startup report arrives", text)
        self.assertIn("`AGENTS.md`", text); self.assertLess(len(d.read_bytes()), 1536)

    def test_dgpt_cowork_link_resolves_in_standalone_project(self):
        p = self.project()
        guide = "docs/agent/DGPT-COWORK.md"
        d = p / "dgpt.md"
        d.write_text("# DeutschlandGPT Code adapter\n")
        release = self.tmp / "release"
        (release / guide).parent.mkdir(parents=True)
        shutil.copy(ROOT / guide, release / guide)
        r = run([sys.executable, "scripts/stem-update-classify.py", "--theirs", str(release), "--apply"], p)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.sync(p).returncode, 0)
        self.assertEqual(self.sync(p, "--check").returncode, 0)
        link = re.search(r"\[the SQLite workflow\]\(([^)]+)\)", d.read_text())
        self.assertIsNotNone(link)
        self.assertEqual(link.group(1), guide)
        self.assertEqual((d.parent / link.group(1)).read_bytes(), (ROOT / guide).read_bytes())

    def test_matrix_lists_every_guard_and_marks_missing_hooks(self):
        m = json.loads((SCRIPTS / "hooks/manifest.json").read_text()); doc = (ROOT / "docs/agent/HOOKS.md").read_text()
        for g in m["guards"]: self.assertIn("`%s`" % g["script"], doc)
        self.assertIn("no hook", doc); self.assertIn("Desktop 0.17.1", doc)


class ModuleTests(Sandbox):
    def make(self):
        r = self.tmp
        (r / "docs/agent/modules/demo").mkdir(parents=True)
        (r / "x").mkdir(); (r / "x/a.md").write_text("A")
        (r / "AGENTS.md").write_text("top\n**Skills**: s\nrest\n")
        (r / "docs/agent/modules/demo/MODULE.md").write_text("---\nname: demo\npurpose: Demo module\nwhen_useful: never\nversion: 1\nfiles:\n  - x/a.md\nrefs:\n  - file: AGENTS.md\n    after: \"**Skills**\"\n    line: \"**Demo**: yes\"\n---\n# demo\n")
        (r / "docs/agent/modules/INDEX.md").write_text("# idx\n\n- demo: on - Demo module\n")
        (r / "AGENTS.md").write_text("top\n**Skills**: s\n**Demo**: yes\nrest\n")
        return r

    def mod(self, *a):
        return run([sys.executable, str(SCRIPTS / "module.py"), *a, "--root", str(self.tmp)], self.tmp)

    def test_disable_archives_and_enable_restores(self):
        r = self.make()
        self.assertEqual(self.mod("disable", "demo").returncode, 0)
        self.assertFalse((r / "x/a.md").exists())
        self.assertEqual((r / "docs/agent/modules/demo/files/x/a.md").read_text(), "A")
        self.assertNotIn("Demo", (r / "AGENTS.md").read_text())
        self.assertIn("- demo: off - Demo module", (r / "docs/agent/modules/INDEX.md").read_text())
        self.assertIn("demo: off", self.mod("list").stdout)
        self.assertEqual(self.mod("enable", "demo").returncode, 0)
        self.assertEqual((r / "x/a.md").read_text(), "A")
        self.assertEqual((r / "AGENTS.md").read_text(), "top\n**Skills**: s\n**Demo**: yes\nrest\n")
        self.assertIn("- demo: on - ", (r / "docs/agent/modules/INDEX.md").read_text())

    def test_disable_of_already_archived_module_removes_stale_reference_rows(self):
        """TASK-356: a module archived by hand (files moved by a plain copy update) still had its row in AGENTS.md."""
        r = self.make()
        (r / "docs/agent/modules/demo/files/x").mkdir(parents=True)
        shutil.move(str(r / "x/a.md"), str(r / "docs/agent/modules/demo/files/x/a.md"))
        self.assertIn("Demo", (r / "AGENTS.md").read_text())
        self.assertEqual(self.mod("disable", "demo").returncode, 0)
        self.assertNotIn("Demo", (r / "AGENTS.md").read_text())
        self.assertIn("- demo: off - ", (r / "docs/agent/modules/INDEX.md").read_text())

    def test_partial_state_and_unknown_module_stop(self):
        self.make(); (self.tmp / "x/a.md").unlink()
        (self.tmp / "docs/agent/modules/demo/MODULE.md").write_text((self.tmp / "docs/agent/modules/demo/MODULE.md").read_text().replace("  - x/a.md\n", "  - x/a.md\n  - x/b.md\n"))
        (self.tmp / "x/b.md").write_text("B")
        self.assertEqual(self.mod("enable", "demo").returncode, 1)
        self.assertEqual(self.mod("enable", "nope").returncode, 1)

    def test_shipped_modules_have_valid_manifests(self):
        sys.path.insert(0, str(SCRIPTS)); import module
        for p in (ROOT / "docs/agent/modules").glob("*/MODULE.md"):
            man = module.parse(p.read_text())
            self.assertEqual(man["name"], p.parent.name)
            self.assertIn("- %s: " % man["name"], (ROOT / "docs/agent/modules/INDEX.md").read_text())


class MemoryReport(Sandbox):
    def mem(self, name, desc, links=""):
        (self.tmp / f"{name}.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\nbody {links}\n")

    def report(self, *extra, d=None):
        return run([sys.executable, str(SCRIPTS / "memory-report.py"), "--dir", str(d or self.tmp), *extra], self.tmp)

    def test_index_limits_and_relative_dates(self):  # TASK-321
        self.mem("alpha", "Plain topic one", "")
        (self.tmp / "alpha.md").write_text("---\nname: alpha\ndescription: d\n---\nDecided yesterday.\n")
        self.mem("beta", "Other topic two"); (self.tmp / "beta.md").write_text("---\nname: beta\ndescription: d\n---\nDecided yesterday (2026-11-27).\n")
        long = "- [Alpha](alpha.md) - " + "x" * 140
        (self.tmp / "MEMORY.md").write_text(long + "\n- [Beta](beta.md) - ok\n" + "- filler\n" * 200)
        out = self.report().stdout
        self.assertIn("index: MEMORY.md:1: 162 characters", out)
        self.assertIn("index: MEMORY.md: 202 lines (limit 200)", out)
        self.assertIn("relative: alpha:", out); self.assertNotIn("relative: beta", out)
        (self.tmp / "MEMORY.md").write_text("- [Alpha](alpha.md) - ok\n- [Beta](beta.md) - ok\n")
        self.assertNotIn("index:", self.report().stdout)

    def test_cost_and_candidates_without_printing_memory_text(self):
        self.mem("alpha", "Ask questions as plain text with options", "[[missing]]")
        self.mem("beta", "Ask questions as plain text with options and a recommendation")
        self.mem("gamma", "Unrelated topic about retros", "[[alpha]]")
        (self.tmp / "MEMORY.md").write_text("- [Alpha](alpha.md) - x\n- [Gone](gone.md) - y\n")
        r = self.report(); out = r.stdout
        self.assertEqual(r.returncode, 0)
        self.assertIn("3 memories", out)
        self.assertIn("dangling: alpha: [[missing]]", out)
        self.assertIn("orphan: beta: not listed", out); self.assertIn("orphan: gamma", out)
        self.assertIn("orphan: gone.md: index line without a file", out)
        self.assertIn("similar: alpha / beta", out)
        self.assertNotIn("dangling: gamma", out)
        self.assertNotIn("recommendation", out)

    def test_stale_by_age_and_missing_folder_names_scope(self):
        self.mem("alpha", "x"); (self.tmp / "MEMORY.md").write_text("- [A](alpha.md)\n")
        self.assertIn("stale: alpha", self.report("--now", "2099-01-01").stdout)
        self.assertNotIn("stale:", self.report().stdout)
        r = self.report(d=self.tmp / "nope")
        self.assertEqual(r.returncode, 2); self.assertIn("Claude Code only", r.stderr)

    def test_default_dir_maps_project_path_and_catalog_topic_names_scope(self):
        home = self.tmp / "home"; proj = self.tmp / "my.proj"
        (proj / "scripts").mkdir(parents=True); shutil.copy(SCRIPTS / "memory-report.py", proj / "scripts")
        key = re.sub(r"[^A-Za-z0-9]", "-", str(proj.resolve()))
        mem = home / ".claude/projects" / key / "memory"; mem.mkdir(parents=True)
        (mem / "MEMORY.md").write_text("")
        r = run([sys.executable, str(proj / "scripts/memory-report.py")], proj, {"HOME": str(home)})
        self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("0 memories", r.stdout)
        topics = {t["id"]: t for t in json.loads((ROOT / "docs/agent/retro-topics.json").read_text())["topics"]}
        self.assertIn("scripts/memory-report.py", topics["memories"]["ask"]); self.assertIn("Claude Code only", topics["memories"]["ask"])


class DoneSinceBatch(SandboxRepo):
    """TASK-481: batched done_since (one git log) answers like the per-file shell path; edge cases and the session-start time budget."""
    def ds(self, since, py=True, files=None):
        """Files reported by done-since.sh (batched) or by the per-file path (python3 hidden)."""
        fl = files or sorted(str(p.relative_to(self.repo)) for p in (self.repo / "backlog/tasks").glob("*.md"))
        env = dict(self.env)
        if not py:
            nopy = self.tmp / "nopy"; nopy.mkdir(exist_ok=True)
            for tool in ("bash", "git", "grep", "awk", "dirname", "cat", "date", "sed"):
                src = shutil.which(tool)
                if src and not (nopy / tool).exists(): (nopy / tool).symlink_to(src)
            env["PATH"] = str(nopy)
        script = '. scripts/done-since.sh; for f in "$@"; do done_since "$f" "$0" && echo "$f"; done'
        r = run(["bash", "-c", script, since, *fl], self.repo, env)
        return r.stdout.splitlines()

    def at(self, msg, date):
        run(["git", "add", "-A"], self.repo)
        return run(["git", "commit", "-qm", msg], self.repo, {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})

    def test_batched_equals_per_file_path_incl_edge_cases(self):
        self.task(1, status="To Do", updated="2026-10-01 10:00"); self.at("c1", "2026-10-01T10:00:00Z")
        self.task(1, status="Done", updated="2026-10-05 10:00"); self.at("c1 done", "2026-10-05T10:00:00Z")
        self.task(2, status="Done", updated="2026-10-20 10:00"); self.at("c2", "2026-10-20T10:00:00Z")
        self.task(2, status="Done", updated="2026-10-25 10:00", extra="relabel only"); self.at("c2 edit", "2026-10-25T10:00:00Z")  # edit of an old Done task
        self.task(3, status="To Do"); self.at("c3", "2026-10-21T10:00:00Z")
        self.task(4, status="Done", updated="2026-10-30 10:00")  # untracked new file counts as done
        self.task(1, status="Done", updated="2026-10-05 10:00", extra="dirty")  # uncommitted change counts as done
        (self.repo / "backlog/tasks/task-5 – ü T5.md").write_text("---\nid: TASK-5\nstatus: Done\nupdated_date: '2026-10-26 10:00'\n---\n")  # non-ASCII, spaces
        self.at("c5", "2026-10-26T10:00:00Z")
        for since in ("", "2026-10-01 00:00", "2026-10-10 00:00", "2026-10-22 00:00", "2026-10-27 00:00", "2099-01-01 00:00"):
            self.assertEqual(self.ds(since), self.ds(since, py=False), f"since={since!r}")
        self.assertEqual(self.ds("2026-10-22 00:00"), ["backlog/tasks/task-4 - T4.md", "backlog/tasks/task-5 – ü T5.md"])  # dirty task 1 is older than the window (updated_date prefilter)

    def test_rename_and_delete_commits_do_not_break_the_log_parser(self):
        """Review of TASK-481: a deleted file section ('+++ /dev/null') kept the previous path, or raised UnboundLocalError when it came first."""
        self.task(1, status="Done", updated="2026-10-05 10:00"); self.at("c1 done", "2026-10-05T10:00:00Z")
        self.task(2, status="Done", updated="2026-10-02 10:00"); self.at("c2 done", "2026-10-02T10:00:00Z")
        self.task(3, status="To Do"); self.at("c3", "2026-10-08T10:00:00Z")
        run(["git", "mv", "backlog/tasks/task-1 - T1.md", "backlog/tasks/task-1 - Z renamed.md"], self.repo)  # old name sorts first
        self.at("rename task 1", "2026-10-28T10:00:00Z")
        run(["git", "rm", "-q", "backlog/tasks/task-3 - T3.md"], self.repo); self.at("delete task 3", "2026-10-29T10:00:00Z")
        r = run(["python3", "scripts/done_since.py", "2026-10-01 00:00"], self.repo, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        for since in ("", "2026-10-01 00:00", "2026-10-10 00:00", "2026-10-29 12:00"):
            self.assertEqual(self.ds(since), self.ds(since, py=False), f"since={since!r}")
        self.assertNotIn("backlog/tasks/task-2 - T2.md", self.ds("2026-10-10 00:00"))  # old Done task stays old

    def test_no_git_history_and_outside_tasks_folder(self):
        self.task(1, status="Done", updated="2026-10-20 10:00")
        self.assertEqual(self.ds("2026-10-01 00:00"), ["backlog/tasks/task-1 - T1.md"])  # not a commit yet
        other = self.repo / "x.md"; other.write_text("---\nstatus: Done\nupdated_date: '2026-10-20 10:00'\n---\n")
        self.assertEqual(self.ds("2026-10-01 00:00", files=["x.md"]), ["x.md"])

    def test_session_start_stays_under_ten_seconds_on_450_tasks(self):
        fx = self.tmp / "fx"
        sys.path.insert(0, str(pathlib.Path(__file__).parent))
        import scale_fixture
        scale_fixture.build(fx, 450)
        # CPU seconds, not wall time: on a busy machine the wall time tripled (3.6 s alone, 10.3 s beside other shards, 22 s on GitHub macOS) with the script unchanged at 2.1 s CPU.
        import resource
        cpu = lambda: sum(resource.getrusage(resource.RUSAGE_CHILDREN)[:2])
        before = cpu(); r = run(["bash", "scripts/session-start.sh"], fx, self.env); took = cpu() - before
        self.assertLess(took, 10, f"session-start used {took:.1f} CPU seconds on 450 tasks (budget 10, normal about 2; TASK-481)")
        self.assertIn("Rules: see AGENTS.md", r.stdout)  # ran to the end


def load_script(name):
    import importlib.util, sys
    if str(SCRIPTS) not in sys.path: sys.path.insert(0, str(SCRIPTS))  # task-links imports hooklib
    spec = importlib.util.spec_from_file_location(name.replace("-", "_").removesuffix(".py"), SCRIPTS / name)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod


class Backlog157(SandboxRepo):
    """TASK-488: backlog.md 1.57 writes 'YYYY-MM-DDTHH:MM:SSZ' (older tasks keep 'YYYY-MM-DD HH:MM'), archives to backlog/archive/tasks,
    refuses 'task list' on duplicate IDs and sorts by ordinal by default. Both timestamp formats must compare alike."""
    ds = DoneSinceBatch.ds
    def test_done_since_accepts_both_timestamp_formats(self):
        self.task(1, updated="2026-10-30T10:00:00Z"); self.task(2, updated="2026-10-30 10:00")  # untracked: the updated_date decides
        for py in (True, False):
            self.assertEqual(self.ds("2026-10-30 09:59", py), ["backlog/tasks/task-1 - T1.md", "backlog/tasks/task-2 - T2.md"], py)
            self.assertEqual(self.ds("2026-10-30 10:01", py), [], py)  # same day, later: the 'T' must not sort after the space

    def test_cleanup_result_is_flagged(self):  # TASK-485
        self.task(5); (self.repo / "backlog/archive/tasks").mkdir(parents=True)
        (self.repo / "backlog/archive/tasks/task-6 - Open.md").write_text("---\nid: TASK-6\ntitle: Open\nstatus: To Do\n---\n")
        self.assertNotIn("outside backlog/tasks", run(["bash", "scripts/check-backlog.sh"], self.repo, self.env).stdout)  # archived open task is fine
        (self.repo / "backlog/archive/tasks/task-7 - Done.md").write_text("---\nid: TASK-7\ntitle: Done\nstatus: Done\n---\n")
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(r.returncode, 1); self.assertIn("Done task outside backlog/tasks: backlog/archive/tasks/task-7", r.stdout)

    def test_duplicate_id_in_archive_is_reported(self):
        self.task(3); self.task(4); (self.repo / "backlog/archive/tasks").mkdir(parents=True); (self.repo / "backlog/completed").mkdir()
        (self.repo / "backlog/completed/task-4 - Old.md").write_text("---\nid: TASK-4\ntitle: Old\nstatus: Done\n---\n")
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)  # empty archive/tasks (backlog init) must not hide completed/
        self.assertEqual(r.returncode, 1); self.assertIn("duplicate task id: task-4 ", r.stdout); self.assertIn("backlog doctor", r.stdout)
        (self.repo / "backlog/archive/tasks/task-3 - Old.md").write_text("---\nid: TASK-3\ntitle: Old\nstatus: To Do\n---\n")
        self.assertIn("duplicate task id: task-3 ", run(["bash", "scripts/check-backlog.sh"], self.repo, self.env).stdout)

    def test_wait_check_and_metrics_read_both_formats_as_utc(self):
        wc, me = load_script("wait-check.py"), load_script("metrics-explorer.py")
        self.assertEqual(wc.field("updated_date: '2026-11-29T20:26:18Z'\n", "updated_date"), "2026-11-29 20:26")
        self.assertEqual(wc.field("updated_date: '2026-11-29 20:26'\n", "updated_date"), "2026-11-29 20:26")
        self.assertEqual(me.local_ts("2026-11-29 20:26"), me.local_ts("2026-11-29T20:26:00Z"))  # backlog.md writes UTC in both formats

    def test_task_links_find_archived_task(self):
        tl = load_script("task-links.py")
        (self.repo / "backlog/archive/tasks").mkdir(parents=True); (self.repo / "backlog/archive/tasks/task-9 - Renamed.md").write_text("x")
        self.assertEqual(tl.find_file(str(self.repo), "TASK", "9"), "backlog/archive/tasks/task-9 - Renamed.md")

    def test_session_start_sorts_by_priority_and_drops_status_suffix(self):
        (self.nogh / "backlog").write_text(
            "#!/bin/sh\ncase \"$*\" in\n"
            "  *'--sort priority'*'In Progress'*|*'In Progress'*'--sort priority'*) printf 'Tasks (sorted by priority):\\n  [HIGH] TASK-2 - B (In Progress) (ac: 0/1)\\n' ;;\n"
            "  *'--sort priority'*) printf 'Tasks (sorted by priority):\\n  [HIGH] TASK-5 - E (x) (To Do) (ac: 0/2)\\n  TASK-4 - D (To Do)\\n' ;;\n"
            "esac\nexit 0\n")
        out = run(["bash", "scripts/session-start.sh"], self.repo, {**self.env, "STEM_OFFLINE": "1"}).stdout
        self.assertIn("in progress:\n  [HIGH] TASK-2 - B (ac: 0/1)\n", out)
        self.assertIn("ready (unblocked, to do): 2 total", out); self.assertIn("  [HIGH] TASK-5 - E (x) (ac: 0/2)\n  TASK-4 - D\n", out)  # title parentheses kept; no ACs: suffix still dropped
        self.assertNotIn("sorted by priority", out)


class Backlog20(SandboxRepo):
    """TASK-630: backlog.md 2.0 renamed the init option, names docs and decisions without their ID and ends plain lists after 50 items."""
    def test_setup_init_command_fits_both_versions(self):
        cmd = next(l for l in (ROOT / "SETUP.md").read_text().splitlines() if l.startswith("backlog init "))
        for known, want in (("--agent-instructions <instructions>", "--agent-instructions none"), ("--no-agent-instructions", "--no-agent-instructions")):
            (self.nogh / "backlog").write_text(f"#!/bin/sh\ncase \"$*\" in *--help*) echo '  {known}  text';; *) echo \"$*\";; esac\n")
            (self.nogh / "backlog").chmod(0o755)
            r = run(["bash", "-c", cmd], self.repo, self.env)
            self.assertEqual(r.stdout.strip(), "init <project name> --defaults " + want, r.stderr)

    def test_task_links_find_docs_and_decisions_without_id_in_the_name(self):
        tl = load_script("task-links.py"); b = self.repo / "backlog"
        (b / "docs/sub").mkdir(parents=True); (b / "decisions").mkdir(exist_ok=True)
        (b / "docs/Probe-Doc.md").write_text("---\nid: doc-1\ntitle: P\n---\nid: doc-3\n")
        (b / "docs/sub/Deep.md").write_text("---\ntitle: D\nid: 'doc-12'\n---\n")
        (b / "docs/doc-2 - Old.md").write_text("---\nid: doc-2\n---\n")
        (b / "decisions/Probe-Dec.md").write_text("---\nid: decision-1\ntitle: P\n---\n")
        find = lambda k, n: tl.find_file(str(self.repo), k, n)
        self.assertEqual(find("doc", "1"), "backlog/docs/Probe-Doc.md"); self.assertEqual(find("doc", "12"), "backlog/docs/sub/Deep.md")
        self.assertEqual(find("doc", "2"), "backlog/docs/doc-2 - Old.md"); self.assertEqual(find("decision", "1"), "backlog/decisions/Probe-Dec.md")
        self.assertIsNone(find("doc", "3")); self.assertIsNone(find("decision", "2"))  # an id line in the body does not count

    def test_session_start_counts_more_than_50_ready_tasks(self):
        (self.nogh / "backlog").write_text(  # like 2.0: 50 lines unless --max-count is given
            "#!/bin/sh\nn=50; case \"$*\" in *--max-count*) n=60;; esac\n"
            "case \"$*\" in *--ready*) i=1; while [ $i -le $n ]; do echo \"  TASK-$i - T\"; i=$((i+1)); done;; esac\nexit 0\n")
        out = run(["bash", "scripts/session-start.sh"], self.repo, {**self.env, "STEM_OFFLINE": "1"}).stdout
        self.assertIn("ready (unblocked, to do): 60 total", out)

    def test_retro_searches_name_a_limit(self):
        for line in (ROOT / ".claude/skills/retro/SKILL.md").read_text().splitlines():
            for cmd in re.findall(r"`(backlog (?:search|task list)[^`]*)`", line): self.assertIn("--max-count", cmd)


class StatusConfig(SandboxRepo):
    """TASK-484: status names come from one source (scripts/lib/stem_status.py); translated statuses work end to end without editing a script."""
    CFG = "statuses: [Offen, Aktiv, Erledigt]\n"

    def setUp(self):
        super().setUp()
        (self.repo / "backlog/config.yml").write_text(self.CFG)

    def st(self, extra_env=None):
        r = run([sys.executable, str(self.repo / "scripts/lib/stem_status.py")], self.repo, extra_env)
        return dict(l.split("=", 1) for l in r.stdout.splitlines())

    def test_resolution_order_and_shapes(self):
        self.assertEqual(self.st(), {"todo": "Offen", "active": "Aktiv", "done": "Erledigt"})
        (self.repo / "backlog/config.yml").write_text("statuses:\n  - \"Zu tun\"\n  - 'In Arbeit'\n  - Fertig (ok)\n")  # block list, quotes, spaces, regex characters
        self.assertEqual(self.st(), {"todo": "Zu tun", "active": "In Arbeit", "done": "Fertig (ok)"})
        (self.repo / "backlog/config.yml").write_text("statuses: [Open, Closed]\n")  # two statuses: active role = todo status
        self.assertEqual(self.st(), {"todo": "Open", "active": "Open", "done": "Closed"})
        (self.repo / "backlog/config.yml").unlink()
        self.assertEqual(self.st(), {"todo": "To Do", "active": "In Progress", "done": "Done"})  # defaults
        (self.repo / "scripts/local").mkdir()
        (self.repo / "scripts/local/status.conf").write_text("# local\ntodo=Neu\ndone = Fertig  # end\n")
        self.assertEqual(self.st(), {"todo": "Neu", "active": "In Progress", "done": "Fertig"})
        self.assertEqual(self.st({"STEM_STATUS_DONE": "Ende"})["done"], "Ende")  # env beats the file

    def test_shell_helper_quotes_and_regex(self):
        (self.repo / "backlog/config.yml").write_text("statuses: [A b, C, D.e (x)]\n")
        r = run(["bash", "-c", '. scripts/lib/status.sh; echo "$ST_DONE"; printf "status: \'D.e (x)\'\\nstatus: DXe (x)\\n" | grep -cE "$ST_DONE_RE"'], self.repo)
        self.assertEqual(r.stdout.split("\n")[:2], ["D.e (x)", "1"])  # dot is literal, quotes tolerated

    def test_check_backlog_uses_configured_done(self):
        self.task(1, status="Erledigt", extra="- [ ] #1 open AC")
        self.task(2, status="Done", extra="- [ ] #1 open AC")  # not the configured done status: not checked
        self.task(3, status="Offen")
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(r.returncode, 1); self.assertIn("TASK-1: Done with 1 unchecked", r.stdout); self.assertNotIn("TASK-2", r.stdout)
        self.task(4, status="Erledigt", extra="dependencies:")
        (self.repo / "backlog/tasks/task-5 - T5.md").write_text("---\nid: TASK-5\ntitle: T5\nstatus: 'Erledigt'\ndependencies:\n  - TASK-3\n---\n")  # quoted value, open dependency
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertIn("TASK-5: Done but depends on TASK-3", r.stdout)

    def test_check_backlog_extension_hook(self):
        self.task(1, status="Erledigt")
        self.assertEqual(run(["bash", "scripts/check-backlog.sh"], self.repo, self.env).returncode, 0)
        (self.repo / "scripts/local").mkdir()
        (self.repo / "scripts/local/check-backlog-extra.sh").write_text('echo "local: problem for $# arg(s)"; exit 1\n')
        r = run(["bash", "scripts/check-backlog.sh"], self.repo, self.env)
        self.assertEqual(r.returncode, 1); self.assertIn("local: problem for 0 arg(s)", r.stdout)

    def test_retro_metrics_counts_and_hook(self):
        self.task(1, status="Erledigt"); self.task(2, status="Aktiv", extra="- [ ] #1 x"); self.task(3, status="Offen"); self.commit("c")
        (self.repo / "scripts/local").mkdir()
        (self.repo / "scripts/local/retro-metrics-extra.sh").write_text('echo "own metric since $1: 42"\n')
        r = run(["bash", "scripts/retro-metrics.sh", "2026-01-01"], self.repo, self.env)
        self.assertIn("tasks: 1 done, 2 open", r.stdout)
        self.assertIn("Aktiv with unchecked criteria (possibly waiting on an outside event): TASK-2", r.stdout)
        self.assertIn("own metric since 2026-01-01: 42", r.stdout)

    def test_done_since_translated(self):
        self.task(1, status="Offen", updated="2026-10-01 10:00"); self.commit("c1")
        self.task(1, status="Erledigt", updated="2026-10-05 10:00"); self.commit("c1 done")
        self.task(2, status="Done", updated="2026-10-06 10:00"); self.commit("c2")  # the default name is no end state here
        script = '. scripts/done-since.sh; for f in backlog/tasks/*.md; do done_since "$f" "2026-10-01 00:00" && echo "$f"; done'
        self.assertEqual(run(["bash", "-c", script], self.repo, self.env).stdout.splitlines(), ["backlog/tasks/task-1 - T1.md"])  # without python3 the defaults apply (documented in scripts/lib/status.sh)

    def test_session_start_asks_backlog_for_configured_statuses(self):
        (self.nogh / "backlog").write_text("#!/bin/sh\necho \"$*\" >> \"$STEM_CALLS\"\nexit 0\n")
        calls = self.tmp / "calls"
        run(["bash", "scripts/session-start.sh"], self.repo, {**self.env, "STEM_OFFLINE": "1", "STEM_CALLS": str(calls)})
        txt = calls.read_text() if calls.exists() else ""
        self.assertIn("Aktiv", txt); self.assertIn("Offen", txt); self.assertNotIn("In Progress", txt); self.assertNotIn("To Do", txt)

    def test_wait_check_counts_configured_done(self):
        self.task(1, status="Offen", extra="Wait: done-count-since HEAD 1 -- go")
        self.commit("c0")
        self.task(2, status="Erledigt", updated="2099-01-01 10:00"); self.commit("c1")
        base = run(["git", "rev-parse", "HEAD~1"], self.repo).stdout.strip()
        self.task(1, status="Offen", extra=f"Wait: done-count-since {base} 1 -- go")
        r = run([sys.executable, "scripts/wait-check.py"], self.repo, self.env)
        self.assertIn("READY: TASK-1", r.stdout, r.stdout + r.stderr)

    def test_retro_topics_status_count_maps_default_names(self):
        (self.repo / "docs/agent").mkdir(parents=True)
        (self.repo / "docs/agent/retro-topics.json").write_text(json.dumps({"topics": [{"id": "t", "kind": "repeatable", "title": "T", "ask": "q", "signal": {"type": "status_count", "status": "To Do", "min": 1}}]}))
        for i in (1, 2, 3): self.task(i, status="Offen")
        r = run([sys.executable, "scripts/retro-topics.py", "--root", str(self.repo), "--now", "2026-10-30"], self.repo, self.env)
        self.assertIn("3 tasks 'Offen'", r.stdout + r.stderr)

    def test_deviation_list_check(self):
        run(["bash", "-c", "mkdir -p scripts/local"], self.repo)
        self.assertEqual(run(["bash", "scripts/check-deviations.sh"], self.repo).returncode, 0)  # no list: nothing to check
        (self.repo / "scripts/local/deviations.txt").write_text("# my deviations\nscripts/check-backlog.sh | present | ST_DONE\n\nscripts/check-backlog.sh | absent | no-such-text | with pipe\n")
        r = run(["bash", "scripts/check-deviations.sh"], self.repo); self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(run(["bash", "scripts/check-deviations.sh", "--files"], self.repo).stdout, "scripts/check-backlog.sh\n")
        (self.repo / "scripts/local/deviations.txt").write_text("scripts/check-backlog.sh | present | gone-text\nscripts/check-backlog.sh | absent | ST_DONE\nscripts/nope.sh | present | x\nbad line\n")
        r = run(["bash", "scripts/check-deviations.sh"], self.repo)
        self.assertEqual(r.returncode, 1); self.assertEqual(r.stdout.count("\n"), 4); self.assertIn("gone-text", r.stdout); self.assertIn("nope.sh is missing", r.stdout); self.assertIn("malformed", r.stdout)

    def test_review_edge_cases_comments_and_quoted_names(self):
        (self.repo / "backlog/config.yml").write_text('statuses: ["Offen","In Arbeit","Erledigt"] # note\n')
        self.assertEqual(self.st()["done"], "Erledigt")
        (self.repo / "backlog/config.yml").write_text("statuses:\n  - Offen # x\n  - Aktiv\n  - \"Done: ok\"\n")
        self.assertEqual(self.st(), {"todo": "Offen", "active": "Aktiv", "done": "Done: ok"})  # quoted name with a colon, as backlog.md writes it
        def at(m, d):
            run(["git", "add", "-A"], self.repo); run(["git", "commit", "-qm", m], self.repo, {"GIT_AUTHOR_DATE": d, "GIT_COMMITTER_DATE": d})
        self.task(1, status="'Done: ok'", updated="2026-10-01 10:00"); at("a", "2026-10-01T10:00:00Z")
        self.task(2, status="'Done: ok'", updated="2026-10-02 10:00"); at("b", "2026-10-02T10:00:00Z")
        self.task(1, status="'Done: ok'", updated="2026-10-20 10:00", extra="relabel"); at("c", "2026-10-20T10:00:00Z")  # edit of an old Done task: not a transition
        r = run([sys.executable, "scripts/done_since.py", "2026-10-10 00:00"], self.repo, self.env)
        self.assertEqual(r.stdout.strip(), "")
        self.task(1, status="'Done: ok'", extra="- [ ] #1 open")
        self.assertIn("TASK-1: Done with 1 unchecked", run(["bash", "scripts/check-backlog.sh"], self.repo, self.env).stdout)

    def test_no_status_literal_left_in_scripts(self):
        pat = re.compile(r"(status[ ]*[=!]=+[ ]*[\"']|status: ?[\"']?|-s \"|== ?[\"'])(Done|To Do|In Progress)\b|\"(Done|To Do|In Progress)\"|'(Done|To Do|In Progress)'")
        allowed = {  # (file, fragment): defaults named on purpose or text in comments/docstrings
            ("metrics-explorer.html", "done:'Done'"), ("metrics-explorer.html", "{l:'Done',n:1}"), ("retro-topics.py", '"To Do": ST.todo'),
            ("done-since.sh", "touched the 'status: Done'"), ("session-start.sh", "# counts plus top 3"),
            ("done_since.py", "'status: Done'")}
        bad = []
        for f in sorted(SCRIPTS.rglob("*")):
            if not f.is_file() or "lib" in f.relative_to(SCRIPTS).parts[:1] or "__pycache__" in f.parts or f.name == "manifest.json" or f.suffix in (".pyc",): continue
            for n, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
                if pat.search(line) and not any(f.name == a and frag in line for a, frag in allowed): bad.append(f"{f.relative_to(SCRIPTS)}:{n}: {line.strip()[:100]}")
        self.assertEqual(bad, [], "status literal left in a script: use scripts/lib (TASK-484)")


if __name__ == "__main__":
    import shard; shard.main()
