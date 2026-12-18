#!/usr/bin/env bash
# Held-out test (plan phase 4): RAN2#135bis 9.3.1.x with the committed engine defaults, no rule changes.
# Per agenda item: issue map -> actors -> baseline (c) -> 5 engine runs -> scores. Log per step in backend/logs/.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=backend/.venv/bin/python
MD=~/data/3gpp/md_files/TSGR2_135bis
for ai in "${@:-9.3.1.1 9.3.1.3.1 9.3.1.3.2 9.3.1.3.3}"; do
  for a in $ai; do
    log=backend/logs/heldout-RAN2_135bis-$a.log
    $PY -m backend.app.meeting.issue_map "$MD" --ai "$a" --meeting 'RAN2#135bis' >> "$log" 2>&1
    $PY -m backend.app.meeting.actors backtest/issue_map/RAN2_135bis/$a.json >> "$log" 2>&1
    $PY -m backend.app.meeting.merit backtest/issue_map/RAN2_135bis/$a.json >> "$log" 2>&1
    $PY -m backend.app.meeting.engine backtest/issue_map/RAN2_135bis/$a.json backtest/actors/RAN2_135bis/$a.json \
        --runs 5 --label engine2 >> "$log" 2>&1
    for f in backtest/predictions/RAN2_135bis/$a.{merit-rule,engine2}*.json; do
      printf '%s %s ' "$a" "$(basename "$f" .json)"; $PY -m backend.app.backtest.score "$f" 2>&1 | grep -E '^\| [0-9-]' | tail -1
    done
  done
done
