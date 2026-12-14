---
name: handoff
description: End-of-session command ("Handoff" instead of "commit"): put notes into the tasks, commit what is not work in progress, record open user questions as drafts and leave only a pointer in docs/agent/HANDOFF.md, or write no handoff when nothing is open. Use when ending a session, at a task or milestone boundary, when a context notice reports a large context (threshold in `R-BATCHING`), or before switching agents.
---

# Handoff / session end

Rules: `R-STATE`, `R-STATE-COHERENCE`. The handoff holds only what git and the backlog cannot tell the next session: what waits for the user. Branch, commits, active and ready tasks, `RETRO DUE` and versions come from the session-start script and never go into it.

**Who does the work named with a handoff.** Only work the user places *before* the handoff by an explicit order ("do X, then handoff, then Y and Z") is done in this session: X first, then the handoff steps. Everything named for after the handoff (Y, Z) is done by the fresh session, never here. A mention without an order ("handoff, X is next", "X is still open") is not an instruction to do X here; when unsure which side a task belongs to, it goes to the fresh session.

## 0. Propose the handoff with a continuation plan
Whenever you propose a handoff (context notice, task or batch end, `R-BATCHING`), do the user's thinking: add 2-3 lettered options in one message, one marked recommended, each at most two lines naming (1) what still happens in this session first (or nothing), (2) what the fresh session does first (task IDs, first step), (3) model with full name and version, effort and permission mode per `R-ROUTING` "Model for a new session" (a larger model per step 6: name the reason), (4) whatever the user must do (an approval, a test), or "nothing". Options differ in substance (e.g. next task vs. batch vs. waiting on the user), not in wording. The user answers with a letter or adds text; the chosen option sets the brief of step 5.
When the user says "Handoff" without saying what follows, take your recommended option, name it in one line and proceed without asking.

## 1. Notes into the tasks
Each unfinished task gets a concrete continuation point in its notes (open criterion, next action as `Next:`), hard-won context (ruled-out hypotheses), evidence with the SHA it verified (`R-STATE-COHERENCE`), and `Learning:` only if a detour happened (`R-LEARNING`).

## 2. Commit what is not work in progress
Explicit paths, code together with its task changes (`R-STATE-COHERENCE`). Half-finished work stays out of `main`: a task note, or a WIP branch. Task work keeps `TASK-<n>: <summary>`; a commit of only notes, drafts or the handoff is titled `Handoff <YYYY-MM-DD>: <content>` (the `commit-msg` hook accepts it).

## 3. Check
`git status --porcelain` clean (WIP named), no open user question or approval from this session. Unpushed commits are not open: they are in git; step 5 pushes them.
- **Something open → step 4.**
- **Nothing open → write no handoff.** A consumed `docs/agent/HANDOFF.md` (session start hides it) stays as it is: no standalone cleanup commit, the next session deletes it within its first task commit. Delete and commit one that is still current only together with this handoff's other commit. Go to step 5. (Session start hides a handoff once a later commit exists, but the file stays until deleted.)

## 4. Open question: draft plus pointer
Record each open question or decision in a draft task with the options verbatim; it carries no overhead (no DoD, label, milestone or acceptance criteria):
```
backlog task create "Decide: <topic>" --draft --no-dod-defaults -d "Question to the user (<date>): <question>. Options: a) ... (recommended) b) ... c) ..."
```
The description must start with `Question to the user`: session start lists such drafts under "open questions". A question asked in chat is recorded the same way at once, not only at session end.
Then rewrite `docs/agent/HANDOFF.md` from scratch (max 1 KB, drop empty lines):
```
# Handoff
**Open for the user:** <DRAFT-n: one-line question>; <pending approval, e.g. a release>
**After the answer:** <one concrete action, with file or command>
```
Commit the handoff last (a later commit marks it consumed). The session that settles the question deletes the handoff, and the draft (or promotes it to a task), in the same commit.

## 5. Push, then start the fresh session
**Push** (`git push`, normal fast-forward only) finished commits automatically, without asking. Skip the push silently, and propose it with the reason in the final message, if you judge the unpushed commits may be unwanted (WIP, experimental, unreviewed, sensitive content, a branch the user did not intend to publish). Never force push; tags and releases stay a separate decision. Never put the push into the handoff file.

