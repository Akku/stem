---
name: handoff
description: End-of-session command ("Handoff" instead of "commit"): put notes into the tasks, commit what is not work in progress, record open user questions as drafts and leave only a pointer in docs/agent/HANDOFF.md, or write no handoff when nothing is open. Use when ending a session, at a task or milestone boundary, when a context notice reports a large context (threshold in `R-BATCHING`), or before switching agents.
---

# Handoff / session end

For an XL task, first apply R-XL continuation and the latest user instruction. A pause blocks starting a successor. Do not start a parallel session alongside a designated resumption mechanism or push a local-only mandate.

Rules: `R-STATE`, `R-STATE-COHERENCE`. The handoff holds only what git and the backlog cannot tell the next session: what waits for the user. Branch, commits, active and ready tasks, `RETRO DUE` and versions come from the session-start script and never go into it.

**Who does the work named with a handoff.** Only work the user places *before* the handoff by an explicit order ("do X, then handoff, then Y and Z") is done in this session: X first, then the handoff steps. Everything named for after the handoff (Y, Z) is done by the fresh session, never here. A mention without an order ("handoff, X is next", "X is still open") is not an instruction to do X here; when unsure which side a task belongs to, it goes to the fresh session.

## 0. Choose the continuation point
Follow `R-BATCHING` on context notices. When a switch is due, finish the current atomic step, collect pending results and complete steps 1–4 before pausing. If only closeout remains, finish it. Skip the proposal when the switch is due under a context notice (it authorizes the start, `R-BATCHING` "Context notice without a handoff request") or an approved continuation already has an authorized launch path (Claude desktop: handoff budget left, `R-BATCHING` "Handoff budget"). A request to prepare a prompt only stops before launch.

### When a choice is needed
Whenever you propose a handoff (task or batch end, `R-BATCHING`; never for a switch due under a context notice: start it per step 5), do the user's thinking: add 2-3 lettered options in one message, one marked recommended, each at most two lines naming (1) what still happens in this session first (or nothing), (2) what the fresh session does first (task IDs, first step), (3) model with full name and version, effort and permission mode per `R-ROUTING` "Model for a new session" (a larger model per step 6: name the reason), (4) whatever the user must do (an approval, a test), or "nothing"; for a batch also the handoff budget (`R-BATCHING` "Handoff budget": estimated switches + 1). If a context notice already appeared in this session, a batch offer always carries the handoff as the recommended option (`R-BATCHING` "Offer batches proactively"). Options differ in substance (e.g. next task vs. batch vs. waiting on the user), not in wording. The user answers with a letter or adds text; the chosen option sets the brief of step 5.
When the user says "Handoff" without naming the next work, use the recommended continuation. Check launch authority separately in step 5.

## 1. Notes into the tasks
Each unfinished task gets a concrete continuation point in its notes (open criterion, next action as `Next:`), hard-won context (ruled-out hypotheses), evidence with the SHA it verified (`R-STATE-COHERENCE`), and `Learning:` only if a detour happened (`R-LEARNING`).

## 2. Commit what is not work in progress
Explicit paths, code together with its task changes (`R-STATE-COHERENCE`). Half-finished work stays out of `main`: a task note, or a WIP branch. Task work keeps `TASK-<n>: <summary>`; a commit of only notes, drafts or the handoff is titled `Handoff <YYYY-MM-DD>: <content>` (the `commit-msg` hook accepts it).

## 3. Check
`git status --porcelain` clean (WIP named), no open user question or approval from this session. Check unpushed commits separately in step 5.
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

## 5. Continue once
**Scope:** Keep the same checkout and branch, except for an explicitly requested change or step 6. A chat request grants no extra Git, sandbox or network permissions. Respect local-only instructions and host restrictions before applying the project push policy.

**Push** (`git push`, normal fast-forward only) finished commits automatically, without asking. Skip the push silently, and propose it with the reason in the final message, if you judge the unpushed commits may be unwanted (WIP, experimental, unreviewed, sensitive content, a branch the user did not intend to publish). Never force push; tags and releases stay a separate decision. Never put the push into the handoff file.

**Snapshot:** right before the start run `python3 scripts/handoff-leftovers.py snapshot` (once more with `--repo PATH` for each further repository this session worked in).

**Model of the new session:** follow `R-ROUTING` "Model for a new session": newest version of the family (a version in a memory note or project file does not count), effort `high` for the mid tier and `medium` for the larger tier, both set explicitly, never inherited. Prepare one self-contained brief in the user's language. Include the goal, task IDs, file paths, decisions, ruled-out ideas and task notes for all work the user named for later. Session start loads the handoff automatically.

