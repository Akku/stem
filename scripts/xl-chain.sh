#!/usr/bin/env bash
# XL mandate as a chain of terminal sessions (module xl-chain, docs/agent/XL_CHAIN.md). Claude Code only.
#   init TASK-n MAX|open BRIEF   in the chain's own git worktree, once: fix maximum, brief and model.
#                           open: no maximum; needs scripts/local/remaining-task-n.sh, ends at 0 and stops after
#                           3 sessions without a new lowest count (5 more when a usage limit cut them off)
#   next TASK-n             in that worktree: start the next session with `claude --bg`
#   stop TASK-n REASON      anywhere in the repo: record why the chain stops; `next` refuses from then on
#   pause TASK-n            anywhere in the repo: the running session finishes, no new one starts
#   resume TASK-n           anywhere in the repo: lift the pause and go on with the next session
#   note TASK-n TEXT        anywhere in the repo: a lasting note of the user for every session (edit or empty the file to drop it)
#   status TASK-n           anywhere in the repo: maximum, started sessions, watcher, stop reasons
#   watch TASK-n [SECONDS]  anywhere in the repo: start the watcher of an open chain (usage limits, lost sessions)
#                           as a service that outlives the app, terminal and agent that started it. `next` does this
#                           itself when none runs; by hand only after a reboot. SECONDS: trial with a simulated limit
# Only at `init`: XL_CHAIN_MODEL / XL_CHAIN_EFFORT override the model (default opus / high);
# XL_CHAIN_CONFIG_DIR=<dir> pins the account signed in there (own CLAUDE_CONFIG_DIR, parent login variables removed);
# XL_CHAIN_IN_CHECKOUT=1 allows the main checkout on a branch other than main (for unversioned sources);
# XL_CHAIN_CONTEXT=<tokens> sets the context notice threshold of the sessions (default: the project's);
# XL_CHAIN_NOTIFY=<script> is called by the watcher with title and text when the chain ends.
# State: <git common dir>/xl-chain/TASK-n, shared by all worktrees. Deny rules and state limit
# mistakes, they are no sandbox.
# Without launchctl (Linux) the watcher is a plain detached process: not restarted, untested.
# A project may add to every session start with its own scripts/local/xl-chain-hook.sh, sourced by `next` in the
# chain's worktree: it may append to the arrays `dirs` (--add-dir <dir>) and `deny` (rules) and set `note`
# (text added to the start prompt); `main` is the main checkout. It must end with status 0 (a failure stops the
# start), and the watcher runs it with only HOME, PATH, LANG and CLAUDE_CONFIG_DIR.
set -euo pipefail
die() { echo "xl-chain: $*" >&2; exit 2; }

