#!/usr/bin/env bash
# Compact-output wrapper: runs a command, keeps the full log out of the context,
# prints only status, exit code, duration, a short tail and the log path.
# Logs go to <repo>/.agent-logs/ (git-ignored by its own .gitignore, survives a reboot),
# outside a git repository to $TMPDIR/agent-logs; AGENT_LOG_DIR overrides both.
# The 'evidence:' line is a durable pointer to cite in task notes.
# After each run, logs in <repo>/.agent-logs/ older than AGENT_LOG_KEEP_DAYS (default 30, 0 = keep all) are
# deleted unless their file name appears under backlog/ or docs/ (cited evidence) or in AGENT_LOG_REFS (extra paths, ':'-separated).
# Each run is added to runs.tsv in the log folder (label, result, wall and CPU seconds); scripts/run_stats.py prints a RUN TIME line when
# a run was far slower than usual or the label's runs grew strongly (columns and thresholds: its header). A run ended by a signal to this
# wrapper counts as FAIL and always gets exit code 143 there; KILL leaves no record.
# Usage: scripts/run.sh <label> <command> [args...]
# The wrapper exits with the ORIGINAL exit code of the command.
# Python compilation uses the log directory by default, including for external sources.
# An explicit PYTHONPYCACHEPREFIX is preserved.
set -u
[ $# -ge 2 ] || { echo "usage: $0 <label> <command> [args...]" >&2; exit 2; }
label=$1; shift
root=$(git rev-parse --show-toplevel 2>/dev/null) || root=
if [ -n "$root" ]; then deflt="$root/.agent-logs"; else deflt="${TMPDIR:-/tmp}/agent-logs"; fi
logdir=${AGENT_LOG_DIR:-$deflt}
mkdir -p "$logdir"
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-$(cd "$logdir" && pwd)/python-cache}"
[ -n "$root" ] && [ "$logdir" = "$root/.agent-logs" ] && [ ! -e "$logdir/.gitignore" ] && echo '*' >"$logdir/.gitignore"
log="$logdir/$(date +%Y%m%d-%H%M%S)-${label//[^A-Za-z0-9_-]/_}-$$.log"  # PID keeps parallel runs with the same label apart
start=$(date +%s)
record() {  # $1 = result, $2 = exit code, $3 = wall, $4 = user, $5 = system seconds: one line in runs.tsv, then the RUN TIME hint
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$start" "${label//[^A-Za-z0-9_-]/_}" "$1" "$2" "$3" \
    "$(LC_ALL=C awk -v u="$4" -v s="$5" 'BEGIN{printf "%.1f", u+s}')" "$(basename "$log")" >>"$logdir/runs.tsv"
  local rs; rs="$(dirname "$0")/run_stats.py"
  [ -f "$rs" ] && command -v python3 >/dev/null 2>&1 && { python3 "$rs" notice "$logdir/runs.tsv" "$(basename "$log")" 2>/dev/null || true; }
}
trap 'rm -f "$log.time"; record FAIL 143 "$(( $(date +%s) - start ))" 0 0' EXIT  # bash runs this at once when a signal ends the wrapper
TIMEFORMAT='%R %U %S'
{ time "$@" >"$log" 2>&1; } 2>"$log.time"
code=$?
trap - EXIT
read -r wall user sys < <(tail -n 1 "$log.time" | tr , .); rm -f "$log.time"  # some locales print a decimal comma
dur=$(( $(date +%s) - start ))
if [ "$code" -eq 0 ]; then status=PASS; else status=FAIL; fi
echo "status: $status"
echo "exit_code: $code"
echo "duration: ${dur}s"
echo "lines: $(wc -l <"$log" | tr -d ' ')"
echo "log: $log"
ptr=$log; [ -n "$root" ] && ptr=${log#"$root"/}  # repo-relative when inside the repo
echo "evidence: run.sh $label $status $ptr"
# Short hint for the summary line (test counts etc.); anchored at the line start so passing test names that contain 'failed' do not match; adapt per project.
grep -E -m3 '^ℹ (pass|fail) |^(# )?(pass|fail) [0-9]|^Tests?:? +[0-9]|^=+ .*(passed|failed)|^[0-9]+ (passing|failing)|^Ran [0-9]+ tests?|^(OK|FAILED)( \(|$)' "$log" | sed 's/^/summary: /' || true
if [ "$code" -ne 0 ]; then
  echo "--- last 15 lines ---"
  tail -n 15 "$log"
fi
record "$status" "$code" "${wall:-$dur}" "${user:-0}" "${sys:-0}"
# Context notice (R-BATCHING) for agents without a prompt hook and inside batches: silent unless the agent's session log is found and the context is large.
# Not in Claude Code: its hook covers the main session, and here a subagent (whose log this is not) cannot be told apart.
cc="$(dirname "$0")/context-check.py"
[ -z "${CLAUDECODE:-}" ] && [ -f "$cc" ] && command -v python3 >/dev/null 2>&1 && { python3 "$cc" --auto --notice-only 2>/dev/null || true; }
keep=${AGENT_LOG_KEEP_DAYS:-30}
if [ -n "$root" ] && [ "$logdir" = "$root/.agent-logs" ] && [ "$keep" -gt 0 ] 2>/dev/null; then
  refs=(); for r in "$root/backlog" "$root/docs"; do [ -e "$r" ] && refs+=("$r"); done
  IFS=: read -r -a extra <<<"${AGENT_LOG_REFS:-}"; for r in ${extra[@]+"${extra[@]}"}; do [ -e "$r" ] && refs+=("$r"); done
  find "$logdir" -maxdepth 1 -name '*.log' -mtime +"$keep" 2>/dev/null | while IFS= read -r old; do
    [ ${#refs[@]} -gt 0 ] && grep -rqF "$(basename "$old")" "${refs[@]}" 2>/dev/null && continue
    rm -f "$old"
  done
fi
exit "$code"
