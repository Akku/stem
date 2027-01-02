# Terminal chain for an XL mandate (module `xl-chain`)

Addition to `R-XL` (`docs/agent/XL.md`): several fresh sessions instead of one that compacts.

**Needs:** Claude Code (its CLI with `claude --bg`, auto permission mode), git, bash, Python 3. Keeping a chain going across usage limits is built for macOS (launchd). Without `launchctl` (Linux) the watcher is a plain detached process: nothing restarts it, it may end with the terminal or app that started it, and this is untested. Other agents and Windows without a Unix shell: not supported.

**Proven so far:** one real chain on macOS (18 sessions): restart by the watcher after a 5-hour limit, pause, resume with a hand-set marker; the launchd restart of a killed watcher in a test repository. **Only tested with stand-ins:** weekly limit, a second account, `note`, the project hook. **Not seen yet:** handover between sessions and resume after a real pause with the current scripts. Say this when you offer the chain.

**Offer it** in the alignment when the work splits into blocks that each fit one session and need no user in between. The user chooses per mandate; without a choice it is one session. A chosen chain is the continuation (`R-XL` item 4).

**Length**
- Maximum: twice the sessions you expect, at most 10; the mandate states both numbers.
- Longer mandates, on the user's word: `open` instead of a number. Then the mandate's counter `scripts/local/remaining-<task-id>.sh` (ID in lower case: `remaining-task-7.sh`) decides: the chain ends at 0 and stops after 3 sessions without a new lowest count (a separate limit of 5 for sessions cut off by a usage limit). The close (review, acceptance) then happens outside the chain, unless the counter includes it. A session then works block after block until a context notice.

**Start**, after the user's yes:
1. A worktree of its own (`git worktree add .claude/worktrees/<name> -b <branch>`; the folder trust prompt is the user's, never bypass it).
2. In it a committed brief: blocks, standard, where results go, when it is finished. A session finds its block in the task notes, not by its number.
3. In that worktree: `bash scripts/xl-chain.sh init TASK-n <max|open> <brief>`, then `bash scripts/xl-chain.sh next TASK-n`.
4. Open chain: check that `bash scripts/xl-chain.sh status TASK-n` says `watcher: running`.
5. Tell the user: the Claude desktop app lists every chain session in its sidebar. Filter icon > Show > untick "Terminal sessions" hides them (hides all terminal sessions, deletes nothing).

**In each session:** work as in the work loop: one block in a chain with a maximum, block after block in an open one; then the next session, no handoff. A refused action, a needed user decision or a twice-failed check stops the whole chain (this overrides "continue elsewhere"). The close's counter and review may be blocks; acceptance waits for the user.

**Usage limits** (open chains): `next` starts the watcher (`scripts/xl-watch.py`) as a launchd service and checks it at every start, so it does not depend on an app, tab or agent; never start it as a plain background process. It uses no model, waits for the reset time in the transcript (5 hours or week), then replaces the session; it also replaces a lost or hung one, retries a failed start and stops the chain when a session waits for an answer. It keeps the Mac from idle sleep, not with a closed lid. After a reboot: `bash scripts/xl-chain.sh watch TASK-n`.

**Settings, read only at `init`**
- Models: default Opus, effort high (`XL_CHAIN_MODEL`, `XL_CHAIN_EFFORT`). The coordinator of a session gives research, implementation and review to a mid-tier model and mechanical work to a small one, as in the work loop.
- Another account: `XL_CHAIN_CONFIG_DIR=<dir>` (own login, the normal one stays untouched). The user signs in with `CLAUDE_CONFIG_DIR=<dir> claude auth login`, accepts the folder trust there once and switches off paid extra usage; each start checks that it is still the same account.
- Sources that exist only unversioned in the main checkout: `XL_CHAIN_IN_CHECKOUT=1`, on a branch of its own; nobody else may work in that checkout meanwhile.
- `XL_CHAIN_CONTEXT=<tokens>` (context notice threshold), `XL_CHAIN_NOTIFY=<script>` (called with title and text by the watcher when the chain ends; open chains only).
- Project additions: `scripts/local/xl-chain-hook.sh` may add folders, deny rules and prompt text for every session (format in the header of `scripts/xl-chain.sh`).

**While it runs**, only on the user's word
- Pause and go on: `bash scripts/xl-chain.sh pause TASK-n` (the running session finishes, no new one starts), later `resume TASK-n`.
- Lasting wishes: `bash scripts/xl-chain.sh note TASK-n "<text>"`; every session reads them at its start and before each block. Only for the running session: a message to it by name (`xl-<n>-<k>`) or `claude attach <id>`.
- Stop: `bash scripts/xl-chain.sh stop TASK-n "<reason>"` (no new session), then `claude stop <id>` (the running one; `status` prints the exact command). In that order: the watcher replaces a session that was only ended with `claude stop`.
- Restart after a stop: remove the cause, delete `.git/xl-chain/TASK-n/`, `init` again (with a maximum: the sessions that are left).

**Limits:** `next` keeps the maximum and a declared stop; the sessions get deny rules against push, merge and asking the user. Declaring a stop and staying in the worktree are instructions; none of this is a sandbox. The sessions are told never to push or merge, and merging needs the user's yes; the deny rules cover `git push` and `git merge`, not other ways (such as `gh pr merge` or a project's own script).

**Cleanup:** each session ends with `claude stop` on itself. Whoever looks next runs `claude agents --all` (another account: with its `CLAUDE_CONFIG_DIR`) and `bash scripts/xl-chain.sh status TASK-n` and stops leftovers. A usage limit or crash ends a chain with a maximum without a written reason: resume in the worktree with `XL_CHAIN_AFTER=<number of the lost session> bash scripts/xl-chain.sh next TASK-n` (the lost session counts); in an open chain the watcher does this.