cmd=${1:-}; task=${2:-}
[[ $cmd =~ ^(init|next|stop|status|watch|pause|resume|note)$ && $task =~ ^TASK-[0-9]+(\.[0-9]+)?$ ]] \
  || die "usage: xl-chain.sh init|next|stop|status|watch|pause|resume|note TASK-n [MAX|open BRIEF | REASON | SECONDS | TEXT]"
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
wt=$(git rev-parse --show-toplevel)
cd "$wt"
after=${XL_CHAIN_AFTER:-}; unset XL_CHAIN_AFTER # never passed on to the session it starts
common=$(cd "$(git rev-parse --git-common-dir)" && pwd -P)
state=$common/xl-chain/$task
started() { find "$state" -maxdepth 1 -name 'started-*' 2>/dev/null | wc -l | tr -d ' '; }
get() { cat "$state/$1" 2>/dev/null || true; }
counter=scripts/local/remaining-$(echo "$task" | tr '[:upper:]' '[:lower:]').sh
remaining() {
  local n
  n=$(bash "$counter" | tail -n 1) || return 1
  [[ $n =~ ^[0-9]+$ ]] && echo "$n"
}
# The pinned account must be the only login a chain session can see.
pin_account() {
  local v
  [ -n "$1" ] || return 0
  for v in $(compgen -e | grep -E '^(CLAUDE|ANTHROPIC)' || true); do unset "$v"; done
  export CLAUDE_CONFIG_DIR=$1
}
account() {
  claude auth status 2>/dev/null | python3 -c '
import hashlib, json, sys
d = json.load(sys.stdin)
if not d.get("loggedIn") or not d.get("email"): sys.exit(1)
print(hashlib.sha256("{}|{}".format(d["email"], d.get("orgId")).encode()).hexdigest())' 2>/dev/null
}
watcher() { # prints the pid of the running watcher
  local pid; pid=$(get watch.pid)
  [ -n "$pid" ] && [[ $(ps -p "$pid" -o command= 2>/dev/null) == *xl-watch* ]] && echo "$pid"
}
# A plain background process dies with the tool call, tab or app that started it (TASK-673), so launchd owns it.
start_watcher() {
  local label domain i
  label=local.xl-chain.$(printf %s "$common" | cksum | cut -d ' ' -f 1).$task
  if command -v launchctl >/dev/null; then
    domain=gui/$(id -u)
    python3 - "$state" "$label" "$here/xl-watch.py" "$task" "$@" <<'PY' || return 1
import os, plistlib, sys
state, label, script, *args = sys.argv[1:]
env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "CLAUDE_CONFIG_DIR") if os.environ.get(k)}
log = state + "/watch.log"
with open(state + "/watcher.plist", "wb") as f:
    plistlib.dump({"Label": label, "ProgramArguments": [sys.executable, "-B", script, *args],
                   "WorkingDirectory": open(state + "/worktree").read().strip(),
                   "EnvironmentVariables": {**env, "XL_WATCH_LABEL": label}, "RunAtLoad": True,
                   "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 60,
                   "StandardOutPath": log, "StandardErrorPath": log}, f)
PY
    launchctl bootout "$domain/$label" 2>/dev/null || true # a finished job of the same name
    for i in 1 2 3 4 5; do launchctl bootstrap "$domain" "$state/watcher.plist" 2>/dev/null && break; sleep 1; done
  else
    echo "xl-chain: no launchctl here: the watcher is a plain detached process. Nothing restarts it and it may end with the terminal or app that started it; check 'status'." >&2
    (cd "$(get worktree)" && python3 -c 'import subprocess, sys
subprocess.Popen(sys.argv[2:], stdin=subprocess.DEVNULL, stdout=open(sys.argv[1], "a"), stderr=subprocess.STDOUT, start_new_session=True)' \
      "$state/watch.log" python3 -B "$here/xl-watch.py" "$task" "$@")
  fi
  for i in {1..20}; do watcher >/dev/null && return 0; sleep 0.5; done
  return 1
}
in_checkout=${XL_CHAIN_IN_CHECKOUT:-}
[ "$cmd" = init ] || in_checkout=$(get branch)
if [[ $cmd = init || $cmd = next ]]; then
  if [ -n "$in_checkout" ]; then
    branch=$(git symbolic-ref -q --short HEAD || true)
    [[ -n $branch && $branch != main && $branch != master ]] || die "the main checkout must be on a branch of its own, not '$branch'"
  else
    [ "$(cd "$(git rev-parse --git-dir)" && pwd -P)" != "$common" ] \
      || die "run inside a linked git worktree, never in the main checkout"
  fi
fi

