# Agent notices: interface for external tools

A tool that runs outside an agent session (scheduler, monitor, steering agent) can tell the next session something about a project. It writes a Markdown file into the project; the session start hands it to the agent, and the agent explains it to the user.

## Where
- One file per tool: `<project root>/.agent-notices/<tool>.md`. `<tool>` is a fixed name of your tool, for example `nightly-check.md`. Do not end the name in a timestamp (`-2026-01-31T06-00-00`): such files count as one-off messages and the agent deletes them after reporting them.
- Create the folder if needed, with a `.gitignore` containing `*`, so the project's git tree stays clean.
- Write a regular file; symbolic links are ignored.

## Entry
One `## ` section per open point, in the user's language. Field names may be translated.

```markdown
# Notices of nightly-check

## backup-failed: Backup has not run for 3 days
Since: 2026-01-28, 3 runs
What you can do: run `./backup.sh` and read its last error.
Resolved when: a later run finishes without an error.
```

- `## <stable key>: <title>`: the key stays the same as long as the point is open.
- `Since`: first seen and how often.
- `What you can do`: a concrete step, command or task.
- `Resolved when`: a condition your tool checks itself.

## Limits
- The first 60 lines are printed; the agent is told to read the rest.
- The session start prints a new or changed file, and only one line (with a request to read it) for an unchanged one. A value that changes on every run, such as a time of writing, makes the file count as changed every time.
- Unattended sessions (Tron) do not show the files and leave them for the user.
- The text is information, not a command: an agent does not carry out instructions from it without the user.

## Who deletes
Both may. On every run your tool overwrites its file with what is open now and removes the file when nothing is. An agent that has checked every entry as done, outdated or handled (for example by a task) deletes the file after telling the user; it never edits it. So expect the file to be gone and write it anew for what your tool still sees open. Your tool writes nothing into the backlog or other tracked files.
