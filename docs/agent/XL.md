<!-- RULE:R-XL:START -->
## R-XL: one mandate with delegated decisions

XL is not "larger than L". For L the user approves a plan; for XL the user approves goal, limits and authority, and the agent cuts the work itself.
Tron (`R-TRON`) instead runs a milestone of ready, separately checked tasks.

**Offer it** (never start it unasked) when the result is one coherent product, milestone or feature whose parts depend on each other, at the places that point here. Good sign: the fundamental questions are settled and the user mostly accepts the recommendations. Do not offer it when no remainder can be counted, or when mistakes are hard to undo.

**Align first, always.** Every XL task starts with a detailed `alignment`, also when the request looks clear or an earlier alignment exists (then confirm its decisions in one message and ask what is still open). One question at a time, in dependency order, each with a recommendation. Cover at least: result and audience, scope and exclusions, quality standard with examples, authority, remainder and its counter, continuation, acceptance.
- **Every question offers the option "From here on you decide"** (in the user's language). Once chosen, ask no further alignment questions: decide the rest yourself and record each point as `Assumption: ...`.
- This option delegates the open alignment questions, not the items that always go back to the user (below).
- End: show the finished mandate with all assumptions in one message; work starts on the user's yes to it.
- Record `Alignment: <date>, <n> questions, delegated from <question or none>` in the task notes. The commit hook refuses an XL task In Progress without this line.

**The task description contains:**
1. Result and scope: what is usable at the end; included milestones and tasks; what is excluded.
2. Authority: what the agent decides alone. Always back to the user: publishing, pushing, cost, deletion, public contracts, new permissions, and every reduction of scope (a sample instead of all items is a reduction).
3. Remainder: what is counted. The counter is a versioned script `scripts/local/remaining-<task-id>.sh`; its last output line is the number of open items. Unknown size: building the inventory is the first block, then report the number to the user. Without natural items count the open boxes of a requirements list.
4. Continuation: how work resumes after a usage limit or session end, tested once before the user leaves.
5. Included tasks stay open until their own criteria have evidence.

The user's yes to this description is the plan approval for everything inside it. It replaces task-by-task approval, interviews and milestone pauses; security, evidence, review and commit rules stay.

**Before the start:** a strong model coordinates (Opus, Astra or larger, effort high). In an existing project: own branch and green tests.

**Work loop**
- First a thin usable version the user can look at, then breadth. Report it and continue without waiting.
- Settle the assessment standard on a few cases before scaling or delegating.
- One coordinator writes, integrates and commits. Subagents take separate ranges: a small model for mechanical work, a mid-tier model for research and implementation; the coordinator checks every result.
- After each block: run the checks, commit, append `Remaining: <n> (was <m>); next: <one exact step>`. Explain every change of the total.
- Record decisions as `Decision: <what> (<why>)`. A user wish during the run goes into the scope or a later task.
- Blocked item: note it, continue elsewhere. Stop only when nothing safe is left, on a user pause, or after two blocks without progress.
- A context notice needs no handoff if the session compacts by itself; the last block is the checkpoint.

**Close**
1. The counter prints 0.
2. An independent review (other session or model, not the author) checks scope, counter and a sample of the evidence: notes line `XL review: <who>, <scope>, <result>`.
3. The user accepts the result: `user-accepted: <what>`. The agent never ticks a user approval itself.
The commit hook refuses Done without all three. If the user reduces the scope: `Scope change: <what> (user, <date>)`, then adjust the counter.
Afterwards normal S/M/L tasks continue; offer a retro.
<!-- RULE:R-XL:END -->
