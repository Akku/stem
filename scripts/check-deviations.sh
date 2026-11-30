#!/usr/bin/env bash
# TASK-484: checks the project's list of deliberate local deviations from STEM-owned files (scripts/local/deviations.txt), so an update that overwrote one is noticed.
# List format, one rule per line ('#' starts a comment): <path> | present|absent | <fixed text>   (plain substring, not a regex; path relative to the repository root)
#   scripts/session-start.sh | present | my-local-line      the file must contain this text (the deviation is in place)
#   scripts/retro-metrics.sh | absent  | old-upstream-text   the file must not contain it (upstream text the project replaced)
# Usage: scripts/check-deviations.sh [--files]   exit 1 and one line per broken rule; --files prints the distinct paths instead (stem-update merges these with git merge-file).
# No list = nothing to check (exit 0). Prefer the config route (scripts/lib/stem_status.py, scripts/local/*-extra.sh hooks) over a deviation; use this list for what they cannot cover.
set -u
cd "$(dirname "$0")/.." || exit 1
list=scripts/local/deviations.txt
[ -f "$list" ] || exit 0
if [ "${1:-}" = "--files" ]; then
  awk -F'|' '/^[[:space:]]*#/||NF<3{next}{gsub(/^[ \t]+|[ \t]+$/,"",$1); print $1}' "$list" | sort -u; exit 0
fi
bad=0; n=0
while IFS= read -r line || [ -n "$line" ]; do
  [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
  n=$((n+1))
  path=$(printf '%s' "$line" | cut -d'|' -f1 | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
  mode=$(printf '%s' "$line" | cut -d'|' -f2 | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
  text=$(printf '%s' "$line" | cut -d'|' -f3- | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
  if [ -z "$path" ] || [ -z "$text" ] || { [ "$mode" != present ] && [ "$mode" != absent ]; }; then echo "$list:$n: malformed rule (path | present|absent | text): $line"; bad=1; continue; fi
  if [ ! -f "$path" ]; then echo "deviation: $path is missing"; bad=1; continue; fi
  if grep -qF -- "$text" "$path"; then found=1; else found=0; fi
  if [ "$mode" = present ] && [ $found = 0 ]; then echo "deviation lost: $path no longer contains '$text' (an update may have overwritten it; re-apply, see stem-update merge path)"; bad=1; fi
  if [ "$mode" = absent ] && [ $found = 1 ]; then echo "deviation lost: $path contains '$text' again (an update may have overwritten it)"; bad=1; fi
done < "$list"
exit $bad
