# Start here

*STEM – An Agile Agentic Coding Process Harness Layer*

**Version 2.13.0** · 🇩🇪 **Deutsche Version: [STARTE_HIER.md](STARTE_HIER.md)**

STEM is a starting point for agent-driven development with Git and Backlog.md. You give the agent your project goal; it installs what is missing, sets up the tooling, adapts the rules to your goal and then works task by task. On the standard path the agent installs and explains the tools for you.

## Standard path: download the ZIP

1. **Download** STEM: [stem.zip](https://github.com/Akku/stem/archive/refs/heads/main.zip) (also: green **Code** button → **Download ZIP** on the GitHub page).
2. **Unzip** it (macOS: double-click; Windows: right-click → *Extract All*). Rename the folder to your project name and put it where you keep your projects. **Use the whole folder; do not copy files out of it one by one**: it contains hidden items (names starting with a dot, e.g. `.claude`) that Finder hides by default (macOS: Cmd+Shift+. shows them). If something is missing anyway, the agent restores it.
3. **Open your agent** and choose that folder as the working folder. Claude: desktop app, Code tab. Codex: open the folder in the Codex app, or change into the folder in a terminal and start `codex`.
4. **Give the agent this prompt**, with your goal filled in:

   > Set up this project: follow `SETUP.md`. Work in my language and install anything that is missing yourself (I will approve the steps). What I want to build is the following: *<your idea: what, for whom, what "done" looks like – a few sentences>*

5. **Answer the questions** about your goal and how much technical detail you prefer. The agent checks which tools are missing (Git, Node.js, Backlog.md) and installs them for you; you approve each step in the app (if you decline, it gives you manual instructions instead). The installer may ask for your computer password. If an installer asks for your computer password, type it yourself, never into the chat. On Windows the helper scripts need Git for Windows (includes *Git Bash*); the agent will guide you.
6. **At the end** the agent summarizes what exists and which task comes first. Tell it to start.

**First start in Codex:** In a freshly extracted folder, the agent initializes Git during setup. Until then it retrieves project state manually. This is expected. Folder trust and hook approval are separate. After setup, open a terminal in this project folder, start `codex` and enter `/hooks`. Review the commands before trusting them. Then open a new chat in the same project. Without approval the agent can still check project state and context manually.

**Security note:** download STEM only from the official repository (link above). STEM contains a small start hook (`scripts/session-start.sh`, configured in `.claude/settings.json` for Claude Code and in `.codex/hooks.json` for Codex); when your app asks whether to trust the folder or its hooks, read that prompt. If you decline, the hook does not run; the agent then fetches the state itself at the start. STEM blocks `.env` files and common API-token formats from being committed (no guarantee for other formats), but never paste passwords into the chat.

## For technical users: via GitHub

- Click **Use this template** on the GitHub page (creates your own repository), clone it, open it in your agent, then give the prompt from step 4. Or: `git clone` this repository and remove the `.git` folder to start with a fresh history.
- Already have `git`, `node` and `backlog` installed? The agent will detect that and skip the installation steps.
- Improvements and validated learnings are welcome as pull requests (see `promote-learning` skill).

## What you get

- Git, Backlog.md, a vision document, milestones (vertical slice → MVP → moonshot) and the first 3–7 tasks derived from your goal. The agent will ask you what you imagine for each of the three.
- Short agent rules (`AGENTS.md`) that load further rules only when needed – designed to keep the agent's context small.
- `scripts/run.sh` keeps long test/CI output out of the context; `scripts/session-start.sh` gives a compact status at session start.
- Skills for recurring work: `alignment`, `handoff`, `retro`, `stem-update`, `promote-learning`, `port-check`.

## Working day to day

- The agent explains what it does and why, summarizes each step and gives you a direct link whenever you should test or decide something. Say "answer more briefly" at any time; the first retro asks whether the amount was right.
- If several related tasks are ready, the agent offers to work through them as a batch; you approve once.
- Work is backlog-driven: every change is a task with acceptance criteria (except very small ones you ask for, committed as `XS: ...`). View it with `backlog board` or `backlog browser`.
- When the agent reports a newer STEM version at session start, you can let the `stem-update` skill bring your project up to date (your approval is required).
- When a milestone has no tasks left, the agent proposes the next ones; you decide.
- When the context gets large, the agent saves the state. In the Claude desktop app it then starts the next session itself; where that is not possible, it gives you a ready prompt to paste into a new session. Optional: a status line can show the context usage in Claude Code (see its docs).
- End a session with the `handoff` skill; the next session starts from `docs/agent/HANDOFF.md`.
- Optional, preview: let agents build one prepared milestone unattended, for example overnight in a sandbox (Tron mode, off by default): see the [Tron guide](docs/TRON-GUIDE.md).
- After the first milestone, run a retro (`retro` skill). It also reviews the harness itself, including everything collected for it in `docs/agent/NEXT_RETRO.md`.
- Never put secrets into the repository.

## Trying STEM on a real project: what to watch

- Did the agent read only `AGENTS.md` at the start instead of everything?
- Are `backlog/` and the first tasks there, and is `AGENTS.md` still intact?
- Does verification run through `scripts/run.sh`?
- Is `Setup status: DONE` set in `AGENTS.md` and everything committed?
- Does a second session continue via `scripts/session-start.sh` without re-asking?
- Note stumbling blocks or unclear points (or let the agent record them as `Learning:`). They are the input for the first retro.

## Language

These files are for humans (English and German). Instructions for agents are in English, but agents talk to you in your language.
