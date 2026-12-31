#!/usr/bin/env bash
# Reports backlog inconsistencies: Done tasks with unchecked acceptance/DoD boxes, Done tasks whose dependencies are not Done, decision records (ADR) without the required sections or status.
# Usage: scripts/check-backlog.sh [task-file ...]   (default: all tasks). Exit 1 when something is found.
# STEM_CHECK_INDEX=1 (the commit hook, TASK-659): dependency status and duplicate IDs are (also) read from the index, i.e. what is being committed.
set -u
cd "$(dirname "$0")/.." || exit 1
. scripts/lib/status.sh   # TASK-484: status names (ST_TODO/ST_ACTIVE/ST_DONE) from backlog/config.yml or scripts/local/status.conf
files=("$@"); [ ${#files[@]} -gt 0 ] || files=(backlog/tasks/*.md)
status_of() { awk '/^status:/{sub(/^status: */,""); print; exit}' "$@" | sed "s/\r\$//; s/^['\"]//; s/['\"]\$//"; }
bad=0
index=${STEM_CHECK_INDEX:-}
# Duplicate task IDs (e.g. two sessions or two projects creating the same number): always checked across all tasks, including
# archived and completed ones: backlog.md 1.57+ makes 'task list' and 'search' exit with an error while any duplicate exists (TASK-488).
idf=(); for f in backlog/tasks/*.md backlog/archive/tasks/*.md backlog/completed/*.md; do [ -f "$f" ] && idf+=("$f"); done   # an unmatched glob would stop BSD awk
# The commit hook also counts the index alone: a staged duplicate whose file is gone from the work folder would else be committed.
dups=$({ [ ${#idf[@]} -gt 0 ] && awk -F': ' 'FNR==1{n=0} /^id:/&&!n{print tolower($2); n=1}' "${idf[@]}" | sort | uniq -d
  [ -n "$index" ] && git grep -z --cached --no-color -E '^id:' -- ':(glob)backlog/tasks/*.md' ':(glob)backlog/archive/tasks/*.md' ':(glob)backlog/completed/*.md' \
    | tr '\0' '\001' | awk -F'\001' '!seen[$1]++ { v=$NF; sub(/^id: */,"",v); print tolower(v) }' | sort | uniq -d; } | tr -d '\r' | sort -u)
