#!/usr/bin/env bash
# Rerun the engine backtest cases with the fixed delegate styles (2026-12-19: style texts claimed field trials,
# prototypes and deployments the Tdocs never report; delegates repeated them as evidence). Per case: actors rebuilt,
# 5 engine runs (gate defaults) under label persona2, scores. The old runs stay (labels gate / engine2).
#   backtest/rerun_personas.sh            (all 11 cases, one after the other; log backend/logs/persona2-*.log)
set -euo pipefail
cd "$(dirname "$0")/.."
PY=backend/.venv/bin/python
for c in RAN2_135:9.3.1.1 RAN2_135:9.3.1.2 RAN2_135:9.3.1.3.1 RAN2_135:9.3.1.3.2 RAN2_135:9.3.1.4 \
         RAN2_135bis:9.3.1.1 RAN2_135bis:9.3.1.3.1 RAN2_135bis:9.3.1.3.2 RAN2_135bis:9.3.1.3.3 \
         RAN2_136:9.3.1.1 RAN2_136:9.3.1.3.2; do
  slug=${c%%:*} a=${c#*:} log=backend/logs/persona2-$slug-$a.log
  [ -f backtest/predictions/$slug/$a.persona2.json ] && { echo "$slug $a: done before"; continue; }
  $PY -m backend.app.meeting.actors backtest/issue_map/$slug/$a.json >> "$log" 2>&1
  $PY -m backend.app.meeting.engine backtest/issue_map/$slug/$a.json backtest/actors/$slug/$a.json \
      --runs 5 --label persona2 >> "$log" 2>&1
  printf '%s %s ' "$slug" "$a"; $PY -m backend.app.backtest.score backtest/predictions/$slug/$a.persona2.json 2>&1 | grep -E '^\| [0-9-]' | tail -1
done
