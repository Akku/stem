# Codex mechanics

Read `AGENTS.md` first; shared rules remain in `OPERATING_MODEL.md` under their rule IDs. These notes describe Codex-specific mechanics, not another set of project rules. Claude Code keeps its existing settings, hooks and skill sources.

## Prerequisites and session start

Provide Git, Bash and the project's Backlog.md CLI on the command PATH; Node.js and npm are needed to install Backlog.md. Python 3 is needed for STEM maintenance checks and optional Python scripts. Availability in a setup shell does not prove availability in a fresh task. Start the Codex task in the project checkout so its instructions and `.agents/skills` can be discovered there.

For a new project, use the guided start in `START_HERE.md`. When maintaining the STEM template itself, leave its `Setup status: TODO` and `SETUP.md` intact; they are shipped project-setup instructions.

Claude's `.claude/settings.json` hooks and permissions are not imported into Codex. When no session-start output was injected, run once from the project root:

```bash
STEM_OFFLINE=1 scripts/session-start.sh
```

`STEM_OFFLINE=1` suppresses the optional session-start network queries; omit it when those queries are wanted. It does not restrict other commands. Session start reports state; it does not install missing tools or repair the environment.

## Review project hooks

In a fresh ZIP outside a Git working tree the generated hook commands cannot resolve the repository root until setup initializes Git. Run the session-start fallback above from the extracted folder. Check hook approval in that project after setup, even if a different checkout already has trusted hooks.

Folder trust and hook trust are separate. In a terminal at the project root, start `codex`, enter `/hooks` and inspect the source and command for each project hook. Only the user decides which to trust. Recheck new or changed definitions after updates. A configured or enabled hook can still be untrusted. Start a fresh conversation and check for the session summary before relying on automatic checks. If the CLI is unavailable or trust is unclear, use the manual commands here.

## Skills and context

`.agents/skills` links to the same sources in `.claude/skills`. A readable `SKILL.md` proves file access only. To claim native skill discovery, observe the project's skill in Codex's native skill listing and, where supported, invoke it by name. An automated probe run (STEM development, codex-cli 0.166.0) observed fresh-project setup and the project skills in Codex's native skill listing; it read `SKILL.md` files rather than invoking skills through the UI. A later shell `cd` does not prove the task's startup skill catalog was refreshed.

`.codex/hooks.json` runs `scripts/context-check.py` on `UserPromptSubmit` and after Bash or `apply_patch` via `PostToolUse`. It reads the latest available `token_count` from `transcript_path`. A tool result may only be reflected in a later usage record. Automatic checks share warning levels with `scripts/run.sh`. During batches, run `python3 scripts/context-check.py --auto` at task boundaries (`R-BATCHING`). It looks up the log via `CODEX_THREAD_ID`. Do not invent a token count or treat the session-start handoff-size warning as a context-window warning.

`.codex/hooks.json` also wires two `PreToolUse` hooks on shell commands: `scripts/large-read-warn.py` (note before a whole-file `cat` of a large file) and `scripts/deny-guard.py` (refuses destructive git commands, `--no-verify`, and reads of `.env` files or SSH keys; the same list Claude Code denies in `.claude/settings.json`). Both are covered by fixture tests and were observed once in a CLI run (codex-cli 0.166.0): the note reached the model and the refused command did not run. The Desktop trial exercised the deny guard only. Neither shell hook handles `apply_patch`.

A broken deny guard refuses the command instead of letting it through. A crash inside the guard ends with exit 2 and a reason, in every version. A guard that cannot even start (syntax or import error, no `python3`) is caught by `onFailure: "block"`, which needs Codex CLI 0.173.0 or newer: 0.172.0 accepts the field without a warning, ignores it and runs the command. The large-read warning never blocks. While the guard is broken, every shell command is refused: repair the script with `apply_patch` or switch the hook off in `/hooks`; `deny_guard: false` only works while the script still runs. On native Windows the hook command (sh syntax) cannot run, so `commandWindows` is `exit 0` and the guard is inactive there instead of blocking everything (not tested on Windows; WSL uses the sh command). Checked on macOS with 0.179.0 and 0.172.0, real CLI with a simulated model; the Desktop app was not checked. The wiring comes from `scripts/hooks/manifest.json` (`docs/agent/HOOKS.md`). Review new or changed hook definitions in the CLI with `/hooks`.

