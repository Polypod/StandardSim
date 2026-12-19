#!/usr/bin/env bash
# Held-out test (plan phase 4) with the committed engine defaults, no rule changes.
#   backtest/run_heldout.sh <meeting folder> <label> <agenda item>...
#   e.g. backtest/run_heldout.sh TSGR2_135 gate 9.3.1.1 9.3.1.2     (RAN2#135bis was: TSGR2_135bis engine2 ...)
#   label "candidates": no engine runs, only the candidate list (scored: judge verdicts for the decision baselines)
# Per agenda item: issue map -> actors -> baseline (c) -> 5 engine runs -> scores. Log per step in backend/logs/.
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -ge 3 ] || { sed -n 3,4p "$0"; exit 2; }
folder=$1 label=$2; shift 2
meeting="RAN2#${folder#TSGR2_}" slug="RAN2_${folder#TSGR2_}"
PY=backend/.venv/bin/python
MD=~/data/3gpp/md_files/$folder
for a in "$@"; do
  log=backend/logs/heldout-$slug-$a.log
  $PY -m backend.app.meeting.issue_map "$MD" --ai "$a" --meeting "$meeting" >> "$log" 2>&1
  $PY -m backend.app.meeting.actors backtest/issue_map/$slug/$a.json >> "$log" 2>&1
  $PY -m backend.app.meeting.merit backtest/issue_map/$slug/$a.json >> "$log" 2>&1
  if [ "$label" = candidates ]; then
    $PY -m backend.app.backtest.decision candidates backtest/issue_map/$slug/$a.json >> "$log" 2>&1
  else
    $PY -m backend.app.meeting.engine backtest/issue_map/$slug/$a.json backtest/actors/$slug/$a.json \
        --runs 5 --label "$label" >> "$log" 2>&1
  fi
  for f in backtest/predictions/$slug/$a.{merit-rule,$label}*.json; do
    printf '%s %s ' "$a" "$(basename "$f" .json)"; $PY -m backend.app.backtest.score "$f" 2>&1 | grep -E '^\| [0-9-]' | tail -1
  done
done
