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
# TASK-641: XL mandates (R-XL). is_xl FILE: true when the frontmatter labels hold size-XL. notes_of FILE: the Implementation Notes section.
is_xl() {
  awk '{ sub(/\r$/,"") } /^---/ { if (fm) exit; fm=1; next }
    fm && /^labels:/ { inl=1; l=tolower($0); if (l ~ /[[, "\047]size-xl[], "\047]/ || l ~ /[[, "\047]size-xl$/) { ok=1; exit } next }
    fm && inl { if ($0 !~ /^[[:space:]]*-/) { inl=0; next } l=tolower($0); gsub(/^[[:space:]]*-[[:space:]]*|["\047]|[[:space:]]+$/,"",l); if (l=="size-xl") { ok=1; exit } }
    END { exit !ok }' "$1" 2>/dev/null
}
notes_of() { sed -n '/<!-- SECTION:NOTES:BEGIN -->/,/<!-- SECTION:NOTES:END -->/p' "$1" 2>/dev/null | tr -d '\r'; }
