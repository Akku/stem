#!/usr/bin/env bash
# TASK-487: compare installed tool versions with the pinned ones. Changes nothing; prints nothing when all match.
#   bash scripts/dependency-check.sh               one line per missing or mismatching tool, exit 1 if any
#   bash scripts/dependency-check.sh --version N   print the pinned version of N (installers and docs read it from here)
# Sources: scripts/dependencies (STEM-owned) and scripts/local/dependencies (project-owned; an entry overrides one by name).
# Line format: name version [check command]; '#' starts a comment. Without a check command the entry is a list only.
# 'name:also version' accepts one more installed version of name silently (migration window, TASK-488), '^version' also every later one of the same major (TASK-630); --version still prints the main one.
# The check command is one simple command (split on spaces; no quotes, pipes or globs).
# backlog.md gets the exact switch command: npm installs a pinned version, Homebrew cannot (a brew install is removed first).
# The agent tells the user and runs the command only after the user's yes: it changes the CLI for every project on the machine.
set -u
here=$(cd "$(dirname "$0")" && pwd)
entries=$(cat "$here/dependencies" "$here/local/dependencies" 2>/dev/null | tr -d '\r' | sed 's/#.*//' | awk 'NF >= 2 { $1 = $1; print }')
pinned() { printf '%s\n' "$entries" | awk -v n="$1" '$1 == n { v = $2 } END { if (v != "") print v }'; }
if [ "${1:-}" = "--version" ]; then v=$(pinned "${2:-}"); [ -n "$v" ] && echo "$v" && exit 0; echo "no pinned version for ${2:-?}" >&2; exit 1; fi
names=$(printf '%s\n' "$entries" | awk '!seen[$1]++ { print $1 }')
rc=0
for n in $names; do
  line=$(printf '%s\n' "$entries" | awk -v n="$n" '$1 == n' | tail -1)  # last wins: local after STEM
  want=$(echo "$line" | awk '{ print $2 }'); cmd=$(echo "$line" | cut -d' ' -f3-)
  [ "$cmd" = "$line" ] || [ -z "$cmd" ] && continue  # list only
  bin=${cmd%% *}
  have=""; command -v "$bin" >/dev/null 2>&1 && have=$($cmd 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
  [ "$have" = "$want" ] && continue
  printf '%s\n' "$entries" | awk -v n="$n:also" -v h="$have" '
    function from(v, min,  a, b) { split(v, a, "."); split(min, b, "."); if (a[1]+0 != b[1]+0) return 0
      return a[2]+0 != b[2]+0 ? a[2]+0 > b[2]+0 : a[3]+0 >= b[3]+0 }
    $1 == n && ($2 == h || (substr($2, 1, 1) == "^" && from(h, substr($2, 2)))) { f = 1 } END { exit !f }' && [ -n "$have" ] && continue
  rc=1
  fix=""
  if [ "$n" = backlog.md ]; then
    fix="npm i -g backlog.md@$want"
    p=$(command -v "$bin" 2>/dev/null); t=$( [ -n "$p" ] && readlink "$p" 2>/dev/null)
    case "$p $t" in *Cellar/backlog-md*|*homebrew*backlog-md*) fix="brew uninstall backlog-md && $fix" ;; esac
  fi
  if [ -z "$have" ] && command -v "$bin" >/dev/null 2>&1; then
    msg="DEPENDENCY UNREADABLE: $n is installed but '$cmd' printed no version (broken install?); STEM expects $want."
  elif [ -z "$have" ]; then
    msg="DEPENDENCY MISSING: $n not found; STEM expects $want."
  else
    dir=$([ "$(printf '%s\n%s\n' "$have" "$want" | sort -V | tail -1)" = "$have" ] && echo newer || echo older)
    msg="DEPENDENCY MISMATCH: $n $have installed, STEM expects $want ($dir versions can break STEM scripts)."
    # upgrade order (TASK-488): the tool is machine-wide, and projects on an older STEM still expect $have and misread the new tool's files
    [ "$dir" = older ] && msg="$msg Before upgrading, bring every other STEM project on this machine to a STEM version that pins $want (stem-update), or they break and ask to switch back."
  fi
  echo "$msg After a switch, run the own verify command (tests too) of every project that uses $n and search them for pins of the old version. Tell the user and switch only after their yes (affects every project on this machine)$([ -n "$fix" ] && echo ": $fix" || echo "; ask the user how they install $n")"
done
exit "$rc"
