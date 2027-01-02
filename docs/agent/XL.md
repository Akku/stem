<!-- RULE:R-XL:START -->
## R-XL: one mandate with delegated decisions

XL is not "larger than L". For L the user approves a plan; for XL the user approves goal, limits and authority, and the agent cuts the work itself.
Tron (`R-TRON`) instead runs a milestone of ready, separately checked tasks.

**Offer it** (never start it unasked) when the result is one coherent product, milestone or feature whose parts depend on each other, at the places that point here. Good sign: the fundamental questions are settled and the user mostly accepts the recommendations. Do not offer it when no remainder can be counted, or when mistakes are hard to undo.

**Align first, always.** Every XL task starts with a detailed `alignment`, also when the request looks clear or an earlier alignment exists (then confirm its decisions in one message and ask what is still open). One question at a time, in dependency order, each with a recommendation. Cover at least: result and audience, scope and exclusions, quality standard with examples, authority, remainder and its counter, what already works and must not get worse (and how to tell), continuation, acceptance.
- **Every question offers the option "From here on you decide"** (in the user's language). Once chosen, ask no further alignment questions: decide the rest yourself and record each point as `Assumption: ...`.
- This option delegates the open alignment questions, not the items that always go back to the user (below).
- End: show the finished mandate with all assumptions in one message; work starts on the user's yes to it.
- Record `Alignment: <date>, <n> questions, delegated from <question or none>` in the task notes. The commit hook refuses an XL task In Progress without this line.

**Migration of an existing mandate.** Only for a previously authorized XL task (including a paused one) predating this rule with documented user authorization: preserve the existing scope, pause state, review obligations and local guards. Record `Alignment: <original decision date>, migrated from <evidence>, <known delegation>` without guessing question counts or acceptance. If the record is incomplete, clarify only unresolved authority before resuming. An update never activates a mandate. Keep exactly one authorized continuation path. Compare actual scheduler state with the checkpoint before any takeover.

**The task description contains:**
1. Result and scope: what is usable at the end; included milestones and tasks; what is excluded.
2. Authority: what the agent decides alone. Always back to the user: publishing, pushing, cost, deletion, public contracts, new permissions, and every reduction of scope (a sample instead of all items is a reduction).
3. Remainder: what is counted. The counter is a versioned script `scripts/local/remaining-<task-id>.sh`; its last output line is the number of open items. Unknown size: building the inventory is the first block, then report the number to the user. Without natural items count the open boxes of a requirements list.
4. Continuation: how work resumes after a usage limit or session end, tested once before the user leaves.
5. Included tasks stay open until their own criteria have evidence.

The user's yes to this description is the plan approval for everything inside it. It replaces task-by-task approval, interviews and milestone pauses; security, evidence, review and commit rules stay.

**Before the start:** a strong model coordinates (Opus, Astra or larger, effort high). In an existing project: own branch and green tests.
**Terminal chain** (optional module, Claude Code): several fresh sessions instead of one that compacts. Offer it in the alignment when the work splits into blocks that each fit one session and need no user in between; read `docs/agent/XL_CHAIN.md` before offering or running it.
**Changing or replacing something in use:** before the first change, record the old state of what the alignment named, in whatever form fits (measurement, screenshot, sample output, list of functions). Compare before the independent review; fix anything worse or ask the user.

**Work loop**
- First a thin usable version the user can look at, then breadth. Report it and continue without waiting.
- Settle the assessment standard on a few cases before scaling or delegating.
- One coordinator writes, integrates and commits. Subagents take separate ranges: a small model for mechanical work, a mid-tier model for research and implementation; the coordinator checks every result.
- **Delegate to `seeker` and `builder`** (`R-DELEGATION`, Workers). Start with one agent on a small range, look at its calls and context, then cut the other ranges.
- From three agents on, use one shared brief file with the standard and the common reasons for rejection; add to it after each review. Let a script check what a script can check before the coordinator reads.
- **Own workers for large mandates:** when many items of the same kind go through the same steps, build a worker or skill for exactly this work (a copy of `seeker` or `builder` with standard, helper scripts and output format). Before scaling, compare it with the general worker:
  - Same blinded, previously checked items, sources, model and scoring; include a difficult or inconclusive one.
  - Count tokens per accepted finding including retries and review; report cached input, other input and output separately and name what is missing (`python3 scripts/agent-logs.py --usage <coordinator-id>` for fresh Codex workers). Fewer tokens are not lower cost while the cache share differs.
  - Drop a cheaper worker that loses evidence or quality. A few items or a replay from stored sources prove no savings for the whole mandate.
  - At the close propose to keep or delete it.
- After each block: run the checks, tick every item finished in this block (never collect ticks for the end), commit, append `Remaining: <n> (was <m>); next: <one exact step>`. If the number did not fall, add the reason: `Remaining: <n> (was <n>, unchanged: <reason>); next: ...`. Explain every change of the total.
- **Leave a trail at the start, not at the end:** a usage limit ends a session without warning, so nothing may depend on a last step. Whoever coordinates appends, before assigning anything, `Coordinator: <tool, model>, session <id>, from <commit>` to the task notes (id: `python3 scripts/agent-logs.py --id`). The logs of its subagents are found from this id with `python3 scripts/agent-logs.py <id>`. Codex logs hide the brief: name agent and result file after the range.
- **Results once:** an agent writes each result once, to the result file named in its brief, in few portions, and answers in chat with a short report only. No progress notes: the session log already records every step.
- **Taking over** (other model, tool or session): only on the user's word or as the mandate allows. Check git state (also uncommitted files), counter and result files, then run `agent-logs.py` for the previous coordinator: which agent had which range, finished or cut off, which files it wrote. Never read whole logs. Unfinished ranges go to new agents with the sources found so far; conclusions missing in the log are worked out again. The same tool resumes its own stopped agents instead. Unclear who coordinates: do not write, ask. A timer never overrides a later pause or takeover.
- Record decisions as `Decision: <what> (<why>)`. A user wish during the run goes into the scope or a later task.
- Blocked item: note it, continue elsewhere. After two blocks without progress stop that approach. For evidence searches, record exhausted leads and a recheck trigger, then change source strategy or move to an independent range if available. Never mark an item complete for that reason. Stop work on a user pause, when nothing safe remains or when another decision is required.
- A context notice needs no handoff if the session compacts by itself; the last block is the checkpoint.

**Close**
1. The counter prints 0.
2. An independent review (not the author; who: `R-REVIEW` 'Who reviews') checks scope, counter and the evidence of a sample: 10 % of all items (rounded up), at least 10, or all if there are fewer, chosen by the reviewer across all kinds of items. An item fails when its evidence is missing, too thin or wrong; it stays counted as failed after the fix.
   - "All items" is fixed together with the counter, before sampling, and includes items closed as excluded or duplicate. The sample never replaces the check of every single item.
   - Reviewers may check finished batches early: record per item identifier, reviewer, revision, evidence and result. At the close compare with the final list, check changed items again, count each item once.
   - Fewer than 5 % of the checked items failed: fix them, the sample passes.
   - 5 % or more failed: check another sample of the same size and calculate again over everything checked so far, until the share is below 5 % or every item is checked.
   - Notes line: `XL review: <who>, <scope>, sample <checked>/<total>, <failed> failed, up to <commit>, <result>`.
3. Code changed after that review, also for points the user raised, needs another independent review of exactly these changes before the final acceptance; collect the rework and review it once. Add a new `XL review:` line with the new `up to <commit>`; the sample part may read `sample unchanged`. A rebase after the review also needs such a new line, and after every new line the user accepts again; merge a finished branch normally, not with `--squash`. `review-lite` never counts here, and a review whose input was cut covers only what it read: split the diff.
4. The user accepts the result: `user-accepted: <what>`. The agent never ticks a user approval itself.
The commit hook refuses Done without counter, review line with a passed sample, and acceptance, and when code of this task (commits naming its ID, staged files; not text or backlog) changed after the reviewed commit. It does not see commits under another ID (included tasks) or evidence in text files: compare `git diff --stat <reviewed commit>..HEAD` by hand and have such changes reviewed too. If the user reduces the scope: `Scope change: <what> (user, <date>)`, then adjust the counter.
Afterwards normal S/M/L tasks continue; offer a retro.
<!-- RULE:R-XL:END -->