**Model of the new session:** follow `R-ROUTING` "Model for a new session". Prepare one self-contained brief in the user's language. Include the goal, task IDs, file paths, decisions, ruled-out ideas and task notes for all work the user named for later. Session start loads the handoff automatically.

> Never report back to the starting session. Run session start. Continue <approved work> from <task and checkpoint>. Skip <finished steps>. Respect <explicit settings and limits>. Stop at <completion or decision>.

With no approved work, replace the continuation with "propose next steps". Start once per `R-BATCHING` "A handoff always opens a fresh session". In Claude desktop use `start_session` with fresh context and immediately `detach_session`. In Codex use an authorized fresh thread or headless session. Moving an existing thread, resuming it or spawning a linked worker does not create an independent handoff. A reporting worker is only for separately authorized delegated work.

Confirm the destination by link or log. If launch status is uncertain, check the existing destination before retrying or offering a manual start. If no eligible start is available or the launch definitely failed, return the brief as one ready-to-paste prompt. Otherwise name the destination and open tasks in one line and stop. Leave subsequent work to the new session.

## 6. Hand over to a larger model
Rules: `R-DELEGATION` (another session is delegated work: narrow contract, one source), `R-PARALLEL` (own worktree, parallel work only when independent), `R-ROUTING`.
Choose it yourself instead of the plain fresh session of step 5 when the next unit of work (the task, batch or milestone the user names) is complex, and make it the recommended option of step 0: always when the user asks for it; on your own when a guardrail hits (label `size-L`; a change over about 10 files or at an interface or module boundary; repeated failure in this session, `R-AUTONOMY`; the goal is a whole milestone) or you can name another concrete reason. Name the reason. Larger only: smaller models for mechanical pieces are subagents (`R-ROUTING`), a new session would reload the whole start context.

In Codex, follow step 5 with the larger target. If a separate branch or requested setting is unavailable, give the manual prompt with that requirement. The following controls and permission choices apply only to Claude desktop.

Ask once, as plain text with options and a recommendation: (a) larger model, autonomy profile, permission mode `auto`; (b) the same with `bypassPermissions` (no tool prompts, the risk is the user's); (c) the normal handoff of step 5. Name the model (full name and version), effort and mode you propose (effort `medium` unless the task warrants more, or the user's wish per `R-ROUTING`); take the newest version from the app's model list, never from a file. The "autonomy profile" is the second bullet of the mission brief below.

On (a) or (b): `start_session` with context `fresh`, `use_worktree: true` (own branch in the project where the work happens; another repo the task touches gets its own branch too), then `detach_session` as in step 5. The starter cannot start a higher model or mode, so the brief is exactly: "Run session start, answer 'ready' and do nothing else until the next message. Never message the starting session."; then raise with `set_session_model`, `set_session_effort`, `set_session_permission_mode` (each shows the user an approval card; if one is declined or unavailable, say so and fall back to (c)). `start_session` silently ignores a model higher than the starter's, so these calls are never skipped, also when the start was only a proposal card: if `start_session` is refused (an automated turn may only propose), tell the user to start the session from the card, then raise it as above once it exists. Before the mission: `get_session` and compare model and effort with the target; on a mismatch retry the setter once, then say so and fall back to (c); never send the mission to a session on the wrong model. Then send the mission with `SendMessage`. Mission brief:
- Goal: <task, batch or milestone as the user phrased it>; continue per the task notes (and `docs/agent/HANDOFF.md` if it exists); name where earlier attempts and ruled-out ideas are recorded.
- Autonomy profile for this session only (write it nowhere else, not into `AGENTS.md`, rules or memory): decide yourself instead of asking; record each assumption in the task notes as `Assumption: ...`; stop and ask only on an `R-AUTONOMY` condition (repeated failure, missing product decision, ambiguous destructive action).
- Work and commit only on the session's own branch; never push, merge into `main`, tag or release.
- Finish: results and evidence into the task notes, no further sessions, never report back; then ask the user ONE question in this session: merge, open a pull request or discard the branch, with a three-line summary.

If a step did not fit or you deviated from it: `Learning: skill handoff: <what> -> <change>` in the task notes (`R-LEARNING`).
