# Advanced rules (load only when needed)

Same ID mechanism as `OPERATING_MODEL.md`: `sed -n "/<!-- RULE:${ID}:START -->/,/<!-- RULE:${ID}:END -->/p" docs/agent/ADVANCED.md`

| Rule ID | Load when |
| --- | --- |
| `R-PARALLEL` | running coding agents in parallel |
| `R-MEASUREMENT` | measuring process cost/effectiveness |
| `R-ROUTING` | choosing provider/model or local worker |
| `R-TRON` | Tron mode (optional module): rule is in `docs/agent/TRON.md`, not here |

<!-- RULE:R-PARALLEL:START -->
## 14. Parallelism and worktrees

Use multiple coding agents only when there are genuinely independent workstreams.

When parallel coding is justified, isolate workers with Git worktrees or equivalent checkouts.

Do not parallelize tasks that heavily overlap in files, state, or architectural decisions. The coordination and merge cost usually cancels the apparent speedup.
<!-- RULE:R-PARALLEL:END -->

<!-- RULE:R-MEASUREMENT:START -->
## 17. Measurement: use an evidence ladder, not telemetry by default

Continuous per-task measurement can easily cost more attention and infrastructure than it saves.

Use the lightest evidence source that can answer the current process question.

### Level 0 — no extra measurement

Use existing build/test results, Backlog.md history, commits, CI, and normal task evidence.

### Level 1 — cheap process observations

Capture notable learning points when they occur. Examples of observable efficiency evidence include avoided full-log loads, fewer repeated file reads, shorter handoffs, successful session continuation, or removal of duplicated rules.

These are indicators, not proof of token savings.

### Level 2 — retrospective sampling

At retro time, inspect a representative sample of recent tasks/batches plus already-available usage/session data. Do not require agents to manually transcribe telemetry.

### Level 3 — targeted experiment

When there is a concrete unresolved question, measure just what is needed for a limited period.

Examples:

- Does batching related tasks reduce tokens/cost per accepted task?
- Does independent Codex review catch enough material issues to justify its cost?
- Does compact log summarization materially reduce context usage without harming diagnosis?
- Is a full verification command too slow for the inner loop?

### Level 4 — continuous telemetry

Introduce persistent metrics only after recurring decisions would benefit from them and collection can be mostly automatic.

The principle is:

> Save cheap evidence continuously; measure continuously only when the economics justify it.

Plausible savings should be described as hypotheses until measured.

### Standard for cost-carrying rules

Rules that cost context in every session or change every session's behavior (content of `AGENTS.md`, default model and effort, session-length threshold, communication standard) deserve more than plausibility. Other changes keep the lighter ladder above. Observational data from small projects cannot prove cause and effect; this standard makes weak evidence visible and cheap to improve:

1. **Before the change** write an entry in `docs/agent/EXPERIMENTS.md`: hypothesis, metric and expected direction, threshold, check date, confounders to note (model, effort, task size, other changes at the same time). Decide threshold and metric *before* looking at the result.
2. **Baseline:** `scripts/retro-metrics.sh --snapshot` before the change; compare later per accepted task (absolute sums mislead when the amount of work differs).
3. **One cost-carrying change at a time** where practical; otherwise name the bundle and do not attribute the effect to one part. Per-task switchable rules can alternate between tasks (A/B).
4. **Metrics inform, they are not targets** (a number that becomes a goal stops measuring). Use a second view (quality: rework, failed checks, user feedback) next to cost.
5. **Evidence grades** in every statement and entry: **G0** anecdote; **G1** observed (data, no baseline); **G2** measured before/after with preset threshold, normalised, confounders noted, one project; **G3** replicated (G2 in two or more projects, or a real A/B). Say "effective" only from G2 (and treat one project as local); recommend to other projects (`promote-learning`) only from G2; make something a STEM default only with G3 or a clear mechanical reason. Below G2 write "indication".
<!-- RULE:R-MEASUREMENT:END -->

<!-- RULE:R-ROUTING:START -->
## 18. Provider/model routing and minimal local-worker preparation

