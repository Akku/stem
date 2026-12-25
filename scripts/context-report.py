#!/usr/bin/env python3
"""Where did the context go? Optional retro tool for Claude Code transcripts (R-MEASUREMENT level 2/3).
Usage: scripts/context-report.py [--since TIME] [--until TIME] [--main-only] [--brief|--cost] [transcript-dir]   (default dir: this project's folder under ~/.claude/projects)
--brief prints one key=value line (for retro-metrics.sh): sessions, turns, tokens, longest session, user_msgs (typed user messages, effort proxy), models and effort levels seen (confounders);
  over main transcripts only (TASK-593, R-BATCHING): cache_read_median_session, top_session_share (largest session's % of their cache_read),
  notices (sessions with a context notice) and notices_followed (after the first notice no commit names a TASK id outside the first
  post-notice commit's ids; ids from the commit message's first line; no commit after it counts as followed).
--cost prints one key=value line for a window: turns, tool_calls, cache_read, output, est_cost_usd (retro-run.py finish uses it with --since/--until as UTC "YYYY-MM-DDTHH:MM:SSZ" and --main-only).
--by-model [--tasks N] prints tokens per model (turns, fresh input, cache_write, cache_read, output) and an estimated cost; with --tasks N (accepted tasks) also per accepted task. Records without model info show as "unknown".
--main-only skips subagent transcripts and sidechain records.
TIME: YYYY-MM-DD[ HH:MM] is local time; ISO with Z or offset (2026-11-03T15:10Z) is taken as given. --since limits sessions, totals
and biggest carried results to records at or after it (retro metrics that start after a change); the report prints the UTC window.
Prints numbers only. Labels may contain tool names, file base names and the first two words of a shell command:
review before copying anything into notes. The transcript format is undocumented; unknown format -> "not evaluable".
Estimates are rough (characters / 4; assumes a result stays in context until the session ends, so compaction makes it an upper bound)."""
import collections, datetime as dt, glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # sibling module also when loaded by path
import transcripts

NOTICE = re.compile(r"CONTEXT NOTICE \((?:hook|run\.sh)\): the context holds about")
COMMIT_IDS = re.compile(r"((?:TASK-\d+,\s*)*TASK-\d+):")

def commit_ids(cmd):
    """TASK ids of a `git commit` command's message first line (`TASK-1, TASK-2: ...`); None if not a commit."""
    i = cmd.find("git commit")
    if i < 0: return None
    m = COMMIT_IDS.search(cmd, i)
    return set(re.findall(r"TASK-\d+", m.group(1))) if m else set()

def followed(events):
    """events: ordered ('notice'|'commit', ids). None without a notice, else whether the session switched at the next task boundary."""
    k = next((i for i, (e, _) in enumerate(events) if e == "notice"), None)
    if k is None: return None
    post = [ids for e, ids in events[k + 1:] if e == "commit"]
    return not post or not any(ids - post[0] for ids in post[1:])

# Price table (USD per million tokens), the one place for cost estimates. Estimate from public list prices, dated; check before relying on it.
# Matched by family name in the model id; a model without a match shows cost "n/a", never 0. Order: input, cache_write, cache_read, output.
PRICES_DATE = "2026-11-19"
PRICES = {"opus": (15.0, 18.75, 1.50, 75.0), "sonnet": (3.0, 3.75, 0.30, 15.0), "haiku": (1.0, 1.25, 0.10, 5.0)}

def price_of(model):
    for fam, p in PRICES.items():
        if fam in model.lower(): return p
    return None

def est_cost(per_model):
    """Estimated USD of all models from the price table (TASK-320: weighted cost, cache read 0.1x of input, write 1.25x, output 5x for Sonnet); None when any model is not in the table."""
    ks = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    total = 0.0
    for name, (_, u) in per_model.items():
        p = price_of(name)
        if not p: return None
        total += sum(u[k] * c for k, c in zip(ks, p)) / 1e6
    return total

