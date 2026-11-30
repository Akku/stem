#!/usr/bin/env bash
# Sourced helper (TASK-333, batched TASK-481): done_since FILE SINCE_UTC ("YYYY-MM-DD HH:MM") succeeds when the task reached Done in the window.
# Uses the newest commit that touched the 'status: Done' line (a relabel or edit of an old Done task does not count).
# Falls back to updated_date for files without git history or with uncommitted changes.
# Batching: the first call per SINCE value asks scripts/done_since.py once for ALL backlog/tasks/*.md files (one git log), later calls only match the answer
# (no process per task; cost used to be several processes x tasks). Files outside backlog/tasks and hosts without python3 use the per-file path below.
_DS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)
. "$_DS_DIR/lib/status.sh"   # TASK-484: ST_DONE, ST_DONE_RE
_DS_SINCE="" _DS_LIST="" _DS_READY=0
_done_since_file() {
  local f=$1 since=$2 u c
  grep -qE "$ST_DONE_RE" "$f" || return 1
  u=$(awk -F"'" '/^updated_date:/{s=$2; sub(/T/, " ", s); print substr(s,1,16); exit}' "$f")
  [ -n "$u" ] || u=$(awk -F"'" '/^created_date:/{s=$2; sub(/T/, " ", s); print substr(s,1,16); exit}' "$f")
  [ -z "$since" ] && return 0
  [[ "$u" < "$since" ]] && return 1   # cheap prefilter: a Done transition always bumps updated_date
  if [ -n "$(git log -1 --format=%H -- "$f" 2>/dev/null)" ] && git diff --quiet HEAD -- "$f" 2>/dev/null; then
    c=$(TZ=UTC git log -1 --format=%cd --date=format-local:'%Y-%m-%d %H:%M' -G"^status: [\"']?$(_st_re "$ST_DONE")" -- "$f" 2>/dev/null)
    [ -n "$c" ] || return 0
    [[ "$c" > "$since" || "$c" = "$since" ]]
  else
    return 0
  fi
}
done_since() {
  local f=$1 since=$2 nl=$'\n'
  case "$f" in
    backlog/tasks/*.md) ;;
    *) _done_since_file "$f" "$since"; return ;;
  esac
  if [ "$_DS_READY" != 1 ] || [ "$_DS_SINCE" != "$since" ]; then
    command -v python3 >/dev/null 2>&1 && [ -f "$_DS_DIR/done_since.py" ] || { _done_since_file "$f" "$since"; return; }
    _DS_LIST=$(python3 "$_DS_DIR/done_since.py" "$since" 2>/dev/null) || { _done_since_file "$f" "$since"; return; }
    _DS_SINCE=$since _DS_READY=1
  fi
  case "$nl$_DS_LIST$nl" in *"$nl$f$nl"*) return 0 ;; esac
  return 1
}
