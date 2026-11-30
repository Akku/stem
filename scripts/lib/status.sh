# Sourced helper (TASK-484): defines ST_TODO, ST_ACTIVE, ST_DONE (status names) and ST_DONE_RE (a grep -E pattern matching a task file's
# 'status:' line for the Done status, also when the value is quoted). Source: scripts/lib/stem_status.py (env, scripts/local/status.conf,
# backlog/config.yml, defaults To Do / In Progress / Done). Without python3 the defaults apply. Root: $STEM_STATUS_ROOT, else this repository.
_stl=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [ -z "${ST_DONE:-}" ]; then
  command -v python3 >/dev/null 2>&1 && eval "$(python3 "$_stl/stem_status.py" --shell ${STEM_STATUS_ROOT:+"$STEM_STATUS_ROOT"} 2>/dev/null)"
  : "${ST_TODO:=To Do}" "${ST_ACTIVE:=In Progress}" "${ST_DONE:=Done}"
fi
_st_re() { printf '%s' "$1" | sed 's/[][\.*^$(){}?+|/]/\\&/g'; }
ST_DONE_RE="^status: [\"']?$(_st_re "$ST_DONE")([\"']?[[:space:]]*)\$"
ST_ACTIVE_RE="^status: [\"']?$(_st_re "$ST_ACTIVE")([\"']?[[:space:]]*)\$"
unset _stl
