---
name: xl-chain
purpose: Terminal chain: run a long XL mandate as several fresh Claude Code sessions that go on after usage limits
when_useful: Projects on Claude Code with XL mandates too long for one session; the watcher for usage limits needs macOS
version: 1
refs:
  - file: docs/agent/XL.md
    after: "**Before the start:** a strong model coordinates"
    line: "**Terminal chain** (optional module, Claude Code): several fresh sessions instead of one that compacts. Offer it in the alignment when the work splits into blocks that each fit one session and need no user in between; read `docs/agent/XL_CHAIN.md` before offering or running it."
files:
  - scripts/xl-chain.sh
  - scripts/xl-watch.py
  - docs/agent/XL_CHAIN.md
---

# xl-chain module

`scripts/xl-chain.sh` starts a chain of `claude --bg` sessions for one XL task and keeps its limits; `scripts/xl-watch.py` replaces a session after a usage limit. How and when: `docs/agent/XL_CHAIN.md`. Every session costs tokens like any other; a chain is only started on the user's word.

Switch on/off: `python3 scripts/module.py enable xl-chain` / `disable xl-chain` (moves the files between their places and `docs/agent/modules/xl-chain/files/`; nothing is deleted). Stop a running chain before switching off. Chain state lives in `.git/xl-chain/` and stays.
