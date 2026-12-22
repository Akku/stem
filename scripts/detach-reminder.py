#!/usr/bin/env python3
"""PostToolUse hook for the Claude desktop app's start_session tool (R-BATCHING hand-off).
Reads the hook JSON on stdin; if a new session was started (its id looks like local_<uuid>), adds one line to the
starter's context naming the exact detach_session call and the archive_session that follows it. A hook cannot call app
tools itself, so this only removes the chance to forget the id. Default is detach: only a brief that makes the session
report back keeps it linked (TASK-614). Silent on anything else; never fails the tool call."""
import json, re, sys
import hooklib

try:
    data = hooklib.read_input()
    if "start_session" not in str(data.get("tool_name", "")): sys.exit(0)
    if hooklib.session_class(str(data.get("session_id") or "")) == "lean": sys.exit(0)  # R-ROUTING, Model classes: no reminder for class lean
    text = json.dumps(data.get("tool_response", ""))
    m = re.search(r"local_[0-9a-f]{8}-[0-9a-f-]{27}", text)
    if not m or "started" not in text.lower(): sys.exit(0)
    brief = json.dumps(data.get("tool_input", "")).lower()
    sid = m.group(0)
    done = ("Then clean up leftovers of earlier sessions and push (handoff skill, step 5 \"Clean up after the start\"). Then, when nothing waits for the user in this session (no open question, approval or test; no unclear leftover file; own work committed), call archive_session on this session "
            "as the last call of the turn, without asking the user (approved, handoff skill, step 5); if something waits, say why you did not.")
    if re.search(r"(do not|don't|never|must not|without) (to )?(report|message|answer|reply)", brief):  # "Never report back to the starting session" is the handoff brief: it used to match the report-back branch below (TASK-614)
        msg = f"Hand-off: session {sid} was started and must not report back. Call detach_session with session_id \"{sid}\" now (R-BATCHING). {done}"
    elif re.search(r"report(s|ing)? (back )?to the starter|batch subsession|report back", brief):
        msg = f"Subsession {sid} was started and must report back: keep it linked, do not call detach_session, do not archive this session (R-BATCHING, Batch execution)."
    else:
        msg = (f"Session {sid} was started. Unless it must report back to you (a batch subsession), it just continues the work: "
               f"call detach_session with session_id \"{sid}\" now (R-BATCHING). {done}")
    hooklib.emit_context("PostToolUse", msg)
except Exception:
    pass