if [ "$cmd" = init ]; then
  max=${3:-}; brief=${4:-}
  [[ $max =~ ^([1-9]|10|open)$ ]] || die "MAX must be 1..10 or open, got '$max'"
  [ -f "$brief" ] || die "no brief file '$brief'"
  [ ! -e "$state/max" ] || die "already initialised; the maximum is fixed"
  if [ "$max" = open ]; then remaining >/dev/null || die "open needs $counter with the open count as its last line"; fi
  config=${XL_CHAIN_CONFIG_DIR:-}; notify=${XL_CHAIN_NOTIFY:-}
  model=${XL_CHAIN_MODEL:-opus}; effort=${XL_CHAIN_EFFORT:-high}
  if [ -n "$notify" ]; then
    [ -x "$notify" ] || die "XL_CHAIN_NOTIFY is not executable: $notify"
    notify=$(cd "$(dirname "$notify")" && pwd -P)/$(basename "$notify")
  fi
  if [ -n "$config" ]; then
    config=$(cd "$config" 2>/dev/null && pwd -P) || die "no folder '$XL_CHAIN_CONFIG_DIR'"
    pin_account "$config"
    who=$(account) || die "nobody is signed in there; the user runs: CLAUDE_CONFIG_DIR='$config' claude auth login"
  fi
  context=${XL_CHAIN_CONTEXT:-}
  [[ -z $context || $context =~ ^[0-9]+$ ]] || die "XL_CHAIN_CONTEXT must be a number of tokens"
  mkdir -p "$state"
  if [ -n "$context" ]; then echo "$context" >"$state/context"; fi
  if [ -n "$config" ]; then echo "$config" >"$state/config"; echo "$who" >"$state/account"; fi
  if [ -n "$in_checkout" ]; then echo "$branch" >"$state/branch"; fi
  if [ -n "$notify" ]; then echo "$notify" >"$state/notify"; fi
  echo "$brief" >"$state/brief"
  echo "$wt" >"$state/worktree"
  echo "$model" >"$state/model"
  echo "$effort" >"$state/effort"
  echo "$max" >"$state/max" # last: marks a complete init
  exit 0
fi
[ -e "$state/max" ] || die "not initialised (init $task MAX BRIEF)"
max=$(cat "$state/max")