for d in $dups; do echo "duplicate task id: $d (backlog.md 1.57+ refuses 'task list' until repaired: 'backlog doctor' previews a repair)"; bad=1; done
# TASK-485: Done tasks stay in backlog/tasks (R-BACKLOG); 'backlog cleanup' and 'backlog task archive' move them to backlog/completed (2.0) or backlog/archive/tasks (1.54-1.57) and the scripts would no longer see them.
for f in backlog/completed/*.md backlog/archive/tasks/*.md; do
  [ -f "$f" ] || continue
  case "$f" in backlog/completed/*) ;; *) [ "$(status_of "$f")" = "$ST_DONE" ] || continue ;; esac
  echo "Done task outside backlog/tasks: $f (never run 'backlog cleanup' or archive a Done task; move the file back to backlog/tasks, R-BACKLOG)"; bad=1
done
# TASK-444/TASK-334: for tasks set Done on or after STEM_PLAN_CHECK_SINCE (default 2026-11-30): a size-M/L/XL task needs a 'Plan check:' line
# (adjacent states, defect class, sibling-copy search; R-LIFECYCLE plan rules).
since_pc=${STEM_PLAN_CHECK_SINCE:-2026-11-30}
# TASK-641 (R-XL): the counter of an XL task runs only for named task files (the commit hook), never in a scan of all tasks (session start, CI).
if [ $# -gt 0 ]; then xl_count=1; else xl_count=0; fi
# TASK-481: the Done checks run in ONE python process (scripts/check-backlog-done.py; the shell loop below spawned ~15 processes per Done task and took
# minutes on a mature backlog). The shell loop stays as fallback for hosts without python3; a python failure is reported as a problem, never as ok.
xl_was_done() {  # HEAD, or the branch being merged, already holds this task (by ID: a retitled task has a new file name) as Done
  local pre p ref; pre=$(basename "$1"); pre="${pre%% - *} - "
  for ref in HEAD MERGE_HEAD; do
    while IFS= read -r p; do
      case "${p##*/}" in "$pre"*) git show "$ref:$p" 2>/dev/null | grep -qE "$ST_DONE_RE" && return 0 ;; esac
    done < <(git -c core.quotePath=false ls-tree -r --name-only "$ref" backlog/tasks backlog/completed backlog/archive/tasks 2>/dev/null)
  done
  return 1
}
xl_review_shell() {  # ID; 'XL review:' and 'Scope change:' lines on stdin; same gates and texts as xl_review in check-backlog-done.py; prints one problem per line
  local lines all s c t f mc=0 mt=0 mf=0 recent=0 need sha pat code n h subject; lines=$(cat)
  all=$(printf '%s\n' "$lines" | grep -oE '^[[:space:]]*Scope change:|sample [0-9]{1,9}/[0-9]{1,9}, [0-9]{1,9} failed')
  lines=$(printf '%s\n' "$lines" | grep -E '^[[:space:]]*XL review:')
  if ! printf '%s\n' "$all" | grep -q '^sample'; then echo "no 'XL review:' line names its 'sample <checked>/<total>, <failed> failed'"
  else
    while IFS= read -r s; do   # the last sample counts, the largest values since the last scope change show whether something was dropped
      case $s in *"Scope change:") mc=0; mt=0; mf=0; recent=0; continue ;; esac; recent=1
      s=${s#sample }; c=$((10#${s%%/*})); s=${s#*/}; t=$((10#${s%%,*})); s=${s#*, }; f=$((10#${s%% *}))
      [ "$c" -le "$mc" ] || mc=$c; [ "$t" -le "$mt" ] || mt=$t; [ "$f" -le "$mf" ] || mf=$f
    done <<< "$all"
    need=$(((t + 9) / 10)); [ "$need" -ge 10 ] || need=10; [ "$need" -le "$t" ] || need=$t
    if [ "$c" -gt "$t" ] || [ "$f" -gt "$c" ]; then echo "the review sample $c/$t, $f failed is impossible"
    elif [ "$recent" = 1 ] && [ "$c/$t/$f" != "$mc/$mt/$mf" ]; then echo "the last review sample $c/$t, $f failed is smaller than an earlier one: count everything checked so far, failed items stay counted (rework only: 'sample unchanged')"
    elif [ "$c" -lt "$need" ]; then echo "the review sample $c/$t is too small (at least $need)"
    elif [ "$c" -lt "$t" ] && [ $((f * 20)) -ge "$c" ]; then echo "$f of $c sampled items failed (5 % or more): extend the sample or check every item"; fi
  fi
  sha=$(printf '%s\n' "$lines" | tail -1 | grep -oE 'up to [0-9a-f]{7,40}([^0-9A-Za-z]|$)' | tail -1 | sed -E 's/^up to ([0-9a-f]+).*/\1/')
  if [ -z "$sha" ]; then echo "the last 'XL review:' line names no reviewed commit ('up to <commit>')"; return; fi
  if ! git merge-base --is-ancestor "$sha" HEAD 2>/dev/null; then echo "the reviewed commit $sha is not in the history of this branch (after a rebase the reviewer confirms the new commit in a new line, then the user accepts; shallow clone: git fetch --unshallow)"; return; fi
  pat="(^|[^A-Za-z0-9-])$(printf %s "$1" | sed 's/\./\\./g')([^0-9.]|\$)"
  code=$({ git diff --cached --no-renames --name-only -z
    git log --format='%H %s' "$sha..HEAD" | while read -r h subject; do
      printf '%s\n' "${subject%%:*}" | grep -qiE "$pat" && {   # a merge: only what was resolved by hand
        git show --remerge-diff --no-renames --format= --name-only -z "$h" 2>/dev/null || git diff-tree --cc --no-commit-id --name-only -r -z "$h"; }
    done; } | tr '\0' '\n' | awk 'NF { l = tolower($0) }
      NF && (l !~ /^(backlog|docs\/agent)\/|\.(md|txt|rst|adoc)$/ || l ~ /(^|\/)((requirements|constraints)[^\/]*|cmakelists)\.txt$/)' | LC_ALL=C sort -u)
  if [ -n "$code" ]; then
    n=$(printf '%s\n' "$code" | wc -l | tr -d ' '); if [ "$n" -gt 1 ]; then n=" and $((n - 1)) more"; else n=""; fi
    echo "code changed after the reviewed commit $sha: $(printf '%s\n' "$code" | head -1)$n (review these changes, then add a new 'XL review:' line)"
  fi
}
xl_checks_shell() {  # FILE ID STATUS; same gates and texts as xl_problems in check-backlog-done.py (without its time limit)
  local s out rc last notes msg; notes=$(notes_of "$1"); msg="$2: size-XL task Done but"
  if [ "$3" = "$ST_ACTIVE" ]; then
    [ "$ST_ACTIVE" = "$ST_TODO" ] && return   # only two status names: no start gate possible
    printf '%s\n' "$notes" | grep -qE '^[[:space:]]*Alignment:[[:space:]]*[0-9]{4}-[0-9]{2}-[0-9]{2}' || { echo "$2: size-XL task In Progress without an 'Alignment: <date>, ...' notes line (align with the user first); R-XL, docs/agent/XL.md"; bad=1; }
    return
  fi
  xl_was_done "$1" && return
  s="scripts/local/remaining-$(printf %s "$2" | tr 'A-Z' 'a-z').sh"; out=""
  if [ ! -f "$s" ] || [ -z "$(git ls-files -- "$s" 2>/dev/null)" ]; then out="the counter $s is missing or not in git"
  elif [ -n "$(git diff --name-only -- "$s" 2>/dev/null)" ]; then out="the counter $s has unstaged changes (stage the version that counts)"
  elif [ "$xl_count" = 1 ]; then
    last=$(bash "$s" 2>/dev/null </dev/null); rc=$?; last=$(printf '%s\n' "$last" | awk 'NF{l=$0} END{gsub(/^[[:space:]]+|[[:space:]]+$/,"",l); print l}')
    if [ "$rc" -ne 0 ]; then out="the counter $s failed (exit $rc)"
    elif ! [[ $last =~ ^[0-9]+$ ]]; then out="the last output line of $s is not a number"
    elif ! [[ $last =~ ^0+$ ]]; then out="the counter $s reports $last open item(s)"; fi
  fi
  [ -z "$out" ] || { echo "$msg $out; R-XL, docs/agent/XL.md"; bad=1; }
  if ! printf '%s\n' "$notes" | grep -qE '^[[:space:]]*XL review:[[:space:]]*[^<[:space:]]'; then
    echo "$msg no 'XL review: <who>, <scope>, <result>' notes line (independent review); R-XL, docs/agent/XL.md"; bad=1
    printf '%s\n' "$notes" | grep -qE '^[[:space:]]*user-accepted:[[:space:]]*[^<[:space:]]' || { echo "$msg no 'user-accepted: <what>' notes line (only the user accepts); R-XL, docs/agent/XL.md"; bad=1; }
    return
  fi
  while IFS= read -r out; do [ -z "$out" ] || { echo "$msg $out; R-XL, docs/agent/XL.md"; bad=1; }
  done < <(printf '%s\n' "$notes" | tr -d '\r' | grep -E '^[[:space:]]*(XL review|Scope change):[[:space:]]*[^<[:space:]]' | xl_review_shell "$2")
  if ! printf '%s\n' "$notes" | awk '/^[[:space:]]*XL review:[[:space:]]*[^<[:space:]]/{a=0} /^[[:space:]]*user-accepted:[[:space:]]*[^<[:space:]]/{a=1} END{exit !a}'; then
    echo "$msg no 'user-accepted: <what>' notes line after the last 'XL review:' line (only the user accepts); R-XL, docs/agent/XL.md"; bad=1
  fi
}
done_checks_shell() {
for f in "${files[@]}"; do
  [ -f "$f" ] || continue
  st=$(status_of "$f"); [ "$st" = "$ST_DONE" ] || [ "$st" = "$ST_ACTIVE" ] || continue
  id=$(awk -F': ' '/^id:/{print $2; exit}' "$f" | tr -d "\r'\"")
  if is_xl "$f"; then xl_checks_shell "$f" "$id" "$st"; fi
  [ "$st" = "$ST_DONE" ] || continue
  open=$(grep -c '^- \[ \] #' "$f" || true)
  # Usage probe (docs/agent/PROBES.md): an unchecked AC with its own '[probe: <this task>#<ac>]' marker may stay open
  # while exactly one 'probe.py fire <id>' call exists in the staged/tracked code (backlog, docs and .github excluded).
  tid=$(awk -F': ' '/^id:/{print $2; exit}' "$f")
  while IFS= read -r ln; do
    n=${ln#- \[ \] #}; n=${n%% *}
    case "$ln" in *"[probe: $tid#$n]") ;; *) continue ;; esac
    calls=$(git grep --cached -h -F "probe.py fire $tid#$n " -- . ':!backlog' ':!docs' ':!.github' 2>/dev/null | wc -l | tr -d ' ')
    [ "$calls" = 1 ] && open=$((open - 1))
  done < <(sed -n '/<!-- AC:BEGIN -->/,/<!-- AC:END -->/p' "$f" | grep '^- \[ \] #')
  if [ "$open" -gt 0 ]; then echo "$id: Done with $open unchecked box(es) (an AC only later real use can prove: usage probe, docs/agent/PROBES.md)"; bad=1; fi
  upd_d=$(awk -F"'" '/^updated_date:/{print substr($2,1,10); exit}' "$f")
  if [ -n "$upd_d" ] && [ ! "$upd_d" \< "$since_pc" ]; then
    if grep -qE '^  - size-([ML]|XL)$' "$f" && ! grep -q '^Plan check:' "$f"; then echo "$id: size-M/L/XL task Done without a 'Plan check:' line (adjacent states, defect class, search for sibling copies; R-LIFECYCLE plan rules)"; bad=1; fi
  fi
  for dep in $(awk '/^dependencies:/{d=1; next} d&&/^  - /{print $2; next} d{exit}' "$f"); do
    pre=$(echo "${dep%-*}" | tr 'A-Z' 'a-z'); n=${dep##*-}   # honours custom task prefixes and zero-padded ids
    df=$(find backlog/tasks -maxdepth 1 -name '*.md' 2>/dev/null | grep -iE "/${pre}-0*${n} -" | head -1); cf=""
    [ -z "$index" ] || cf=$(git ls-files -z -- ':(glob)backlog/tasks/*.md' | tr '\0' '\n' | grep -iE "/${pre}-0*${n} -" | head -1)
    if [ -n "$cf" ]; then ds=$(git show ":$cf" | status_of)
    elif [ -z "$df" ]; then continue
    elif [ -n "$index" ]; then ds=""   # only in the work folder: not Done in this commit
    else ds=$(status_of "$df"); fi
    [ "$ds" = "$ST_DONE" ] || { echo "$id: Done but depends on $dep which is not Done${index:+ in this commit}"; bad=1; }
  done
done
}
if command -v python3 >/dev/null 2>&1 && [ -f scripts/check-backlog-done.py ]; then
  pyout=$(STEM_PLAN_CHECK_SINCE=$since_pc STEM_XL_COUNT=$xl_count python3 scripts/check-backlog-done.py "${files[@]}"); pyrc=$?
  while IFS= read -r ln; do
    case "$ln" in
      '') ;;
      *) echo "$ln" ;;
    esac
  done <<< "$pyout"
  case $pyrc in 0) ;; 1) bad=1 ;; *) echo "check-backlog: scripts/check-backlog-done.py failed (exit $pyrc)"; bad=1 ;; esac