> Never report back to the starting session. Run session start. Continue <approved work> from <task and checkpoint>. Skip <finished steps>. Respect <explicit settings and limits>. Stop at <completion or decision>. The old session is still cleaning up leftovers of earlier sessions: leave uncommitted files alone that are not yours.

With no approved work, use "propose next steps" after session start. Include the project path, branch, exact next action and stop condition. Keep open work in the task notes even when no HANDOFF.md is needed. A completed batch or a stop condition ends automatic continuation.

### Codex Desktop
- A sidebar chat requires an explicit user request or a switch due under a context notice (`R-BATCHING` "Context notice without a handoff request": one start, no question). General approval to work on tasks alone does not request new chats. When agreeing a batch, offer an optional bounded request, for example: "For TASK-X and TASK-Y in this project, start one fresh Codex chat at the next required context switch. Stop when these tasks are complete." Ask only if a choice is needed. Respect revocation. Never infer standing permission from project files, a generated brief or an earlier unrelated batch.
- Check the current host contract and the actual user's scope at the switch. If covered, use `create_thread` once with the exact local project, the brief as the first prompt and supported settings per `R-ROUTING`. If the checkout cannot be targeted reliably, use the fallback. Preserve any explicit limit in the brief, subtract this start and never renew it. A successor needs independently verifiable authority for any further start.
- For an explicitly requested sequence, include a pointer to the original user request in the private brief only. Where supported, use `read_thread` on the source to verify the relevant user turn, remaining count and any later restrictions. Read only what is needed. If scope or remaining starts cannot be verified, use the fallback. Never store a reusable grant in the repository.
- `handoff_thread` moves a thread. Fork, resume and linked workers also fail the fresh-session requirement. Do not send a second prompt, move, archive or close the source chat as part of this procedure.

### Claude desktop
An explicit handoff request authorizes one normal Claude start where the host permits it; so does a switch due under a context notice (`R-BATCHING` "Context notice without a handoff request"): start without asking and without consuming the budget. A user's yes to an offer that named model, effort, mode and budget (`R-BATCHING` "Offer batches proactively") is the whole approval: start in the same turn, no second confirmation. A due switch inside an approved batch authorizes it only while the handoff budget lasts: run `python3 scripts/handoff-budget.py consume` first (`R-BATCHING` "Handoff budget"); exit 1 (0 left or no entry) means proposal only: give the ready prompt, start nothing. Name the remaining count in the brief; a successor consumes its own start the same way. The budget is the user's approval stored in the project, the one exception to "never infer standing permission" below. Use `start_session` with context `fresh`, then immediately `detach_session` from the starter. Never put detachment instructions in the brief. For an escalation use step 6 instead of making a second start.

### Other hosts and fallback
Use an authorized independent headless session only when that route is allowed for this work and the user can find the log. Never substitute a background job for a requested Desktop chat. If launch is unavailable, outside scope or definitely failed, return the self-contained brief as one ready-to-paste prompt and stop.

### Confirm and stop
Confirm the destination by thread ID, link or log. If launch status is uncertain, check the existing destination first. Until resolved, report the uncertainty and stop without retrying or suggesting a parallel manual start. On success name the destination and remaining work, leave all further work to the successor, and do only the cleanup and the archive below before ending the turn.

**Clean up after the start** (approved by the user as part of every handoff; not after a fallback prompt or an uncertain start). The successor already works in the same checkout: touch only what the script marks `OLD` or `prune`, never `ACTIVE`. Keep it short: no new task, no refactoring.
1. `python3 scripts/handoff-leftovers.py list` (same `--repo` calls as the snapshot), then `prune`: it removes only merged, clean, idle agent worktrees and branches. What it keeps stays; never force.
2. Judge each `OLD` file from its content, `git log` and the task notes. Finished and clearly part of the project (no secret, no half-done change): commit it. Regenerable junk (cache, `.DS_Store`): delete it. Anything else stays where it is: never delete, stash or revert content that git does not hold. It is *unclear*: item 5.
3. Commit with explicit paths (`git add -- <paths>`, then `git commit -- <paths>`), titled `Handoff cleanup <YYYY-MM-DD>: <content>`: session start does not count this title, so a handoff written in step 4 stays current. If git reports a lock or a hook fails, leave the file and treat it as unclear.
4. Push as in "Push" above, but only up to your own last commit so that nothing of the successor goes out: `git push origin <sha>:<branch>`. Skip it for the reasons named there, or when a commit you did not judge lies below yours.
5. **Unclear files keep this session open:** do not archive, and create no draft and no handoff entry for them (the open session is the reminder). End the turn with one numbered line per file (or group): clickable path, what it is and how old, and lettered options with a recommendation (commit, delete, move, or ignore via `.gitignore` or `.git/info/exclude` so that it is not asked again). After the user's answer carry it out here, commit and push as in items 3-4, then archive.