Do not build routing infrastructure before there is enough volume to justify it. Roles are provider-neutral: Claude Code, Codex, and future agents can be swapped according to capability, cost, availability, and task risk.

**Default for newcomers and small/medium projects:** a mid-tier model at high effort (observed in the maintainer's small to medium projects: sufficient and clearly cheaper than the largest model; anecdotal, to be checked in the retro). Escalate model or effort only for a concrete reason and de-escalate afterwards; lower effort is fine for mechanical tasks. Name the reason in the task notes when escalating. Cost grows with model size, effort and session length (see `R-BATCHING`). Handing a complex task, batch or milestone to a larger model with more autonomy in its own session and branch: `handoff` skill step 6.

**Model for a new session (handoff, batch).**
- Keep the user's explicit model, version, effort and permission choices. A version is explicit only when the user names it for this start; in memory notes, `AGENTS.md` or old briefs it stands for the family only. Otherwise use the newest listed version of the chosen family. Write standing defaults without a version.
- **Effort follows the tier:** default (mid) tier `high`, larger tier `medium`; more only for a reason you name in the proposal. Exception: an XL coordinator runs at `high` (`docs/agent/XL.md`). Use the host's automatic review mode where supported. Preserve sandbox and approval limits.
- Set model and effort explicitly at every start: what you omit is inherited from the running session, including an outdated version. Hosts may ignore a model or effort above your own, so check the started session and correct it where the host allows.
- Without a model request choose the larger tier for a coordinator with more than two `size-M` tasks, a `size-L` task or another reason in `handoff` step 6. Otherwise choose the default tier, including for a single ordinary task. In a batch the coordinator dispatches to workers, reviews and decides. Route `size-M` to the default tier and `size-L` to the larger tier. The coordinator handles `size-S` or includes it in a related M worker brief. See `R-BATCHING` for dependencies and sequencing.
- Name target model and version, effort and mode when proposing a start. Use only controls the host offers. In Codex a linked worker may inherit the parent settings. State when a choice is unavailable or unconfirmed. Keep explicit requirements in the brief and use a manual start if they cannot be honored. Record observed settings separately from requested ones when reporting a test. The reminder classes below do not select a model.

**Model classes.** STEM's reminders are written for a mid-tier model. `scripts/session-start.sh` reads the model name from the agent's hook input (Claude Code: only at session start and not after `/clear`; Codex: every hook; other agents: none) and maps it through `docs/agent/model-classes.json` to a class: `standard` (default, also for every unknown model and for low effort) or `lean` (top-tier families). A line `Model class: lean` or `Model class: standard` under `Project specifics` in `AGENTS.md` overrides the table. For `lean`, session start prints one line: the size-S fast path also covers size-M (a point the task leaves undecided is still settled with the user before implementing), core rule 3 applies only when editing instruction files, core rule 5 and the tool-proposal sentence of rule 4 need no reminder, and the detach reminder hook stays silent. Rules that protect the user's money, control or security never depend on the class. The effect is a hypothesis until measured (`EXPERIMENTS.md`); no model names in rule text, only in the table.

Use stronger hosted models for ambiguity, architecture, high-risk changes, difficult debugging, or review where subtle reasoning matters. Use normal coding models for routine implementation. Cheap or local models are candidates only for bounded low-risk work.

### Local-worker eligibility

A local model is a good candidate when the work is:

- bounded in input and expected output;
- reversible;
- low-risk;
- free of architectural/product decisions;
- free of secrets or data that should not enter that runtime;
- either read-only or protected by deterministic validation before acceptance.

Useful examples include:

- classify a bounded list of files/symbols by likely relevance to a task;
- summarize a supplied diff, commit range, or selected log excerpt without deciding pass/fail;
- cluster already-captured test failures into likely duplicate/root-cause groups;
- draft release notes, changelog text, or documentation from supplied verified facts;
- propose candidate test cases from acceptance criteria for a stronger agent/human to select;
- perform tightly bounded mechanical documentation or test-fixture edits when an exact lint/test command validates the result;
- extract structured metadata from local documents for an indexing/RAG pipeline when schema validation exists.

Prefer a deterministic script instead of a local LLM when the transformation can be expressed reliably without inference.

Do not delegate by default:

- authentication/authorization/security decisions;
- migrations, destructive operations, persistence integrity;
- public API or compatibility decisions;
- architecture or product behavior decisions;
- final task acceptance, merge authority, or interpretation of ambiguous evidence.

### Minimal preparation

Start with policy, not a router. A project only needs a short local-worker section in this file describing eligibility, exclusions, the available local runtime(s), and a simple delegation contract:

```text
purpose/question
bounded inputs
allowed outputs/files
deterministic verification
stop/escalation condition
```

Do not add task labels, queues, model routers, or automation until repeated usage proves they would reduce total cost. If the existing Backlog.md setup already has suitable labels/metadata, they may be reused rather than inventing a new scheme.

Cross-model or cross-provider review is one optional way to reduce correlated mistakes, not a mandatory workflow.
<!-- RULE:R-ROUTING:END -->


---

## Local worker policy (minimal template)

Purpose: allow cheap/local models to perform bounded low-risk work without creating a routing platform.

## Eligibility

Delegate only when the task is bounded, reversible, low-risk, contains no prohibited secrets for the local runtime, and is either read-only or has deterministic validation before acceptance.

Good starter tasks:

- classify a supplied list of files/symbols by likely relevance;
- summarize a supplied diff/commit range/log excerpt;
- cluster already-recorded test failures;
- draft release notes/changelog/docs from verified facts;
- propose test cases from acceptance criteria;
- mechanical documentation/test-fixture edits with exact lint/test verification;
- extract structured document metadata where schema validation exists.

Use a deterministic script instead if inference is unnecessary.

Do not delegate security decisions, migrations/destructive actions, public API compatibility, architecture/product decisions, final acceptance, or merge authority.

## Delegation contract

```text
PURPOSE / QUESTION:
BOUNDED INPUTS:
ALLOWED OUTPUTS / FILES:
REQUIRED DETERMINISTIC VERIFICATION:
STOP / ESCALATE WHEN:
```

## Integration rule

Start manually. Do not add routers, queues, labels, or automated model selection until repeated use demonstrates a payoff. Reuse existing Backlog.md metadata if suitable instead of creating a parallel task taxonomy.

## 19. Local adaptations that survive a STEM update

Never edit a STEM-owned script for a local need; `stem-update` copies STEM-owned files. Use these routes, in this order:
1. **Status names** (other language or workflow): `statuses:` in `backlog/config.yml` (first = to do, second = active when there are 3 or more, last = done), or `scripts/local/status.conf` (`todo=`, `active=`, `done=`), or env `STEM_STATUS_TODO|ACTIVE|DONE`. Defaults To Do / In Progress / Done. Source: `scripts/lib/stem_status.py` (needs python3; without it the defaults apply). Not configurable on purpose: protocol lines (`Plan check:`, `Wait:`, `Intent:`) and ADR statuses.
2. **Local checks and extra numbers:** project-owned `scripts/local/check-backlog-extra.sh` (args = the task files, none = all; print problems, non-zero exit = problem), `scripts/local/session-start-extra.sh`, `scripts/local/retro-metrics-extra.sh` (arg = since). STEM scripts call them when present; `stem-update` never touches `scripts/local/`.
3. **A deliberate edit of a STEM-owned file** (what 1 and 2 cannot cover): list it in `scripts/local/deviations.txt`, one rule per line `<path> | present|absent | <fixed text>`, and run `bash scripts/check-deviations.sh` in your verification (exit 1 = an update overwrote it). `stem-update` reads the list (`--files`) and merges those files with `git merge-file` instead of copying.
4. **A second end status** (e.g. `Done` plus `Handed over`): `statuses:` knows only to do / active / done. Keep the extra status in `scripts/local/check-backlog-extra.sh` (rules such as open boxes or dependencies for it), `session-start-extra.sh` (counts) and `retro-metrics-extra.sh` (retro line); STEM's own numbers count it as open. Document it in the task of the update.
