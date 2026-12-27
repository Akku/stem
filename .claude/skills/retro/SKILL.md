---
name: retro
description: Run a short process retrospective for the agentic harness - turn measured evidence, task learnings, skill feedback and an independent read of the raw data into a few testable process changes, and check last retro's changes for effect. Use when session start reports "RETRO DUE", after a milestone, a run of related tasks, recurring friction, or for the first retro of a new project.
---

# Retro

Rules: `R-RETRO`, `R-LEARNING` (`docs/agent/OPERATING_MODEL.md`), `R-MEASUREMENT` (`docs/agent/ADVANCED.md`), loaded by ID (AGENTS.md). Read no other files in full except the ones this skill names.

**Stage.** *Light* (default, e.g. after "RETRO DUE" or recurring friction): the sections up to *Close*. *Full*: also read `full-stage.md` (next to this file) and do its sections, when a milestone was completed, a STEM update was adopted, about 20 or more tasks have passed since the last retro, or the user asks. No retro notes yet means the first retro: also do "First retro". Name the stage first.

**Guided run.** `python3 scripts/retro-run.py start --stage light|full [--flag milestone-completed]` (resume: `status`). `docs/agent/retro-steps.json` lists the steps, their stage, kind and required evidence; this skill says how to do each (`ref` names its section). Technical steps: `retro-run.py run <step>`; analysis and decision steps: `done <step> --evidence <result> --ref <task/commit/file>`; only the user may waive a step: `waive <step> --reason <why> --author-said "<their words>"` (never on your own proposal). `finish --adopted N --signals N` fails while a step is open, blocked, stale or undecided, stores the result (0/0 doubles the due threshold) and prints the run's cost line. A changed step file or referenced skill section makes the step's evidence stale; only the user may keep it (`revalidate --note <why unaffected> --author-said "<their words>"`).

## STEM version
Every retro (light too): `retro-run.py version-check`. It stores source, time and result; offline or unreachable counts as blocked, never as current. A newer version: read its `CHANGELOG.md` entries, show the user the changes and let them choose (question form: "Classify each" in *Pick*) `decide --choice update|keep --note <reason>`; never update unasked (`stem-update` does the update as its own task). Results that depend on changed instructions are rechecked after an update.

## Extra topics
Run `python3 scripts/retro-topics.py` (second retro on the same day: `--retro YYYY-MM-DDb`). It records its output in `docs/agent/retro-topics-state.json` (commit it with the notes) and prints topics with reason and guiding question: at most 2, due triggers and signals first, plus one open question. `ASK ONCE` lines: ask the user and store the answer with the printed command. If the user refuses `linter` or `documentation`, record it with the `--decline` command of the topic. They are topics of *Pick*, exempt from its limit; each ends as a decision, a task, or a dropped item with a reason. Catalog: `docs/agent/retro-topics.json` (additions: `retro-topics.local.json`). Exit 2 or an error: say so, continue without.

## User input
Tell the user once, at the start of every retro (one short message, no question), that they can give problems, ideas or hints for the retro at any time: when calling it, during it, or afterwards. Do not ask for comments on explanations or questions; they are part of what the user may add. Record what the user says verbatim in the retro notes under "User view" (also what arrives after the notes are written). Use it as evidence and as the topics' tie-breaker; never block on it.