else
  done_checks_shell
fi
# TASK-526: a To Do task labeled 'waiting' needs a 'Wait:' line naming its outside event, or session start cannot surface it when the event happens. Notice only.
nowait=()
while IFS= read -r id; do [ -n "$id" ] && nowait+=("$id"); done < <(awk -v todo="$ST_TODO" '
  FNR==1 { if (fm_done && st==todo && wl && !wt) print id; fm=0; fm_done=0; st=""; id=""; wl=0; wt=0; inl=0 }
  /^---/ && !fm_done { if (fm) fm_done=1; else fm=1; next }
  fm && !fm_done {
    if ($0 ~ /^status:/) { st=$0; sub(/^status: */,"",st); gsub(/\r|^["\047]|["\047]$/,"",st) }
    else if ($0 ~ /^id:/) { id=$0; sub(/^id: */,"",id) }
    if ($0 ~ /^labels:/) { inl=1; if ($0 ~ /[[, ]waiting[],]/) wl=1; next }
    if (inl && $0 ~ /^[[:space:]]*-[[:space:]]*waiting[[:space:]]*\r?$/) wl=1
    else if ($0 !~ /^[[:space:]]+-/) inl=0
    next }
  /^Wait:/ { wt=1 }
  END { if (fm_done && st==todo && wl && !wt) print id }' "${files[@]}" 2>/dev/null)
if [ ${#nowait[@]} -gt 0 ]; then echo "notice: ${#nowait[@]} task(s) labeled 'waiting' lack a 'Wait:' line naming the outside event (session start cannot surface them): ${nowait[*]:0:6}"; fi
# TASK-616: a probe call whose AC is closed or has no marker is a leftover in productive code (docs/agent/PROBES.md). Notice only.
if [ -f scripts/probe.py ] && command -v python3 >/dev/null 2>&1; then
  stray=$(python3 scripts/probe.py stray 2>/dev/null); [ -n "$stray" ] && echo "notice: $stray"
fi
# Decision records (R-DECISION): sections Context, Decision, Consequences and a valid status.
for d in backlog/decisions/*.md; do
  [ -f "$d" ] || continue
  did=$(awk -F': ' '/^id:/{print $2; exit}' "$d"); [ -n "$did" ] || did=$(basename "$d")
  for s in Context Decision Consequences; do
    grep -q "^## $s\$" "$d" || { echo "$did: decision record lacks section '## $s'"; bad=1; }
  done
  st=$(awk -F': ' '/^status:/{print $2; exit}' "$d" | tr -d "'\"")
  case "$st" in proposed|accepted|rejected|"superseded by "?*) ;; *) echo "$did: invalid decision status '$st'"; bad=1;; esac
done
# TASK-484 extension point: a project-owned scripts/local/check-backlog-extra.sh adds local checks without editing this file. It runs from the
# repository root with the same task-file arguments (none = all tasks), prints one problem per line; a non-zero exit counts as a problem.
if [ -f scripts/local/check-backlog-extra.sh ]; then bash scripts/local/check-backlog-extra.sh "$@" || bad=1; fi
exit $bad