## CLI trial on 2026-12-14

In an isolated CLI 0.166.0 run with simulated token counts, the model received one notice per level during five tool calls without another prompt. The test added and deleted disposable files. Post-tool warnings cannot prevent edits. No patch blocking or compaction hooks are installed. Desktop delivery of the new warning remains unverified.

## Desktop trial on 2026-12-14

The macOS trial used ChatGPT app 26.1209.41427, runtime 0.177.4 and a fresh archive of STEM commit 5b1632e. The first chat ran the manual fallback, completed setup and left an alignment question for the next chat. Both the PATH and bundled Codex CLI reported five trusted hooks in the development checkout and five untrusted hooks in the newly registered project. The definitions were identical. The second chat also used the fallback and recovered the question after Git initialization. Unlike the two later November conversations, neither December chat demonstrated automatic startup. Missing startup output alone cannot identify which prerequisite was absent. See stem-development `docs/agent/trials/2026-12-14-codex-desktop.md` for the checks.

## Desktop trial on 2026-11-19

Source: stem-development, `docs/agent/trials/2026-11-19-app-codex.md` (S2, S7, S9 and evaluation). One macOS run used STEM 1.19.0, ChatGPT app 26.1111.71704 and embedded CLI 0.169.1.

- The user reported trusting the folder. The first conversation lacked visible startup output and the agent ran the fallback. Two later conversations received `SessionStart` output before any user message. The cause of the first miss and separate hook approval were not established.
- `UserPromptSubmit` delivered a context notice at about 65k tokens. `PreToolUse` blocked `git clean -f guard-test.tmp` with the STEM message and the test file remained.
- The 12:02 conversation had no user prompt and continued from the project state. The user identified it as a session Codex started during handoff. This happened once. Detachment and repeatability were not established.

## Sandbox access and external checks

Check which directories the current task can write. Product checkouts outside that boundary, their Git metadata and commits may need scoped approval; a sibling checkout inside the writable workspace may already be authorized. Request only the filesystem/network access needed for the operation, using the runtime's approval mechanism. Claude's allow-list does not authorize Codex actions. Preserve the sandbox; follow `R-AUTONOMY` for missing decisions or repeated failures and `R-STATE-COHERENCE` for commits.

From a writable working project, a maintainer can check an external STEM checkout with:

```bash
scripts/run.sh stem-check python3 /absolute/path/to/stem/.github/stem-check.py
```

Replace the example path with the actual readable checkout. `run.sh` defaults Python bytecode caches to its own writable log directory, including explicit `py_compile` calls. An existing `PYTHONPYCACHEPREFIX` override is preserved; ensure it is writable. This avoids requiring product write access solely for checker bytecode. Other tools or application files may still require write access; the wrapper does not grant it. See `R-CONTEXT-OUTPUT` and `R-VERIFY` for output and proof boundaries.

## Evidence boundary

Earlier CLI evidence includes a task lifecycle in an existing project with documented workarounds, and an automated non-interactive run (fresh setup, native skill listing, alignment, stops and asks, one task to Done) without project hooks and with fixed replies. One passing run is one observation. Those two runs alone do not prove UI skill invocation, hook delivery, long-context recovery or every stop condition. Cloud tool activation and saved-environment persistence also need a fresh-task check. Do not infer these capabilities from a green product checker.

## Project-local bootstrap adapters

Local Codex can use the versioned `.codex/hooks.json` after trusting the project
and hook definition; Claude uses its separate `.claude/settings.json`. Both
bootstrap on startup/clear and enter the checkout root. Resume and compaction
retain conversation context rather than rerunning the hook. The project
`AGENTS.md` requires bootstrap before substantive work when output is missing.
Cloud orchestration must use that fallback where local shell hooks do not run.
Do not rely on a parent workspace file or a sibling repository.
