# Backtest

> **The data folders are not in this repository.** `truth/`, `issue_map/`, `actors/`, `runs/`, `predictions/` and
> `judge_cache.json` are built from 3GPP chair notes and Tdocs, whose text may not be redistributed (3GPP terms of
> use), so they are git-ignored and kept locally. Rebuild them from the 3GPP documents with the steps below. What is
> published: the code, `decision_model.json` (the app's likelihood model, numbers only) and the results
> (`persona2-comparison.md`, README). Simulated output is model-generated, not the companies' statements: see
> [DISCLAIMER.md](../DISCLAIMER.md).

Does a method predict what a 3GPP meeting really decided? Plan: `docs/superpowers/plans/2026-12-18-meeting-simulation.md`
(phase 1). Code: `backend/app/backtest/`. Run everything from the repo root with `backend/.venv/bin/python -m ...`.

| Folder | What |
|---|---|
| `truth/<meeting>/<ai>.json` | What the meeting decided on one agenda item, parsed from the final chair notes (or the approved report). `.md` = review sheet. |
| `predictions/<meeting>/<ai>.<method>.json` | One method's predictions; `.score.md` = its score and the judge's verdicts. |
| `judge_cache.json` | Judge verdicts keyed by (truth text, prediction set): reruns are offline and identical. |

## 1. Ground truth (once per meeting and agenda item)

Chair notes come from spark-stack (`rlm/ingest/3gpp notes RAN2#136 --yes`, then `rlm/ingest/3gpp md RAN2#136`), into
`~/data/3gpp/md_files/TSGR2_136/outcome/`. Then:

    backend/.venv/bin/python -m backend.app.backtest.ground_truth \
      "$HOME/data/3gpp/md_files/TSGR2_136/outcome/chair_notes - RAN2_ChairNotes_11_20_26-final_clean.md" 9.3.1.1 --meeting RAN2#136

**Review (D6):** read `truth/<meeting>/<ai>.md` beside the chair notes. In the `.json`, per statement set
`"confirmed": true`, or `false` plus a `note` (wrongly split, not a decision, ...). Missing decisions: add a note to
the file's first statement and fix the parser. Rerunning the parser keeps confirmations for unchanged statements.
Statements set to `false` are left out of scoring; `null` (unreviewed) still count, and every score shows how many.

## 2. Predictions

- (a) tally rule: `python -m backend.app.backtest.baselines tally <research answer.md> --meeting RAN2#136 --ai 9.3.1.1`
  (tally table from spark-stack's research harness, delegate review).
- (b) today's StandardSim report: `python -m backend.app.backtest.report_baseline report <simulation_id> --meeting ... --ai ... --topic ...`
  (runs the report agent with a requirement about this meeting's decisions; the report shows in the UI as `backtest_*`).
  `... extract <file.md>` turns any free-text forecast into predictions.
- (c) merit rule and the simulation: phases 2-4.

Predictions never see the meeting's own chair notes or report: inputs are its Tdocs (and the decisions of the meeting before).

## 3. Score

    backend/.venv/bin/python -m backend.app.backtest.score backtest/predictions/RAN2_136/9.3.1.1.tally-rule.json

Recall, precision, F1 (p >= 0.5), status accuracy, Brier. Agreements are reworded proposals, so an LLM judge decides
which predictions state the same decision as a truth statement. The plan requires the judge to agree with a human on
>= 90 % of verdicts: the `.score.md` lists every verdict with its reason for that check.