def by_model_report(per_model, tasks):
    print("tokens per model (cost estimate from the price table in context-report.py, dated %s, USD per MTok; 'n/a' = model not in the table; 'unknown' = records without model info):" % PRICES_DATE)
    total, known = 0.0, True
    for name, (turns, u) in sorted(per_model.items(), key=lambda kv: -kv[1][1]["output_tokens"]):
        ks = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        p = price_of(name)
        cost = sum(u[k] * c for k, c in zip(ks, p)) / 1e6 if p else None
        if cost is None: known = False
        else: total += cost
        line = "  %s: turns %d, input %d, cache_write %d, cache_read %d, output %d, est cost %s" % (name, turns, u[ks[0]], u[ks[1]], u[ks[2]], u[ks[3]], "$%.2f" % cost if cost is not None else "n/a")
        if tasks > 0:
            line += " | per accepted task: input %d, cache_read %dk, output %d, cost %s" % (u[ks[0]] // tasks, u[ks[2]] // tasks // 1000, u[ks[3]] // tasks, "$%.2f" % (cost / tasks) if cost is not None else "n/a")
        print(line)
    if tasks > 0: print("  all models: est cost %s%s, per accepted task %s" % ("$%.2f" % total, "" if known else " (without n/a models)", "$%.2f" % (total / tasks)))

# Price table (USD per million tokens), the one place for cost estimates. Estimate from public list prices, dated; check before relying on it.
# Matched by family name in the model id; a model without a match shows cost "n/a", never 0. Order: input, cache_write, cache_read, output.
PRICES_DATE = "2026-11-19"
PRICES = {"opus": (15.0, 18.75, 1.50, 75.0), "sonnet": (3.0, 3.75, 0.30, 15.0), "haiku": (1.0, 1.25, 0.10, 5.0)}

def price_of(model):
    for fam, p in PRICES.items():
        if fam in model.lower(): return p
    return None

def est_cost(per_model):
    """Estimated USD of all models from the price table (TASK-320: weighted cost, cache read 0.1x of input, write 1.25x, output 5x for Sonnet); None when any model is not in the table."""
    ks = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    total = 0.0
    for name, (_, u) in per_model.items():
        p = price_of(name)
        if not p: return None
        total += sum(u[k] * c for k, c in zip(ks, p)) / 1e6
    return total

def by_model_report(per_model, tasks):
    print("tokens per model (cost estimate from the price table in context-report.py, dated %s, USD per MTok; 'n/a' = model not in the table; 'unknown' = records without model info):" % PRICES_DATE)
    total, known = 0.0, True
    for name, (turns, u) in sorted(per_model.items(), key=lambda kv: -kv[1][1]["output_tokens"]):
        ks = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        p = price_of(name)
        cost = sum(u[k] * c for k, c in zip(ks, p)) / 1e6 if p else None
        if cost is None: known = False
        else: total += cost
        line = "  %s: turns %d, input %d, cache_write %d, cache_read %d, output %d, est cost %s" % (name, turns, u[ks[0]], u[ks[1]], u[ks[2]], u[ks[3]], "$%.2f" % cost if cost is not None else "n/a")
        if tasks > 0:
            line += " | per accepted task: input %d, cache_read %dk, output %d, cost %s" % (u[ks[0]] // tasks, u[ks[2]] // tasks // 1000, u[ks[3]] // tasks, "$%.2f" % (cost / tasks) if cost is not None else "n/a")
        print(line)
    if tasks > 0: print("  all models: est cost %s%s, per accepted task %s" % ("$%.2f" % total, "" if known else " (without n/a models)", "$%.2f" % (total / tasks)))

RULE_ID = re.compile(r"\bR-[A-Z][A-Z-]+[A-Z]\b")

def utc_since(since): return transcripts.utc_since(since, "context-report")

def project_dirs(): return transcripts.project_dirs()

def project_dirs():
    """This project's transcript folders: the main checkout's plus its worktrees' (<main>--claude-worktrees-*); also when run from a worktree. TASK-220."""
    base = os.path.expanduser("~/.claude/projects/")
    main = re.sub(r"[^A-Za-z0-9]", "-", os.getcwd()).split("--claude-worktrees-")[0]
    return [base + main] + sorted(glob.glob(glob.escape(base + main) + "--claude-worktrees-*"))

def main():
    args = sys.argv[1:]
    since = utc_since(args[args.index("--since") + 1]) if "--since" in args else ""
    until = utc_since(args[args.index("--until") + 1]) if "--until" in args else ""
    by_model = "--by-model" in args
    tasks = int(args[args.index("--tasks") + 1]) if "--tasks" in args else 0
    brief, cost, main_only = "--brief" in args, "--cost" in args, "--main-only" in args
    pos = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--since", "--until", "--tasks"))]
    dirs = [pos[0]] if pos else project_dirs()
    d = ", ".join(dirs)
    files = sorted(f for x in dirs for f in glob.glob(glob.escape(x) + "/**/*.jsonl", recursive=True))
    if main_only: files = [f for f in files if "/subagents/" not in f]
    if not files:
        print("not evaluable: no transcripts in", d); return 0
    tool_calls = user_msgs = 0
    tot, sess, by_tool, cnt, offenders = collections.Counter(), [], collections.Counter(), collections.Counter(), []
    rules, skills, docs = collections.Counter(), collections.Counter(), collections.Counter()
    models, efforts = collections.Counter(), collections.Counter()
    per_model = {}
    main_sess = []  # (cache_read, followed or None) per main transcript
    def size(c):
        if isinstance(c, str): return len(c)
        if isinstance(c, list): return sum(len(x.get("text", "")) if isinstance(x, dict) else len(str(x)) for x in c)
        return len(str(c))
    def label(n, i):
        if n == "Bash": return "Bash:" + " ".join((i.get("command") or "").split()[:2])[:30]
        if n in ("Read", "Edit", "Write"): return n + ":" + os.path.basename(i.get("file_path", ""))
        return n
    for f in files:
        turns, u, pend, items, events = 0, collections.Counter(), {}, [], []
        for line in open(f, encoding="utf-8", errors="replace"):
            try: r = json.loads(line)
            except ValueError: continue
            m = r.get("message") if isinstance(r.get("message"), dict) else {}
            ts = str(r.get("timestamp", ""))
            if since and ts[:19] < since: continue
            if until and ts[:19] > until: continue
            if main_only and r.get("isSidechain"): continue
            if r.get("type") == "assistant":
                turns += 1
                models[str(m.get("model", "?"))] += 1
                mname = str(m.get("model") or "unknown")
                if mname == "?": mname = "unknown"
                pm = per_model.setdefault(mname, [0, collections.Counter()]); pm[0] += 1
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"):
                    pm[1][k] += (m.get("usage") or {}).get(k, 0)
                if r.get("effort"): efforts[str(r.get("effort"))] += 1
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens"):
                    u[k] += (m.get("usage") or {}).get(k, 0)
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        n, i = b.get("name", "?"), b.get("input") or {}
                        tool_calls += 1
                        pend[b.get("id")] = (n, i)
                        cmd = i.get("command") or "" if n == "Bash" else ""
                        ci = commit_ids(cmd) if cmd else None
                        if ci is not None: events.append(("commit", ci))
                        if "RULE:" in cmd or "ID=R-" in cmd or ":START" in cmd:
                            rules.update(set(RULE_ID.findall(cmd)) - {"R-INDEX"})
                        if n == "Skill": skills[str(i.get("skill", "?")).split(":")[-1]] += 1
                        p = i.get("file_path", "") if n == "Read" else ""
                        sm = re.search(r"\.claude/skills/([^/]+)/SKILL\.md", p)
                        if sm: skills[sm.group(1)] += 1
                        if re.search(r"(ADVANCED|XL|GLOSSARY|ARCHITECTURE|PITFALLS|NEXT_RETRO|LEARNINGS|HANDOFF)\.md$|docs/agent/stacks/", p): docs[os.path.basename(p)] += 1
            elif r.get("type") == "user" and not r.get("isMeta") and not r.get("isSidechain") and "/subagents/" not in f and (isinstance(m.get("content"), str) or any(isinstance(b, dict) and b.get("type") == "text" for b in m.get("content") or [])):
                user_msgs += 1   # typed by the user (tool results and subagent records excluded); a human-effort proxy
            if r.get("type") == "attachment" and NOTICE.search(json.dumps(r)): events.append(("notice", None))
            if r.get("type") == "user" and isinstance(m.get("content"), list):
                for b in m["content"]:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        if NOTICE.search(json.dumps(b.get("content"))): events.append(("notice", None))
                        n, i = pend.get(b.get("tool_use_id"), ("?", {}))
                        items.append((turns, size(b.get("content")), label(n, i), n))
        for t, s, lb, n in items:
            by_tool[n] += s; cnt[n] += 1; offenders.append((s / 4 * (turns - t), s, lb, turns - t))
        if turns: sess.append((os.path.basename(f)[:8], turns, u))
        if turns and "/subagents/" not in f: main_sess.append((u["cache_read_input_tokens"], followed(events)))
        tot.update(u)
    if not sum(tot.values()):
        print("not evaluable: no usage data (format changed?)"); return 0
    if by_model:
        by_model_report(per_model, tasks); return 0
    if cost:
        ec = est_cost(per_model)
        print("turns=%d tool_calls=%d cache_read=%d output=%d est_cost_usd=%s" % (sum(s[1] for s in sess), tool_calls, tot["cache_read_input_tokens"], tot["output_tokens"], "%.2f" % ec if ec is not None else "n/a"))
        return 0
    if brief:
        crs = sorted(c for c, _ in main_sess); fl = [x for _, x in main_sess if x is not None]
        med = (crs[len(crs) // 2] if len(crs) % 2 else (crs[len(crs) // 2 - 1] + crs[len(crs) // 2]) // 2) if crs else 0
        print("sessions=%d turns=%d cache_read=%d cache_write=%d output=%d max_session_turns=%d user_msgs=%d models=%s effort=%s cache_read_median_session=%d top_session_share=%d notices=%d notices_followed=%d" % (len(sess), sum(s[1] for s in sess), tot["cache_read_input_tokens"], tot["cache_creation_input_tokens"], tot["output_tokens"], max([s[1] for s in sess] or [0]), user_msgs, ",".join(k for k, _ in models.most_common(3)) or "?", ",".join(k for k, _ in efforts.most_common(3)) or "?",
              med, round(100 * max(crs) / sum(crs)) if crs and sum(crs) else 0, len(fl), sum(fl)))
        return 0
    if since or until: print("window (UTC): %s .. %s" % (since or "start", until or "now"))
    print("transcripts: %d, assistant turns: %d" % (len(files), sum(s[1] for s in sess)))
    print("tokens: fresh_in %d | cache_write %d | cache_read %d | output %d" % (tot["input_tokens"], tot["cache_creation_input_tokens"], tot["cache_read_input_tokens"], tot["output_tokens"]))
    ec = est_cost(per_model)
    print("estimated cost (price table, weights cache read/write/output): %s" % ("$%.2f" % ec if ec is not None else "n/a (model not in table)"))
    turns_all = max(sum(s[1] for s in sess), 1)
    print("avg context carried per turn (cache_read/turn): %dk tokens" % (tot["cache_read_input_tokens"] / turns_all / 1000))
    print("\nlongest sessions by cache_read (session length is usually the biggest lever):")
    for sid, t, u in sorted(sess, key=lambda x: -x[2]["cache_read_input_tokens"])[:5]:
        print("  %s turns %d cache_read %.1fM output %.0fk" % (sid, t, u["cache_read_input_tokens"] / 1e6, u["output_tokens"] / 1e3))
    print("\ntool result volume (chars, count):")
    for n, s in by_tool.most_common(6): print("  %s %d %d" % (n, s, cnt[n]))
    allc = sum(o[0] for o in offenders) or 1
    print("\nbiggest carried tool results (size/4 x later turns); estimated share of all cache_read: %.0f%%" % (100 * allc / max(tot["cache_read_input_tokens"], 1)))
    for e, s, lb, after in sorted(offenders, reverse=True)[:10]:
        print("  %.1fM tok-turns | %d chars | %s | %d turns after" % (e / 1e6, s, lb, after))
    print("\nusage of optional material (retro: use deliberately, keep, or remove):")
    known = set()
    for f in ("docs/agent/OPERATING_MODEL.md", "docs/agent/ADVANCED.md", "docs/agent/XL.md"):
        if os.path.exists(f): known |= set(re.findall(r"<!-- RULE:(R-[A-Z-]+):START -->", open(f, encoding="utf-8").read())) - {"R-INDEX"}
    print("  rules loaded by ID:", dict(rules.most_common()) or "none")
    if known: print("  rules never loaded:", ", ".join(sorted(known - set(rules))) or "none")
    avail = set(os.listdir(".claude/skills")) if os.path.isdir(".claude/skills") else set()
    print("  skills used:", dict(skills.most_common()) or "none")
    if avail: print("  skills never used:", ", ".join(sorted(avail - set(skills))) or "none")
    print("  docs read:", dict(docs.most_common()) or "none")
    return 0

if __name__ == "__main__":
    sys.exit(main())
