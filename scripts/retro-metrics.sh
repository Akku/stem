#!/usr/bin/env bash
# Measured evidence for a retro (R-RETRO): cheap, repeatable numbers. Usage: scripts/retro-metrics.sh [since]  (YYYY-MM-DD or 'YYYY-MM-DD HH:MM' for a second retro on the same day; default: 14 days)
# shellcheck disable=SC2154  # m_* variables are created dynamically by printf -v (TASK-481)
set -u
cd "$(dirname "$0")/.." || exit 1
. scripts/lib/status.sh   # TASK-484: status names from backlog/config.yml or scripts/local/status.conf
# --snapshot: also store the output as a dated baseline (docs/agent/baselines/) before changing a cost-carrying rule.
if [ "${1:-}" = "--snapshot" ]; then
  shift; mkdir -p docs/agent/baselines; out="docs/agent/baselines/$(date +%F).txt"
  n=2; while [ -e "$out" ]; do out="docs/agent/baselines/$(date +%F)-$n.txt"; n=$((n+1)); done  # never overwrite an earlier baseline
  "$0" "$@" | tee "$out"; echo "baseline saved: $out"; exit 0
fi
# --repo PATH (repeatable): also count commits of another repository (e.g. the product repo of a STEM project).
repos=()
while [ "${1:-}" = "--repo" ]; do repos+=("$2"); shift 2; done
since=${1:-$(date -v-14d +%Y-%m-%d 2>/dev/null || date -d '14 days ago' +%Y-%m-%d)}
case "$since" in *\ *) sincefull=$since ;; *) sincefull="$since 00:00" ;; esac   # all windows below use the same start time
# Backlog dates are UTC, the since-time and git --since are local: convert once for task-date comparisons.
epoch=$(date -j -f "%Y-%m-%d %H:%M" "$sincefull" +%s 2>/dev/null || date -d "$sincefull" +%s)
sinceutc=$(date -u -r "$epoch" "+%Y-%m-%d %H:%M" 2>/dev/null || date -u -d "@$epoch" "+%Y-%m-%d %H:%M")
echo "== retro metrics since $since (local; $sinceutc UTC for task dates) =="
files=(backlog/tasks/*.md)
# TASK-481: every per-task number comes from ONE python process (the old shell loops spawned several processes per task); python3 missing: old loops (_metrics_shell below)
py=""; for c in python3 python "py -3"; do $c -c "import sys; sys.exit(sys.version_info[0] < 3)" 2>/dev/null && { py=$c; break; }; done   # Windows: python3 is often a Store stub
m_retro=""; m_ok=0
if [ -n "$py" ] && [ -f scripts/retro-task-metrics.py ] && mt=$($py scripts/retro-task-metrics.py "$sinceutc" 2>/dev/null); then
  m_ok=1
  while IFS=$'\t' read -r k v1 v2 v3 v4; do
    case "$k" in retro_created) m_retro="$m_retro  $v1"$'\n' ;; *) printf -v "m_$k" '%s' "$v1"; printf -v "m_${k}_2" '%s' "$v2"; printf -v "m_${k}_3" '%s' "$v3"; printf -v "m_${k}_4" '%s' "$v4" ;; esac
  done <<< "$mt"
fi
if [ "$m_ok" = 1 ]; then done_n=$m_done_n; open_n=$m_open_n; else
done_n=$(grep -lE "$ST_DONE_RE" "${files[@]}" | wc -l | tr -d ' ')
open_n=$(grep -LE "$ST_DONE_RE" "${files[@]}" | wc -l | tr -d ' ')
fi
echo "tasks: $done_n done, $open_n open"
echo "backlog check (Done with unchecked boxes or open dependencies):"; scripts/check-backlog.sh | sed 's/^/  /'; [ "${PIPESTATUS[0]}" -eq 0 ] && echo "  none"
if [ "$m_ok" = 1 ]; then learn=$m_learn; else learn=$(grep -l 'Learning' "${files[@]}" | wc -l | tr -d ' '); fi
echo "tasks with a Learning note: $learn"
echo "retro-created tasks still open:"
if [ "$m_ok" = 1 ]; then printf '%s' "$m_retro"; else
for f in "${files[@]}"; do
  grep -qE "$ST_DONE_RE" "$f" && continue
  grep -qi 'retro' "$f" && echo "  $(awk -F': ' '/^id:/{print $2; exit}' "$f") $(awk '/^title:/{ if ($0 ~ />-$/) {getline; sub(/^ +/, ""); print; exit} sub(/^title: /, ""); print; exit}' "$f")"
done
fi
commits=$(git log --since="$sincefull" --oneline | wc -l | tr -d ' ')
echo "commits: $commits"
read -r add del < <(git log --since="$sincefull" --numstat --format= | awk '{a+=$1; d+=$2} END{print a+0, d+0}')
share=0; [ "${add:-0}" -gt 0 ] && share=$(( 100*del/add ))
echo "lines added/deleted: ${add:-0} / ${del:-0} (deleted share $share %; high values right after features point to rework)"
echo "review/fix commits (message contains fix or review): $(git log --since="$sincefull" --oneline | grep -ciE 'fix|review')"
# Handoff overhead and untracked work: handoff commits and commits without a task ID (TASK-n / task n), per repository.
commit_stats() {  # $1 = repo path, $2 = label
  local all hand notask xs
  all=$(git -C "$1" log --since="$sincefull" --format=%s | wc -l | tr -d ' ')
  hand=$(git -C "$1" log --since="$sincefull" --format=%s | grep -ciE '^handoff|handoff update|; handoff' || true)
  notask=$(git -C "$1" log --since="$sincefull" --format=%s | grep -v '^XS: ' | grep -vciE 'task[- ]?[0-9]' || true)
  xs=$(git -C "$1" log --since="$sincefull" --format=%s | grep -c '^XS: ' || true)
  releases=$(git -C "$1" for-each-ref refs/tags --format='%(creatordate:format:%Y-%m-%d %H:%M)' | awk -v s="$sincefull" '$0 >= s' | wc -l | tr -d ' ')
  multi=0
  if [ -n "$py" ] && [ -f scripts/retro-multi-ids.py ]; then multi=$($py scripts/retro-multi-ids.py "$1" "$sincefull")   # TASK-481: one process instead of ~9 per commit subject
  else
  while IFS= read -r subj; do
    n=$(echo "$subj" | grep -oiE 'task[- ]?[0-9]+' | tr 'A-Z ' 'a-z-' | sort -u | wc -l)
    if [ "$n" -gt 1 ] || echo "$subj" | grep -qiE 'task[- ]?[0-9]+[/,+&][0-9]+'; then multi=$((multi+1)); fi
  done < <(git -C "$1" log --since="$sincefull" --format=%s)
  fi
  echo "$2: releases (tags) $releases, commits with several task IDs $multi"
  sync=$(git -C "$1" log --since="$sincefull" --format=%s | grep -ciE 'sync|update harness' || true)
  echo "$2: harness-product sync commits $sync ($([ "$all" -gt 0 ] && echo $((100*sync/all)) || echo 0) % of commits; high values mean changes exist twice)"
  echo "$2: $all commits, $hand handoff, $notask without task ID ($([ "$all" -gt 0 ] && echo $((100*notask/all)) || echo 0) %), fix/review $(git -C "$1" log --since="$sincefull" --format=%s | grep -ciE 'fix|review' || true), $xs XS"
  up=$(git -C "$1" rev-list --count '@{u}..HEAD' 2>/dev/null || echo 0)
  if [ "${up:-0}" -gt 0 ]; then oldest=$(git -C "$1" log '@{u}..HEAD' --format=%ct | tail -1); age=$(( ( $(date +%s) - oldest ) / 86400 )); echo "$2: waiting on user: $up commit(s) not pushed, oldest $age day(s)"; else echo "$2: waiting on user: no unpushed commits"; fi
}
commit_stats . "this repo"
if [ -n "$py" ] && [ -f scripts/user-waits.py ]; then $py scripts/user-waits.py 2>/dev/null; fi   # TASK-594: ACs marked [user] (R-LIFECYCLE 1.5)
meta=$(git log --since="$sincefull" --format=%s | grep -ciE '^handoff|handoff|sync|retro|release|stem-update|process' || true)
echo "meta share of commits: $meta of $commits ($([ "$commits" -gt 0 ] && echo $((100*meta/commits)) || echo 0) %; method: subject mentions handoff, sync, retro, release, stem-update or process; the rest counts as product value; keyword-based, an indication)"
if [ -n "$py" ] && [ -f scripts/retro-meta-split.py ]; then   # TASK-571: split by repository (harness/product), release and task size; baseline before the TASK-505 cuts: 39 % meta, 50 turns/task
  $py scripts/retro-meta-split.py . "this repo" "$sincefull"
  for r in ${repos[@]+"${repos[@]}"}; do $py scripts/retro-meta-split.py "$r" "$(basename "$r")" "$sincefull"; done
fi
# Retro skill size (loaded when a retro runs) and growth since the start date.
rs=.claude/skills/retro/SKILL.md
if [ -f "$rs" ]; then
  now=$(wc -c < "$rs" | tr -d ' ')
  rev=$(git log --before="$sincefull" -1 --format=%H -- "$rs")
  if [ -n "$rev" ]; then old=$(git show "$rev:$rs" | wc -c | tr -d ' '); echo "retro skill size: $now bytes (growth since $since: $((now-old)) bytes)"
  else echo "retro skill size: $now bytes (no earlier version before $since)"; fi
fi
for r in "${repos[@]+"${repos[@]}"}"; do commit_stats "$r" "repo $r"; done
if command -v gh >/dev/null 2>&1; then
  echo "CI runs since $since (conclusions):"; gh run list --limit 100 --json conclusion,createdAt --jq "[.[]|select(.createdAt>=\"$since\")]|group_by(.conclusion)|map({(.[0].conclusion):length})|add" 2>/dev/null | sed 's/^/  /'
fi
# Normalise by accepted work (Done tasks updated since the start date); absolute sums mislead when the amount of work differs.
. "$(dirname "$0")/done-since.sh"
if [ "$m_ok" = 1 ]; then done_p=$m_done_p; else
done_p=0
for f in "${files[@]}"; do
  [ -f "$f" ] || continue
  done_since "$f" "$sinceutc" && done_p=$((done_p+1))
done
fi
echo "accepted tasks in period (Done, updated since $since local = $sinceutc UTC): $done_p"
if [ "$m_ok" = 1 ]; then created_p=$m_created_p; else
created_p=0
for f in "${files[@]}"; do
  c=$(awk -F"'" '/^created_date:/{s=$2; sub(/T/, " ", s); print substr(s,1,16); exit}' "$f")
  [ -n "$c" ] && { [ "$c" \> "$sinceutc" ] || [ "$c" = "$sinceutc" ]; } && created_p=$((created_p+1))
done
fi
echo "task intake in period: $created_p created, $done_p done"
# Post-acceptance record (R-LIFECYCLE 1.6, TASK-514): derived from git, nothing is typed. rework = commits after the Done commit that start with the task ID (and minutes until the last one); defects = later fix commits of other tasks that name the task ID. Legacy "Outcome:" note lines are still read and reported separately.
if [ "$m_ok" = 1 ]; then oc_rec=$m_outcome; oc_unk=$m_outcome_2; oc_corr=$m_outcome_3; oc_def=$m_outcome_4; dv_t=$m_derived; dv_rw=$m_derived_2; dv_min=$m_derived_3; dv_def=$m_derived_4; cr_t=$m_corrections; cr_n=$m_corrections_2; else
dv_t=0; dv_rw=0; dv_min=0; dv_def=0; cr_t=0; cr_n=0
oc_rec=0; oc_unk=0; oc_corr=0; oc_def=0
for f in "${files[@]}"; do
  [ -f "$f" ] || continue
  done_since "$f" "$sinceutc" || continue
  line=$(grep -m1 '^Outcome:' "$f" || true)
  if [ -z "$line" ]; then continue; fi
  oc_rec=$((oc_rec+1))
  c=$(echo "$line" | sed -n 's/.*corrections=\([0-9]*\).*/\1/p'); d=$(echo "$line" | sed -n 's/.*defects=\([0-9]*\).*/\1/p')
  if [ -z "$c" ] || [ -z "$d" ]; then oc_unk=$((oc_unk+1)); fi
  oc_corr=$((oc_corr+${c:-0})); oc_def=$((oc_def+${d:-0}))
done
fi
if [ "$m_ok" = 1 ]; then
echo "post-acceptance record (derived from git): $dv_rw rework commit(s), $dv_min min after Done, in $dv_t of $done_p accepted tasks; later defects $dv_def (fix commits of other tasks naming a Done task)"
echo "user corrections after Done (derived from transcripts): $cr_n in $cr_t accepted tasks with a linked session (tasks without one are unknown, not 0)"
else
echo "post-acceptance record (derived from git): not available without python3"
fi
[ "$oc_rec" -gt 0 ] && echo "legacy Outcome lines: $oc_rec of $done_p accepted tasks ($oc_unk with unknown values); corrections $oc_corr, defects $oc_def (known values only)"
# TASK-312: accepted tasks in the period without verify evidence (no PASS line, no 'user-accepted:' line); target 0
if [ "$m_ok" = 1 ]; then noev=$m_noev; noev_ids=$m_noev_2; else
noev=0; noev_ids=""
for f in "${files[@]}"; do
  [ -f "$f" ] || continue
  done_since "$f" "$sinceutc" || continue
  grep -q -E 'PASS|^[[:space:]]*user-accepted:' "$f" || { noev=$((noev+1)); noev_ids="$noev_ids $(awk -F': ' '/^id:/{print $2; exit}' "$f")"; }
done
fi
echo "accepted tasks without verify evidence (no PASS / user-accepted line): $noev${noev_ids:+ ($noev_ids )}"
if [ "$m_ok" = 1 ]; then waiting=$m_waiting; else
waiting=""
for f in "${files[@]}"; do
  grep -qE "$ST_ACTIVE_RE" "$f" && grep -q '^- \[ \] #' "$f" && waiting="$waiting $(awk -F': ' '/^id:/{print $2; exit}' "$f")"
done
fi
echo "$ST_ACTIVE with unchecked criteria (possibly waiting on an outside event):${waiting:- none}"
if [ "$m_ok" = 1 ]; then
  [ -n "${m_oldest:-}" ] && echo "oldest open task: ${m_oldest}, created ${m_oldest_2}${m_oldest_3:+ ($m_oldest_3 days)}"
else
q="'"   # bash 3.2 (macOS) mis-parses nested quotes inside $( ) loops
oldest=$(for f in "${files[@]}"; do
  grep -qE "$ST_DONE_RE" "$f" && continue
  d=$(awk -F"$q" '/^created_date:/{print substr($2,1,10); exit}' "$f"); i=$(awk -F': ' '/^id:/{print $2; exit}' "$f")
  echo "$d $i"
done | sort | head -1)
if [ -n "$oldest" ] && [ -n "$py" ]; then
  age=$($py -c "import datetime,sys; print((datetime.date.today()-datetime.date.fromisoformat(sys.argv[1])).days)" "${oldest%% *}" 2>/dev/null)
  echo "oldest open task: ${oldest#* }, created ${oldest%% *}${age:+ ($age days)}"
fi
fi
# TASK-387: escaped defects = Done tasks whose changed files are touched again within 7 days by a fix commit (subject has "fix") of ANOTHER task; the reported defects= value above misses these.
if [ -n "$py" ]; then
$py - "$sincefull" "$ST_DONE" <<'PY'
import re, subprocess, sys, pathlib, datetime
ST_DONE = sys.argv[2]
since = sys.argv[1]
out = subprocess.run(["git", "log", "--since=" + since, "--reverse", "--name-only", "--format=@@%ct|%s"], capture_output=True, text=True).stdout
commits = []
for blk in out.split("@@")[1:]:
    head, *files = blk.strip("\n").split("\n")
    ts, subj = head.split("|", 1)
    ids = {m.upper() for m in re.findall(r"(?i)\btask-(\d+(?:\.\d+)?)", subj)}
    files = [f for f in files if f and not f.startswith(("backlog/", "docs/agent/retros/", "docs/agent/baselines/", "docs/agent/HANDOFF.md"))]
    commits.append((int(ts), subj, {"TASK-" + i for i in ids}, set(files)))
done = {m.group(1) for f in pathlib.Path("backlog/tasks").glob("*.md") for t in [f.read_text(errors="replace")]
        if re.search(r"^status: [\"']?" + re.escape(ST_DONE) + r"[\"']?[ \t]*$", t, re.M) for m in [re.search(r"^id: (TASK-[\d.]+)", t, re.M)] if m}
pairs = {}; fixes = set()
for i, (t1, s1, ids1, f1) in enumerate(commits):
    if re.search(r"(?i)fix", s1) or not f1: continue
    for t2, s2, ids2, f2 in commits[i + 1:]:
        if t2 - t1 > 7 * 86400: break
        if not re.search(r"(?i)fix", s2) or not ids2 or (ids2 & ids1) or not (f1 & f2): continue
        for a in ids1 & done:
            pairs.setdefault(a, set()).update(ids2); fixes.add((t2, s2))
detail = ", ".join(f"{a} <- {'/'.join(sorted(b))}" for a, b in sorted(pairs.items()))
print(f"escaped defects (fix commits within 7 days touching files of Done tasks of another task; one per fix commit): {len(fixes)}" + (f" ({len(pairs)} tasks affected: {detail})" if pairs else ""))
PY
fi
if [ -f scripts/context-report.py ] && [ -n "$py" ]; then
  b=$($py scripts/context-report.py --since "$since" --brief 2>/dev/null | head -1)
  case "$b" in sessions=*)
    echo "usage: $b"
    t=$(echo "$b" | sed -n 's/.* turns=\([0-9]*\).*/\1/p'); c=$(echo "$b" | sed -n 's/.*cache_read=\([0-9]*\).*/\1/p')
    if [ "$done_p" -gt 0 ]; then echo "per accepted task: turns $((t/done_p)), cache_read $((c/done_p/1000))k tokens (small numbers of tasks: an indication, not proof)"; fi
    $py scripts/context-report.py --since "$since" --by-model --tasks "$done_p" 2>/dev/null
    nn=$(echo "$b" | sed -n 's/.* notices=\([0-9]*\).*/\1/p'); nf=$(echo "$b" | sed -n 's/.* notices_followed=\([0-9]*\).*/\1/p')
    md=$(echo "$b" | sed -n 's/.* cache_read_median_session=\([0-9]*\).*/\1/p'); ts=$(echo "$b" | sed -n 's/.* top_session_share=\([0-9]*\).*/\1/p')
    if [ -n "$nn" ]; then echo "session length (R-BATCHING): $nn context notices, $nf followed$( [ "$nn" -gt 0 ] && echo " ($((100*nf/nn)) %)") by a session switch at the next task boundary; cache_read median per session $((md/1000))k, largest session $ts % of all (main transcripts)"; fi
    um=$(echo "$b" | sed -n 's/.* user_msgs=\([0-9]*\).*/\1/p')
    if [ -n "$um" ] && [ "$done_p" -gt 0 ]; then echo "human effort proxy: $um typed user messages, $((um/done_p)) per accepted task (method: transcript user records with text, tool results and subagents excluded; sessions spanning several tasks and several projects blur it)"; fi ;;
  *) echo "usage: not evaluable" ;;
  esac
fi
if [ -n "$py" ] && [ -f scripts/run_stats.py ]; then $py scripts/run_stats.py report "${AGENT_LOG_DIR:-.agent-logs}/runs.tsv" "$epoch" 2>/dev/null; fi   # TASK-645: cost per run.sh label
if [ -n "$py" ] && [ -f scripts/reject-stats.py ]; then $py scripts/reject-stats.py "$sincefull" --tasks "$done_p" 2>/dev/null; fi   # TASK-646: work turned back by commit hooks and backlog CLI
if [ -n "$py" ] && [ -f scripts/review-lite.py ]; then $py scripts/review-lite.py report "$sinceutc" 2>/dev/null; fi   # small-model review: hit rate, failed runs, cost
# TASK-484 extension point: project-owned scripts/local/retro-metrics-extra.sh appends its own numbers (args: the since value); never edit this file for that
if [ -f scripts/local/retro-metrics-extra.sh ]; then echo; bash scripts/local/retro-metrics-extra.sh "$since" 2>/dev/null || true; fi
exit 0  # TASK-513: a missing or failing extension must not make retro-run.py mark the metrics step blocked
