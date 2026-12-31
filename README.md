<div align="center">

<img src="docs/assets/stem-header.jpg" alt="STEM" width="960">

**An Agile Agentic Coding Process Harness Layer**

**Version 2.12.0** · ![License](https://img.shields.io/badge/license-MIT-green) ![Claude Code](https://img.shields.io/badge/Claude%20Code-tested-green) ![Codex](https://img.shields.io/badge/Codex-tested-green)

[🇩🇪 Deutsch](README.de.md) · [Why](#why-stem) · [Evolution](#how-stem-evolves) · [For you?](#is-stem-for-you) · [Start](#get-started) · [How-to](#working-with-stem) · [Contents](#contents)

</div>

STEM is a template on the process layer of the harness to kickstart your project with things like alignment, vision, breaking the vision down and learning from your process so far. It sits on top of the coding agent you already use (preferably Claude Code) and only needs a medium model like Sonnet on high effort, as tasks get cut small. STEM also adds some necessary tools to support this process. Copy it as a template (or unzip it into your new project folder) to kickstart your agile project.

## Why STEM

**Humor-warning:** The name STEM is derived from the AI in the movie '[Upgrade (2018)](https://www.imdb.com/de/title/tt6499752/)'.

| Assumption | What STEM provides |
| --- | --- |
| People are bad at specifying requirements, and an agent fills the gaps with guesses. All too human. | **Alignment:** [Backlog.md](https://github.com/MrLesk/Backlog.md) holds vision, milestones and tasks. The SETUP helps install it, and the `alignment` skill interviews you so you avoid efficiently getting the wrong result. |
| Automation is more reliable than an agent interpreting prose rules. | **Determinism first:** scripts and hooks do what can be automated (session start, large-read minimization, logs only read punctually, etc.). Each rule lives in one place, so less interpretation by the LLM. |
| You know what you want to do now, but when you see the results, requirements always change. Right? | **Thin slices:** milestones (vertical slice, MVP, 1.0, ...); small tasks with acceptance criteria actually checked; batches of work get suggested to you. |
| Quality drops<sup>[1](https://arxiv.org/abs/2402.14848)</sup>, mood drops, mistakes eat more tokens when the context grows.<sup>[2](https://arxiv.org/pdf/2611.05306)</sup> | **Small sessions:** rules load only on demand, long logs/files are only grepped / peeked and stay out of the context. When context hits hard, the `handoff` skill is automatically recommended. Like any good AI would. It switches off MCP servers and skills you don't need. |
| Small sessions need to carry state over. Session compacting is lossy, makes full re-reads necessary. | **Continuity:** state only lives in files: backlog tasks, decisions, and short handoff notes. New sessions auto-generate after `handoff` and read state from well-organized files. |
| Agents do suggestions, but direction-decisions are still the human's. So the human needs all support it can get. | **Human work matters:** plain-language reports after each phase, questions with options and a recommendation, a direct link or command for everything you should check or decide. You stay in control. |
| An agent reports "done". But it's not. Better safe than sorry. | **Traceability:** every change is a task with a plan, acceptance criteria and recorded evidence; unproven criteria stay open. |
| The agent hates reflection if not prompted to. Do you? | **Continuous learning:** the harness evolves by suggesting the `retro` skill regularly, to reflect on stored questions using an independent reviewer and logged measures, problems and your input. You can even use `promote-learning` to improve this harness for everyone else. |

Docs for humans are English/German, agent instructions are English, and the agent talks to you in your language.

## How STEM evolves

STEM follows *evolutionary learning*: it changes in small steps, based on what happens in real use, not on one big plan. Five sources feed it:

- **Retros:** the `retro` skill is offered regularly. It looks at measured data, problems and your input. Each retro also takes the next few questions from a prepared set of reflection questions ([list](docs/agent/RETRO_TOPICS.md): rules, skills, context cost, new agent features and more), so every retro can uncover new improvements. Findings become small changes that a later retro checks.
- **Other projects:** projects built with STEM can send back what they learned (field reports, `promote-learning`), and they receive improvements through `stem-update`.
- **Dogfooding:** STEM is developed with STEM itself, in a separate project. Most changes are tried there first.
- **Cleanup:** retros measure how much context the work uses and which rules get loaded. Rules that do not pay off are merged or removed. The aim is fewer, better rules over time.
- **The wider LLM scene:** the maintainer follows the LLM and coding-agent community, tests new ideas for improvement and brings them into STEM where they help.

## Is STEM for you?

STEM is built for one person working with Claude Code on a project that spans many sessions, from medium size upwards. For small tasks and one-off scripts the workflow costs more than it brings: use the plain agent ([STEM or the plain agent?](#stem-or-the-plain-agent)). Teams with their own process, CI and review are not a fit.

<p align="center"><code>[ You ]──▶[ STEM ]──▶[ More YOU ]</code></p>

## Get started

1. [Download the ZIP](https://github.com/Akku/stem/archive/refs/heads/main.zip) and unzip it. Keep the whole folder, including hidden files.
2. Open that folder in your coding agent (for example the Claude desktop app, Code tab).
3. Paste this prompt, replacing the placeholder with your idea:

```text
Set up this project: follow SETUP.md. Work in my language and install anything that is missing yourself (I will approve the steps).

What I want to build is the following:
<your idea: what, for whom, what "done" looks like – a few sentences>
```

Answer the agent's questions and approve installation steps as needed. It sets up the tools, vision, milestones and first tasks with you. Never type passwords / secrets into a chat.

**Technical users:** click **Use this template** on GitHub, or clone the repository, then use the same prompt. [Detailed setup guide](START_HERE.md) for more help.

<details>
<summary>Agent and platform test status</summary>

Claude Code is tested in real use. Automated Codex CLI trials covered setup, skill discovery, alignment, task completion and context warnings with simulated token counts. Desktop trials on macOS covered setup and selected hooks. Codex Cloud and automatic recovery from a full context window remain unverified. See [Codex mechanics](docs/agent/CODEX.md) for prerequisites, session start, sandbox access and the context-warning fallback. DeutschlandGPT Code supports native startup and shell guard hooks in trusted projects after explicit file approval. The hook interface was tested on Desktop 0.17.1 on macOS; see [Hooks and guards](docs/agent/HOOKS.md).

macOS is tested. On other systems, agents or models the `port-check` skill adapts STEM as an overlay, measures it and reports the result (offered at session start).

</details>

See the [results page](docs/RESULTS.md) for three curves from using STEM on itself (dogfooding data, not a benchmark).

## Working with STEM

Patterns that work well in daily use (distilled from hundreds of real sessions). The short version: **the agent proposes, you steer with one letter.**

1. **Start with the state, not a briefing.** Open a new session and say *"Read the handoff and continue with TASK-12"*, or just *"What is next?"*. The session-start summary already shows branch, open tasks and the handoff; you never re-explain.
2. **Every change is a task.** Describe an idea in a few sentences and say *"create a task for this"* (a pasted prompt or field report works too). Work starts from the task, not from the chat. Open questions of yours become drafts, so nothing is lost.
3. **Answer in one letter.** The agent asks with options and a recommendation. Reply `a`, `1a, 2c` or *"as recommended"*; add a constraint when you have one (*"a, but show me the changed text first"*). Several questions at once are normal.
4. **Align before building anything unclear.** For a new or fuzzy feature ask for the `alignment` interview: one question at a time, you may stop at any point. Interface and module-boundary changes stay your decision.
5. **Ask *why*.** Challenge recommendations (*"what did this experiment assume?"*, *"what would you recommend without my preference?"*). STEM works best when you question it.
6. **Work in batches.** Say *"propose a batch"*. You approve related ready tasks once; the agent then works through them without further questions, each in its own session, with the model matched to the task size (small: mid-tier; large: strongest). With the batch you approve a handoff budget (expected session switches + 1, stored by `scripts/handoff-budget.py`); each automatic switch uses one, at 0 the agent only offers the prompt for the next session.
7. **End sessions with `/handoff`, start the next one fresh.** Do it at every task or milestone boundary and whenever the context warning appears. Small sessions stay accurate and cheap; state lives in the files. In Claude desktop the old session is archived once the next one has started and nothing in it waits for you.
8. **You approve what leaves your machine.** Ask to *"show me before pushing"*. Before a release, let the agent prepare changelog, version and tag and show them to you; you give the go.
9. **Run a retro every few tasks.** Tell it what annoyed you; friction becomes a small change that the next retro checks. Brought-back run reports and field reports are the best input.
10. **Parallel sessions are fine.** One session per task; do not intervene in a running one. Longer unattended work goes to [Tron mode](#optional-tron-mode-one-milestone-built-unattended).
11. **XL: the autonomous one-shot size.** For one large, coherent result say *"make this an XL mandate"*. The agent settles goal and limits with you in detail (at any point: *"from here on you decide"*); after your yes it cuts the work itself and builds without approval per task until nothing is left open and you accept the result.

## Optional: run Claude Code in a Docker sandbox

If you want Claude Code fully isolated from your computer, `scripts/sandbox.sh` runs it inside a Docker container. The project lives only in a Docker volume (no host mount); you need only Docker.

```bash
scripts/sandbox.sh new myproject      # clones the STEM template into a new sandbox and starts Claude
scripts/sandbox.sh new myproject --repo https://github.com/you/your-repo.git   # your own repo instead
scripts/sandbox.sh start myproject    # resume later; also: stop, export, reset, list
```

- **Login:** `ANTHROPIC_API_KEY` from your environment, or log in with your account inside (`/login`; kept in the sandbox volume; it belongs to this one sandbox, so each new sandbox asks again: use one sandbox for several projects (clone inside it) or set the API key).
- **Return path:** push to GitHub (set `GH_TOKEN` to a token scoped to this one repository; it is passed by name and never stored) or `scripts/sandbox.sh export myproject [dir]` (tar.gz and git bundle; default folder `~/stem-sandbox-exports`, never the current folder). The image contains `git` and `gh` (GitHub CLI, uses `GH_TOKEN`).
- **Network:** outbound open, nothing inbound. `--strict` allows only the Claude API, GitHub, npm and PyPI (`--allow HOST` adds more). `--port 8080` forwards a container port to localhost.
- **Image:** newest Ubuntu LTS at the time of the first start (`--ubuntu TAG` overrides; stored with the sandbox).
- **Limits:** projects that need Docker themselves do not work inside (no Docker socket pass-through, by design); Windows needs WSL2; the first start builds the image (a few minutes).

## Optional: Tron mode (one milestone, built unattended)

**Preview.** Tron builds the clearly specified part of a prepared milestone overnight in a sandbox and returns one list of what needs you. It does not build a whole milestone alone. Measured so far (7 fixture runs, 2 real runs on other projects): the 6-task fixture costs 0.21-0.30 USD per accepted task; the real runs cost 2.98-3.60 USD per accepted task, with 42-67 % of tasks blocked (mostly an environment the sandbox lacks, or stale half-done tasks) and 55-61 % needing a repair round. The independent evaluator is about 48 % of the cost and missed the one defect users found later (a feature not reachable in the UI). A third real run, after the fixes for the first two, ended complete (3 of 3 tasks accepted, 0 blocked, 1.16 USD per accepted task, no defects found by the user). Expect to prepare the milestone carefully and to answer blocked tasks yourself.

For an approved milestone you can let agent sessions work without you, in three phases. **Before:** the `tron` skill prepares the run with you (decision frame, invariants, acceptance scenario, budget) and `python3 scripts/tron.py check --milestone <id>` lists what is still missing. **During:** `scripts/tron.py run` works task by task on its own branch, checks each result with a gate and an independent evaluator, stops at your limits and never pushes, tags or merges. **After:** you read the report in `docs/agent/tron/`, answer the questions of blocked tasks and merge yourself. A run costs real money; run it in the sandbox with `--permission-mode bypassPermissions` (no permission prompt can stop the run; never a narrow tool allowlist). Off by default; ask the agent to turn it on. How to prepare, start, watch and read a run: [Tron guide](docs/TRON-GUIDE.md).

## Staying up to date

At the start of each session the agent checks (once per day) whether a newer STEM version exists and tells you. With your approval the `stem-update` skill reads the [changelog](CHANGELOG.md), picks what helps your project and merges it without overwriting your project-specific content. The `retro` skill checks STEM as well.

STEM releases use `MAJOR.MINOR.PATCH` version numbers; renames and removals come with migration notes in the changelog. Your project gets its own version, starting at 0.1.0, independent of the STEM version in `STEM_VERSION`: after a finished work package the agent proposes a patch, minor or major bump and applies it only with your approval.

## STEM or the plain agent?

Coding agents such as Claude Code or Codex work well on their own. STEM adds a workflow around them, and that workflow costs extra steps. A rough guide:

| Your situation | Plain agent | With STEM |
| --- | --- | --- |
| One-off script or quick prototype | Usually enough | Setup and task steps cost more than they bring |
| A project over many sessions | You re-explain the state or keep your own notes | Handoff note and state summary, read automatically in the next session |
| You have no technical background | You install and configure the tools yourself | The agent installs and explains the tools; one approval per installation step |
| You want to see what the agent did and whether it is done | You read the chat and the changes | A task with acceptance criteria and evidence; one check per task |
| You want your setup to improve over time | Changes happen ad hoc | Retros turn friction into rule changes; a retro every few tasks |
| A team with its own process, CI and review | The agent fits into your process | STEM's process would duplicate yours; not a fit |

Tested agents and platforms: see *Agent and platform test status* under [Get started](#get-started).

**Other approaches.** Several open-source projects add structure to coding agents too; strengths overlap.

- **Spec-first toolkits** (for example [Spec Kit](https://github.com/github/spec-kit), [OpenSpec](https://github.com/Fission-AI/OpenSpec)): strong at turning each change into an agreed spec, plan and tasks before code is written. STEM sharpens the idea once at setup and focuses on the project-wide loop of backlog, handoff and retro.
- **Skill libraries** (for example [Superpowers](https://github.com/obra/superpowers)): strong at engineering discipline per piece of work, such as design, test-driven development, review and verification. STEM does not prescribe these engineering steps; its focus is continuity across sessions.
- **Role-based agile methods** (for example [BMad Method](https://github.com/bmad-code-org/BMAD-METHOD)): strong at structured planning with role agents, a backlog and retrospectives; the closest to STEM. STEM is smaller and aims its guided setup at people without a technical background.

Based on each project's own documentation as of November 2026; these projects change quickly.

## Contents

<details>
<summary>Show all files</summary>

| File | Purpose |
| --- | --- |
| `START_HERE.md` / `STARTE_HIER.md` | Human guide (EN/DE) |
| `SETUP.md` | One-time setup procedure for the agent (deleted after setup) |
| `AGENTS.md` | Shared core rules (Codex and compatible tools) |
| `CLAUDE.md` | Thin adapter pointing to `AGENTS.md` |
| `.claude/skills/` | Skills: `retro`, `alignment`, `handoff`, `promote-learning`, `stem-update`, `port-check`; optional modules (chosen in setup): `market-analysis`, `tron` |
| `.agents/skills` | Link to `.claude/skills/` for shared Codex skill sources; Codex lists these skills natively (automated probe) |
| `dgpt.md`, `.deutschlandgpt/skills` | Adapter for DeutschlandGPT Code: pointer to `AGENTS.md` and link to `.claude/skills/` (one real run) |
| `.claude/agents/` | Agents: `seeker` (lean worker for research), `builder` (lean worker for implementation), `reviewer` (independent review without edit tools), `evaluator` (read-only judge of Tron mode runs), `planner` (read-only question sweep before a run), `doctor` (read-only diagnosis of a stalled task), `retro-analyst` (read-only analysis of a finished run), `ux-designer` (optional module, for projects with a UI) |
| `scripts/githooks/pre-commit`, `pre-push` | Guards for every agent: no confidential source documents or common secrets in a commit; no force push or remote branch deletion (activated during setup) |
| `STEM_VERSION`, `CHANGELOG.md` | STEM version this project is based on; what changed per version |
| `.claude/settings.json` | Claude Code: safe commands pre-approved, session-start hook |
| `LICENSE`, `CITATION.cff` | MIT (STEM), citation data; `.github/stem-check.py` + workflow check STEM itself |
| `scripts/check-backlog.sh`, `scripts/retro-metrics.sh`, `scripts/promote-check.sh` | Backlog consistency check (also in the pre-commit hook); measured evidence for retros; learnings ready to share with STEM |
| `docs/agent/stacks/` | Stack-specific notes, loaded only when the stack applies |
| `scripts/context-report.py` | Optional retro tool (Claude Code): where the context went, longest sessions; numbers only |
| `scripts/metrics-explorer.py` | Retro tool: writes an offline interactive HTML explorer of cost, time, tokens and quality (`.agent-logs/metrics-explorer.html`, template `metrics-explorer.html`); keeps per-session numbers in `docs/agent/metrics-history.json` (commit it); numbers and task titles only |
| `scripts/context-check.py` | Claude Code hook: warns when the context is large and a new session is due |
| `scripts/agent-logs.py` | Lists the subagents of a session from the local Claude Code and Codex logs: range (Claude Code only), finished or cut off, written files; for taking over an XL task from another tool or model |
| `scripts/handoff-budget.py` | Handoff budget of an approved batch: how many automatic session switches remain (`docs/agent/stem-config.json`) |
| `scripts/handoff-leftovers.py` | After a handoff: tells old leftovers from files in use, removes merged, clean, idle agent worktrees and branches |
| `scripts/hooks/manifest.json`, `scripts/hooks-sync.py`, `scripts/hooklib.py`, `docs/agent/HOOKS.md` | One source for the hooks: the manifest names every guard and its wiring per agent; the generator writes the agents' config files and the support table; the shared reader handles each agent's hook input |
| `scripts/review-lite.py` | Cheap second look at a task's code change by a small model (Claude Haiku, about one cent): starts on your computer and sends the code change, the task text and the review rules to Anthropic, single other code files when needed, never the whole project; folders per project in `docs/agent/stem-config.json`, findings are checked by the agent (`R-REVIEW`) |
| `scripts/run.sh` | Compact output for tests/CI/CLI (exit code preserved, full log in git-ignored `.agent-logs/`, `evidence:` pointer for task notes; uncited logs older than 30 days are pruned); `scripts/run_stats.py` records each run's time and reports runs that are far slower than usual |
| `scripts/sandbox.sh`, `docker/` | Optional: run Claude Code inside a Docker container (project only in a volume; `--strict` network mode) |
| `scripts/session-start.sh` | Session start summary (branch, changes, tasks, handoff); changes no project files, `STEM_OFFLINE=1` for no network |
| `docs/agent/OPERATING_MODEL.md` | Rules with stable IDs (`R-*`), loaded selectively |
| `docs/agent/AGENT_NOTICES.md` | How an external tool leaves notices for the next session |
| `docs/agent/model-classes.json` | Which model families get the shorter `lean` reminders at session start; every other model gets the full rules |
| `docs/agent/ADVANCED.md` | Rarely needed rules (parallelism, measurement, routing, local models) |
| `docs/agent/XL.md` | Rule `R-XL`: a large undertaking as one mandate with delegated decisions (label `size-XL`) |
| `docs/agent/TRON.md` | Tron mode rule `R-TRON` (module `tron`) |
| `docs/TRON-GUIDE.md` / `docs/TRON-GUIDE.de.md` | Tron mode user guide (EN/DE) |
| `docs/agent/EXPERIMENTS.md` | Hypotheses, metrics, baselines and evidence grades for cost-carrying rules |
| `docs/agent/NEXT_RETRO.md` | Everything the next retro needs in one place: due checks, observations, first-retro items |
| `docs/agent/RETRO_TOPICS.md` | The reflection questions each retro takes from the catalog, how they are picked and how to change them |
| `docs/agent/PITFALLS.md` | Growing list of technical pitfalls |

</details>

## Contributing

Please contribute proven learnings via pull request (pattern: problem, pattern, applicability, evidence – see the `promote-learning` skill). No project or company internals, no credentials – this repository is public. Details and checklist: [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits and license

STEM is created and maintained by Tim Dellas ([akku](https://github.com/Akku)) and contributors. It is released under the [MIT license](LICENSE): free to use, copy and adapt, including commercially. The only condition is to keep the copyright notice and license text with copies or substantial portions. If STEM helps your work, a mention or a star is appreciated; citation data is in [CITATION.cff](CITATION.cff).