case $cmd in
  status)
    echo "max: $max, started: $(started), worktree: $(cat "$state/worktree")"
    if [ "$max" = open ]; then echo "remaining at each start: $(for ((i = 1; i <= $(started); i++)); do get "started-$i/remaining"; done | tr '\n' ' ')"; fi
    id=$(get "started-$(started)/id"); config=$(get config)
    # shellcheck disable=SC2016  # the quotes are part of the command shown to the user
    echo "newest session: ${id:-none}; end it: ${config:+CLAUDE_CONFIG_DIR='$config' }claude stop ${id:-<id>}"
    if pid=$(watcher); then echo "watcher: running ($pid)"
    elif [[ $max = open && ! -e $state/finished && ! -e $state/stop && ! -e $state/paused ]]; then
      echo "watcher: NOT RUNNING, a usage limit would end the chain; start it: bash scripts/xl-chain.sh watch $task"
    else echo "watcher: not running"; fi
    if [ -e "$state/paused" ]; then echo "PAUSED since $(get paused); go on: bash scripts/xl-chain.sh resume $task"; fi
    if [ -s "$state/notes" ]; then echo "notes ($state/notes):"; cat "$state/notes"; fi
    if [ -e "$state/finished" ]; then echo "finished: $(get finished)"; fi
    if [ -e "$state/stop" ]; then echo "stopped:"; cat "$state/stop"; fi ;;
  note)
    [ -n "${3:-}" ] || die "note needs a TEXT"
    echo "- $(date '+%F %T') $3" >>"$state/notes"
    echo "xl-chain: noted; every session reads it at its start and before each block." ;;
  pause)
    [[ ! -e $state/stop && ! -e $state/finished ]] || die "the chain has ended"
    [ "$(started)" -gt 0 ] || die "nothing has started yet"
    [ -e "$state/paused" ] || date '+%F %T' >"$state/paused"
    echo "xl-chain: paused. The running session finishes its work, no new one starts." ;;
  resume)
    [ -e "$state/paused" ] || die "the chain is not paused"
    [[ ! -e $state/stop && ! -e $state/finished ]] || die "the chain has ended"
    last=$(started)
    # Not the login or identity of the agent that types this; `next` pins a set account itself.
    for v in $(compgen -e | grep -E '^(CLAUDE|ANTHROPIC)' | grep -vx CLAUDE_CONFIG_DIR || true); do unset "$v"; done
    rm "$state/paused"
    if [ -e "$state/started-$last/handed-over" ]; then # it asked for a successor during the pause
      id=$(get "started-$last/id"); config=$(get config)
      (pin_account "$config"; claude stop "$id" >/dev/null 2>&1) || true
      cd "$(get worktree)"
      XL_CHAIN_AFTER=$last bash "$here/xl-chain.sh" next "$task" || { date '+%F %T' >"$state/paused"; die "the next session did not start, still paused"; }
    elif [ "$max" = open ]; then
      watcher >/dev/null || start_watcher || die "the watcher did not start, see $state/watch.log"
      echo "xl-chain: resumed. Session $last still runs or was cut off; it or the watcher starts the next one."
    else
      echo "xl-chain: resumed. Session $last starts the next one; if it is gone: XL_CHAIN_AFTER=$last bash scripts/xl-chain.sh next $task"
    fi ;;
  watch)
    [ "$max" = open ] || die "only an open chain has a watcher"
    [[ ! -e $state/stop && ! -e $state/finished ]] || die "the chain has ended"
    [ ! -e "$state/paused" ] || die "the chain is paused, use resume"
    simulate=${3:-}
    [[ $simulate =~ ^[0-9]*$ ]] || die "SECONDS must be a number"
    if pid=$(watcher); then
      [ -n "$simulate" ] || { echo "watcher: already running ($pid)"; exit 0; }
      die "a watcher is running ($pid); a simulated limit needs a chain without one"
    fi
    start_watcher ${simulate:+--simulate-limit "$simulate"} || die "the watcher did not start, see $state/watch.log"
    echo "watcher: running ($(watcher)), log: $state/watch.log" ;;
  stop)
    reason=${3:-}
    [ -n "$reason" ] || die "stop needs a REASON"
    echo "$(date '+%F %T') after session $(started): $reason" >>"$state/stop"
    echo "xl-chain: stopped. Do not start another session." ;;
  next)
    [ ! -e "$state/stop" ] || die "chain is stopped: $(cat "$state/stop")"
    [ ! -e "$state/finished" ] || die "chain is finished: $(get finished)"
    [ "$wt" = "$(cat "$state/worktree")" ] || die "this chain belongs to $(cat "$state/worktree")"
    caller=${CLAUDE_CODE_SESSION_ID:-}
    if [ -n "$caller" ] && grep -qx "$caller" "$state/callers" 2>/dev/null; then
      die "this session already started the next one"
    fi
    last=$(started); k=$((last + 1))
    if [ -n "$after" ]; then # watcher or user replacing session $after, which has ended
      [ "$after" = "$last" ] || die "session $last is the newest, not $after"
    else
      id=$(get "started-$last/id")
      [[ -z $id || ( -n $caller && $caller = "$id"* ) ]] \
        || die "only the current session $id continues the chain (replace a lost one with XL_CHAIN_AFTER=$last)"
    fi
    if [ -e "$state/paused" ]; then
      if [ "$last" -gt 0 ]; then touch "$state/started-$last/handed-over"; fi
      echo "xl-chain: paused by the user, no new session now. This is no problem and no stop: just end your own session."
      exit 0
    fi
    if [ -n "$in_checkout" ] && [ "$branch" != "$in_checkout" ]; then die "checkout is on '$branch', the chain belongs to '$in_checkout'"; fi
    left=
    if [ "$max" = open ]; then
      left=$(remaining) || die "$counter gave no number"
      if [ "$left" = 0 ]; then
        echo "$(date '+%F %T') counter 0 after session $last" >"$state/finished"
        echo "xl-chain: nothing remains, no further session."
        exit 0
      fi
      best=$(get started-1/remaining); flat=0; cut=0
      for ((i = 1; i <= last; i++)); do # sessions since the lowest count so far
        end=$(get "started-$((i + 1))/remaining"); end=${end:-$left}
        if [ "$end" -lt "$best" ]; then best=$end; flat=0; cut=0
        elif [ -e "$state/started-$i/limit" ]; then cut=$((cut + 1))
        else flat=$((flat + 1)); fi
      done
      if [ "$flat" -ge 3 ] || [ "$cut" -ge 5 ]; then
        echo "$(date '+%F %T') after session $last: no progress, still $left open" >>"$state/stop"
        die "chain is stopped: $(get stop)"
      fi
    else
      [ "$k" -le "$max" ] || die "maximum of $max sessions reached"
    fi
    config=$(get config)
    if [ -n "$config" ]; then
      pin_account "$config"
      [ "$(account)" = "$(get account)" ] || die "the account signed in at $config is not the one this chain was set up with"
    fi
    # shellcheck disable=SC2034 # for the project hook
    main=${common%/.git}
    dirs=(); deny=(); note=
    if [ -f scripts/local/xl-chain-hook.sh ]; then
      trap 'echo "xl-chain: scripts/local/xl-chain-hook.sh failed (a command in it, or its last one returned non-zero); no session started" >&2; exit 1' EXIT
      # shellcheck source=/dev/null
      . scripts/local/xl-chain-hook.sh
      trap - EXIT
    fi
    mkdir "$state/started-$k" || die "session $k was already started"
    if [ -n "$left" ]; then echo "$left" >"$state/started-$k/remaining"; fi
    brief=$(cat "$state/brief")
    count="Session $k of at most $max"; closing=; pace="when your part is committed and the mandate is not finished"
    if [ "$max" = open ]; then
      count="Session $k (no fixed maximum, $left items open)"
      pace="work block after block; after a context notice, or when the next block would not fit, commit and"
      closing="Also when nothing is left: 'next' then records the end. 'stop' is only for problems."
    fi
    args=()
    settings=; context=$(get context)
    if [ -n "$in_checkout" ]; then settings='"worktree":{"bgIsolation":"none"}'; fi
    if [ -n "$context" ]; then settings="${settings:+$settings,}\"env\":{\"CONTEXT_WARN_TOKENS\":\"$context\"}"; fi
    if [ -n "$settings" ]; then args+=(--settings "{$settings}"); fi
    prompt="$count in the terminal chain of XL mandate $task. Nobody is watching: never ask, never report to another session. Read $brief and follow it.${note:+