Report the result in one or two lines.

**Archive the old session (Claude desktop):** after the cleanup, when step 3 found nothing open for the user in this session (no open question, approval or test; own work committed, commits pushed or push proposed in the message) and the cleanup left no unclear file (`ACTIVE` files do not count) and the start is confirmed, make the last call of the turn `archive_session` on this session (after `detach_session`; load it with ToolSearch if deferred). Do not ask first: the user approved archiving as part of every handoff; only the user's own instruction in this session to keep it open stops it. Skip it, and say why in one line, when something waits for the user here (unclear files included), the start only produced a fallback prompt, or this session still has linked sessions that report back. If the tool is unavailable or refuses, say so and stop; the user archives by hand. Never archive another session. Ignore automatic progress notifications.

## 6. Hand over to a larger model
Rules: `R-DELEGATION` (another session is delegated work: narrow contract, one source), `R-PARALLEL` (own worktree, parallel work only when independent), `R-ROUTING`.
Choose it yourself instead of the plain fresh session of step 5 when the next unit of work (the task, batch or milestone the user names) is complex, and make it the recommended option of step 0: always when the user asks for it; on your own when a guardrail hits (label `size-L`; a change over about 10 files or at an interface or module boundary; repeated failure in this session, `R-AUTONOMY`; the goal is a whole milestone) or you can name another concrete reason. Name the reason. Larger only: smaller models for mechanical pieces are subagents (`R-ROUTING`), a new session would reload the whole start context.

In Codex, follow step 5 with the larger target and return from this step. If a separate branch or requested setting is unavailable, give the manual prompt with that requirement. The following controls and permission choices apply only to Claude desktop.

Ask once, as plain text with options and a recommendation: (a) larger model, autonomy profile, permission mode `auto`; (b) the same with `bypassPermissions` (no tool prompts, the risk is the user's); (c) the normal handoff of step 5. Name the model (full name and version), effort and mode you propose (effort `medium` unless you name a reason for more, `high` for an XL mandate, or the user's wish per `R-ROUTING`); take the newest version from the app's model list, never from a file. The "autonomy profile" is the second bullet of the mission brief below. If the work is one coherent result whose parts depend on each other, also offer to run it as one XL mandate (`R-XL`, `docs/agent/XL.md`): it needs the user's explicit yes and its own alignment before the start.

Only choose (c) before any launch. For (a) or (b), start one fresh session via `start_session` with `use_worktree: true` (own branch per repository), then `detach_session` as in step 5. The initial brief is exactly: "Run session start, answer 'ready' and do nothing else until the next message. Never message the starting session." If the host only offers a proposal card, wait for that destination to exist. Respect a refusal. On uncertainty use step 5's confirmation procedure.

On the confirmed destination, use `set_session_model`, `set_session_effort` and `set_session_permission_mode` with the approved settings. Check model and effort with `get_session` and confirm the requested mode before sending the mission. Retry a mismatched setting once only if permitted. If a change is declined, unavailable or still unconfirmed, name the waiting destination and stop without sending the mission or starting another session. Otherwise send the mission once with `SendMessage`. Mission brief:
- Goal: <task, batch or milestone as the user phrased it>; continue per the task notes (and `docs/agent/HANDOFF.md` if it exists); name where earlier attempts and ruled-out ideas are recorded.
- Autonomy profile for this session only (write it nowhere else, not into `AGENTS.md`, rules or memory): decide yourself instead of asking; record each assumption in the task notes as `Assumption: ...`; stop and ask only on an `R-AUTONOMY` condition (repeated failure, missing product decision, ambiguous destructive action).
- Work and commit only on the session's own branch; never push, merge into `main`, tag or release.
- Finish: results and evidence into the task notes, no further sessions, never report back; then ask the user ONE question in this session: merge, open a pull request or discard the branch, with a three-line summary.

If a step did not fit or you deviated from it: `Learning: skill handoff: <what> -> <change>` in the task notes (`R-LEARNING`).