## Measure
Steps in order:
1. `python3 scripts/context-report.py` (numbers only; check the session-length hypothesis in `R-BATCHING`; unknown format = "not evaluable"). For a metric starting after a change add `--since <time>` (local `YYYY-MM-DD HH:MM` or ISO with `Z`) and check the printed UTC window.
2. `python3 scripts/metrics-explorer.py` writes `.agent-logs/metrics-explorer.html` (offline, numbers and task titles only). Give the user its path to explore cost, time, tokens and quality by period, milestone, task and model; commit the updated `docs/agent/metrics-history.json` with the retro notes.
3. `scripts/retro-metrics.sh [since]` if it exists. Second retro on the same day: pass the commit time of the first notes file and add a `## Second retro HH:MM` section to that day's notes file.
4. Read `docs/agent/NEXT_RETRO.md` (every section is input), `Learning:` lines in recent task notes (`backlog search "Learning:" --plain --max-count 1000`; Backlog.md 2.0 otherwise stops after 50 hits), `git log --oneline -30`.
5. Failed or long CI runs only via `scripts/run.sh`.
- **Silent inefficiency:** from "biggest carried results" and the commit/task record list up to 3 things that worked but were costly or repeated (large output carried for many turns, a command or step redone, a detour without a `Learning:` note, rework after release such as a retag, revert or rename, with its cause); per item name a cheaper way. These are topics even without a `Learning:` line.
- **Unverified evidence:** list Done tasks whose notes say "not yet run / exercised / tested", unchecked acceptance criteria in open tasks, and claims resting on a desk check or simulation. Grade each: *run* (on the target), *simulated* (stand-in), *static* (read only). Report a metric in the notes: count and share of weak items and what they have in common. List individually only items without owner or follow-up; omit what the user accepted at release. No per-item triage with the user, who decides only on a pattern (e.g. a missing test tool). This, not the cost numbers, is the main risk view. Also count: review waivers (DoD#4) with reason category, ACs graded E1, and defects that an independent review found but the derived defects count (git fix commits) did not show; name every defect class that appeared in 2 or more tasks (e.g. dangling references) with a testable change.
- **Unrecorded decisions:** lasting decisions of this period (what `R-DECISION` names) in task notes or the user's input without a record in `backlog/decisions` get a record or a reason to drop.
- **Cost series:** write `Series: <date> | tasks | turns/task | cache_read/task | output/task | models+effort | first-to-last commit span | handoff commits per task | waiting on user (unpushed commits, oldest day; ACs marked [user]: n, oldest days) | share of commits without task ID | escaped defects (count from the metrics line) | notices followed (n/total, from the `session length` line) | largest session share` in the notes, copied from the metrics output (STEM projects: `scripts/retro-metrics.sh --repo <path> [since-date]`), compare with all earlier `Series:` lines and state the total task count behind the trend. Append the cost line of `retro-run.py finish` as `retro cost: <stage> turns=.. tool_calls=.. cache_read=.. output=..`.

## Usage probes
Every retro (light too; `docs/agent/PROBES.md`). Five parts, record `Probes: set=N fired=N orphans=N falsely-confirmed=N` in the notes (falsely confirmed = the log line exists but the feature did not do what the AC says; check by sampling the `at` location):
1. **Close what fired.** `python3 scripts/probe.py report` and `python3 scripts/probe.py stray`. For each fired probe: add the evidence line, tick the AC, remove marker AND `probe.py fire` call in one commit. A `stray` entry is a call whose AC is already closed or lost its marker: remove the call.
2. **Orphans.** `python3 scripts/probe.py orphans`. For each (open 10 sessions without a firing) remove call and marker in one commit and tell the user in one line each that the probe was dead or unreachable (the AC stays open or is reworded).
3. **Set new probes (default, no question, no extra task).** Take the waiting tasks: `Wait:` line or label `waiting`, and To Do or In Progress tasks with partly ticked ACs (`backlog task list -s "To Do" --plain --max-count 1000` and `-s "In Progress"`; read their unchecked ACs). Per unchecked AC that a script, hook, skill step or command can observe in a real session (not wording, design, decisions, nothing marked `[user]`): add `[probe: TASK-n#k]` at the end of the AC line and exactly one `python3 scripts/probe.py fire TASK-n#k --at <file:place>` call at the place that proves the use. Commit it under that task's ID (`TASK-n: usage probe for AC#k`) with one notes line in the task. Product code only in the worktree (`scripts/local/product-worktree.sh`, harness projects); a task that is Done keeps the AC open by the probe allowance. No usable place for a call: list the AC in the notes with the reason instead.
4. **Waiting on outside events.** `python3 scripts/wait-check.py --manual` lists tasks whose event no command can detect, with the date since when. Check each yourself where you can (e.g. a third-party release); ask the user about the rest in one message (happened, keep waiting, drop?). Happened: remove the `Wait:` line and the label `waiting`. Record `Manual waits: n, oldest <days>` in the notes. No output: nothing to do.
5. **Default profile.** Once at least 80 % fired and none was falsely confirmed, the light profile may be offered as the setup default (separate task).

## Unattended analysis
After a Tron run, `docs/agent/tron/RETRO-<run>.md` may exist (see the Tron mode rule, unattended retro). Read it as one input to *Pick*: its failures and proposals are evidence to weigh, not decisions. It produces no waivers; the user decides here as always.

## Start context
Every retro: `python3 scripts/start-context.py report` (median start context per session, trend; numbers only; compare a change with `--compare <time>`, same model only). Write the median into the retro notes next to `Series:`. In the **second or third retro** (once, unless the user asks again) read `start-context.md` (next to this file) and run its dialog.

## Check last changes
For each adopted change compare its metric with the data and name the evidence grade (`R-MEASUREMENT`). For cost-carrying rules use the entry in `docs/agent/EXPERIMENTS.md`: metric per accepted task against the stored baseline and the preset threshold, with confounders (models and effort appear in `scripts/retro-metrics.sh` output). Say "effective" only from grade G2; below that write "indication" and tighten, extend or drop the change. Implemented is not effective. **Expired checks** (`R-LEARNING` "New checks expire"): list every check, hook, blocker or required note line whose expiry has passed (`git grep -n 'expires'` over `docs/agent` and `scripts`), give its catches against cost, and ask the user per check (question form: "Classify each" in *Pick*): renew with a new expiry, reduce to a notice, or remove. Also check the experiment lines changed since the last retro: each started experiment names threshold and stop budget (`docs/agent/EXPERIMENTS.md`, entry format), and a decision was taken at or before the stop budget.

## Skill review
For each skill used since the last retro (usage in the `context-report.py` output) read the `Learning: skill <name>` lines and ask: did the run follow the skill's steps, where did it deviate, what was missing or unnecessary? Each concrete finding becomes a topic (improve the skill via a normal task). Skills never used: see "Optional and advanced practices" in `full-stage.md`.

## Pick
Gather topics from *Measure*, *Check last changes*, *Skill review*, the user's input and the full stage, each with evidence (task ID, commit, run). Pick at most 3 (light) or 3-5 (full), not counting *Extra topics*. Classify each: Adopt / Experiment / Defer / Discard / Promote (see `R-LEARNING`). **Every decision question to the user** (this one, and each other question in this skill) must be answerable from its text alone: per item state what it is, why it is up for decision and what each choice leads to; a task ID or commit may accompany but never replaces this. Prefer what a machine enforces (check, hook, script, test) over new written rules; a rule costs context in every session.

## Record and implement
For each adopted change write the change, where it lives (one authoritative location, no copies), the problem it solves, a **metric** and the date or retro at which to check it; mark it *implemented*, never *effective* until a later retro shows it. Every changed skill or rule gets a first-use check: the next retro reports "used / not used". Every action item worth doing becomes a Backlog task (description starting with the `Intent:` line incl. `effect for you`, `R-LIFECYCLE` 1.1; acceptance criteria, metric) without asking again (exception to `R-LIFECYCLE` 1.7: the user started the retro); the user sets priority. Changes done in a few minutes are implemented directly and noted. Problems only the user can solve (e.g. release timing) are noted, not tasked. Write the notes to `docs/agent/retros/YYYY-MM-DD.md` (exactly this name; session start counts tasks since its commit). Remove resolved items from `NEXT_RETRO.md` and add there what the next retro must check (pointers to the metric or task, not copies); keep retro-created tasks visible until done.

## Close
After the notes are written.
- **Promote check:** run `scripts/promote-check.sh`. If it lists items, recommend the `promote-learning` skill for them in one line each: it sends the pattern to STEM as a public, anonymized pull request, so other projects get the improvement. The user decides; mark a promoted item `promoted <PR link>`.
- **Field report (offer, never send unasked):** read `field-report.md` (next to this file) and follow it.

**First retro** (no `docs/agent/retros/` notes yet): also work through the `First retro` section of `NEXT_RETRO.md`, then delete that section.

Output to the user: decisions needed, changes made, and every open criterion, in as few lines as the content allows.

If a step did not fit or you deviated from it: `Learning: skill retro: <what> -> <change>` in the task notes.