$note}
Never push or merge: the user decides that.
The user may leave notes in $state/notes (often missing or empty): read it now and before each new block; it goes before the brief, not before the rules on stopping below.
Stop the chain when an action you need is refused, a user decision is needed, or a check fails twice without a fix: never work around a refusal; run 'bash scripts/xl-chain.sh stop $task \"<reason>\"', add the line 'Chain stop: <reason>' to the task notes, commit.
Otherwise, $pace, run 'bash scripts/xl-chain.sh next $task' once. No handoff and no other session, also on a context notice: commit your state and use 'next'. $closing
Your last command, in every case: 'claude stop <first 8 characters of \$CLAUDE_CODE_SESSION_ID>' (only your own session)."
    if ! out=$(claude --bg "$prompt" \
      --model "$(cat "$state/model")" --effort "$(cat "$state/effort")" --permission-mode auto \
      --name "xl-${task#TASK-}-$k" ${dirs[@]+"${dirs[@]}"} ${args[@]+"${args[@]}"} \
      --disallowedTools "AskUserQuestion" "Bash(git push:*)" "Bash(git merge:*)" \
      "Bash(git -C * push*)" "Bash(git -C * merge *)" ${deny[@]+"${deny[@]}"} \
      "Bash(*xl-chain.sh init*)" "Bash(*xl-chain.sh pause*)" "Bash(*xl-chain.sh resume*)" "Bash(*xl-chain.sh note*)" "Bash(claude --bg*)" \
      "Bash(*claude auth *)" "Bash(*xl-watch.py*)"); then
      rm -f "$state/started-$k/remaining"
      rmdir "$state/started-$k"
      die "session $k did not start: $out"
    fi
    echo "$out"
    echo "$out" | sed $'s/\x1b\\[[0-9;]*m//g' | grep -oE '\b[0-9a-f]{8}\b' | head -n 1 >"$state/started-$k/id.new" || true
    mv "$state/started-$k/id.new" "$state/started-$k/id"
    if [ -n "$caller" ]; then echo "$caller" >>"$state/callers"; fi
    if [ "$max" = open ] && ! watcher >/dev/null; then
      start_watcher || echo "xl-chain: WARNING, the watcher did not start, a usage limit would end the chain; see $state/watch.log" >&2
    fi ;;
esac
