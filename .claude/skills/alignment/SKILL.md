---
name: alignment
description: Short, interruptible interview that builds a shared understanding before planning - one question at a time, each with a recommended answer, walking the open decisions in dependency order. Use for unclear or new features, before a large task, when output surprised the user, or optionally during setup.
---

# Design alignment ("grill", small and stoppable)

Rules: `R-CONCEPT` (product/UI direction), `R-DESIGN`, `R-AUTONOMY` (do not invent product decisions).

1. **Scope the budget first, tell the user:** small change 2-4 questions; feature 5-12; new product 10-20 in rounds with a pause in between. Say "stop any time; for the rest I decide and write down my assumptions".
2. **Explore before asking:** whatever the repository, vision doc, glossary (`docs/GLOSSARY.md` if it exists) or `docs/ARCHITECTURE.md` already answers, do not ask. Then rate each area **Clear / Partial / Missing**: scope, data, error cases, acceptance. Ask only about Partial and Missing areas (within the budget); name Clear areas in one line.
3. **One question at a time**, in dependency order (a decision others depend on comes first). Each question: why it matters in one sentence, 2-3 options, your recommendation. Questions the user can hardly judge: decide yourself and record the assumption.
4. **Stop** when no open decision could change the plan materially, when the budget is used, or when the user says stop. Then list the assumptions you made.
5. **Write the result down** where it lives (one place): vision doc or PRD (`backlog doc`), or acceptance criteria in the tasks, with date; new domain terms into `docs/GLOSSARY.md` if the project has one. Only then plan and create tasks.
6. Offer a batch if the resulting tasks are related (`R-BATCHING`). If the result is one coherent product, milestone or feature whose parts depend on each other, offer it as one XL mandate instead (`R-XL`, `docs/agent/XL.md`); it starts only with the user's explicit yes, after the section below.

## Before an XL task (mandatory, detailed)
For migration of an existing mandate apply the evidence exception in R-XL first. It does not cover new scope.
Read `docs/agent/XL.md` first; it says what to cover and what the finished mandate contains. Differences to the steps above:
- Never skip it, also when the request looks clear. After an earlier alignment confirm its decisions in one message and ask only what is still open.
- No question budget: ask until every point `R-XL` lists is settled. Still one question at a time, in dependency order, with a recommendation.
- **Every question carries the option "From here on you decide"** (in the user's language). Once chosen, ask no further alignment questions, decide the rest and record each point as `Assumption: ...`. What `R-XL` always sends back to the user stays with the user.
- End with the finished mandate and all assumptions in one message and wait for the user's yes. Then write the `Alignment: ...` line from `R-XL` into the task notes; the commit hook refuses the task In Progress without it.

If a step did not fit or you deviated from it: `Learning: skill alignment: <what> -> <change>` in the task notes (`R-LEARNING`).
