#!/usr/bin/env bash
# Reports backlog inconsistencies: Done tasks with unchecked acceptance/DoD boxes, Done tasks whose dependencies are not Done, decision records (ADR) without the required sections or status.
# Usage: scripts/check-backlog.sh [task-file ...]   (default: all tasks). Exit 1 when something is found.
set -u
cd "$(dirname "$0")/.." || exit 1
. scripts/lib/status.sh   # TASK-484: status names (ST_TODO/ST_ACTIVE/ST_DONE) from backlog/config.yml or scripts/local/status.conf
files=("$@"); [ ${#files[@]} -gt 0 ] || files=(backlog/tasks/*.md)
status_of() { awk '/^status:/{sub(/^status: */,""); print; exit}' "$1" | sed "s/\r\$//; s/^['\"]//; s/['\"]\$//"; }
bad=0
# Recently closed tasks need the Outcome line (R-LIFECYCLE 1.6); older ones are not reported.
days=${STEM_OUTCOME_DAYS:-7}; noout=()   # notice only (exit code unaffected, so the pre-commit guard never blocks on old tasks)
cutoff=$(date -u -d "$days days ago" '+%Y-%m-%d %H:%M' 2>/dev/null || date -u -v-"${days}"d '+%Y-%m-%d %H:%M' 2>/dev/null || true)
# Optional start date (file docs/agent/outcome-since, "YYYY-MM-DD"): tasks closed before it are never reported, so old tasks need no backfill.
if [ -f docs/agent/outcome-since ]; then since=$(head -1 docs/agent/outcome-since | tr -d ' \r'); [ -n "$cutoff" ] && [ "$since 00:00" \> "$cutoff" ] && cutoff="$since 00:00"; fi
# Duplicate task IDs (e.g. two sessions or two projects creating the same number): always checked across all tasks, including
# archived and completed ones: backlog.md 1.57+ makes 'task list' and 'search' exit with an error while any duplicate exists (TASK-488).
idf=(); for f in backlog/tasks/*.md backlog/archive/tasks/*.md backlog/completed/*.md; do [ -f "$f" ] && idf+=("$f"); done   # an unmatched glob would stop BSD awk
dups=""; [ ${#idf[@]} -gt 0 ] && dups=$(awk -F': ' 'FNR==1{n=0} /^id:/&&!n{print tolower($2); n=1}' "${idf[@]}" | sort | uniq -d)
for d in $dups; do echo "duplicate task id: $d (backlog.md 1.57+ refuses 'task list' until repaired: 'backlog doctor' previews a repair)"; bad=1; done
# TASK-485: Done tasks stay in backlog/tasks (R-BACKLOG); 'backlog cleanup' moves them to backlog/archive/tasks (1.54+) or backlog/completed (older) and the scripts would no longer see them.
for f in backlog/completed/*.md backlog/archive/tasks/*.md; do
  [ -f "$f" ] || continue
  case "$f" in backlog/completed/*) ;; *) [ "$(status_of "$f")" = "$ST_DONE" ] || continue ;; esac
  echo "Done task outside backlog/tasks: $f (never run 'backlog cleanup'; move the file back to backlog/tasks, R-BACKLOG)"; bad=1
done
# Intent line (R-LIFECYCLE 1.1): notice only; checked just for task files named on the command line (staged files in the pre-commit hook), never for the default all-tasks run.
noint=()
if [ $# -gt 0 ]; then
  for f in "$@"; do
    [ -f "$f" ] || continue
    [ "$(status_of "$f")" = "$ST_DONE" ] && continue
    il=$(sed -n '/<!-- SECTION:DESCRIPTION:BEGIN -->/,/<!-- SECTION:DESCRIPTION:END -->/p' "$f" | grep -m1 '^Intent:' | sed 's/^Intent:[[:space:]]*//')
    [ "${#il}" -ge "${STEM_INTENT_MIN:-10}" ] || noint+=("$(awk -F': ' '/^id:/{print $2; exit}' "$f")")
  done
fi
# TASK-444/TASK-334: for tasks set Done on or after STEM_PLAN_CHECK_SINCE (default 2026-11-30): a size-M/L task needs a 'Plan check:' line
# (adjacent states, defect class, sibling-copy search; R-LIFECYCLE plan rules) and defects=unknown in the Outcome line needs a 'Wait:' line (wait-check).
since_pc=${STEM_PLAN_CHECK_SINCE:-2026-11-30}
# TASK-481: the Done checks run in ONE python process (scripts/check-backlog-done.py; the shell loop below spawned ~15 processes per Done task and took
# minutes on a mature backlog). The shell loop stays as fallback for hosts without python3; a python failure is reported as a problem, never as ok.
done_checks_shell() {
for f in "${files[@]}"; do
  [ -f "$f" ] || continue
  [ "$(status_of "$f")" = "$ST_DONE" ] || continue
  id=$(awk -F': ' '/^id:/{print $2; exit}' "$f")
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
  if [ -n "$cutoff" ] && ! grep -q '^Outcome:' "$f"; then
    upd=$(awk -F"'" '/^updated_date:/{s=$2; sub(/T/, " ", s); print substr(s,1,16); exit}' "$f")
    if [ -n "$upd" ] && [ ! "$upd" \< "$cutoff" ]; then noout+=("$id"); fi
  fi
  upd_d=$(awk -F"'" '/^updated_date:/{print substr($2,1,10); exit}' "$f")
  if [ -n "$upd_d" ] && [ ! "$upd_d" \< "$since_pc" ]; then
    if grep -qE '^  - size-[ML]$' "$f" && ! grep -q '^Plan check:' "$f"; then echo "$id: size-M/L task Done without a 'Plan check:' line (adjacent states, defect class, search for sibling copies; R-LIFECYCLE plan rules)"; bad=1; fi
    if grep -E '^Outcome:' "$f" | grep -q 'defects=unknown' && ! grep -q '^Wait:' "$f"; then echo "$id: Done with defects=unknown in the Outcome line and no 'Wait:' line (attach a wait-check, e.g. 'Wait: retros-since <date> 1 -- check defects')"; bad=1; fi
  fi
  for dep in $(awk '/^dependencies:/{d=1; next} d&&/^  - /{print $2; next} d{exit}' "$f"); do
    pre=$(echo "${dep%-*}" | tr 'A-Z' 'a-z'); n=${dep##*-}   # honours custom task prefixes and zero-padded ids
    df=$(find backlog/tasks -maxdepth 1 -name '*.md' 2>/dev/null | grep -iE "/${pre}-0*${n} -" | head -1)
    if [ -n "$df" ] && [ "$(status_of "$df")" != "$ST_DONE" ]; then echo "$id: Done but depends on $dep which is not Done"; bad=1; fi
  done
done
}
if command -v python3 >/dev/null 2>&1 && [ -f scripts/check-backlog-done.py ]; then
  pyout=$(STEM_CHECK_CUTOFF=$cutoff STEM_PLAN_CHECK_SINCE=$since_pc python3 scripts/check-backlog-done.py "${files[@]}"); pyrc=$?
  while IFS= read -r ln; do
    case "$ln" in
      '') ;;
      '@@noout '*) noout+=("${ln#@@noout }") ;;
      *) echo "$ln" ;;
    esac
  done <<< "$pyout"
  case $pyrc in 0) ;; 1) bad=1 ;; *) echo "check-backlog: scripts/check-backlog-done.py failed (exit $pyrc)"; bad=1 ;; esac
else
  done_checks_shell
fi
if [ ${#noout[@]} -gt 0 ]; then echo "notice: ${#noout[@]} Done task(s) of the last $days days lack an Outcome line (R-LIFECYCLE 1.6; corrections=N rework=Nmin defects=N, or unknown): ${noout[*]:0:6}$([ ${#noout[@]} -gt 6 ] && echo ' ...')"; fi
if [ ${#noint[@]} -gt 0 ]; then echo "notice: ${#noint[@]} changed task(s) lack an 'Intent:' line of at least ${STEM_INTENT_MIN:-10} characters at the start of the description (R-LIFECYCLE 1.1; what the user wants to achieve and why): ${noint[*]:0:6}"; fi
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
