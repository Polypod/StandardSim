# Phase 6: the meeting engine in the app, read-out, report, UI (task plan, 2026-12-19)

Parent: `2026-12-18-meeting-simulation.md` (phase 6). Today the app (Steps 2-5) still runs the OASIS path: persona
generation, Reddit/Twitter rounds, interviews over OASIS IPC, graph memory updates from feed actions. The meeting engine
(`backend/app/meeting/`) runs only as a CLI on backtest cases. Phase 6 puts the engine behind the app and removes OASIS.

**What the backtest says the read-out may claim** (parent plan, 2026-12-19): no method gives a calibrated probability
of a decision; weighted Tdoc support + issue stake ranks options best (AUC 0.64-0.73); the engine adds no predictive
information over it but is the only source of an argument trail. So per proposal the read-out shows a **likelihood
rank** (support + stake model), the **simulated outcome** (engine, share of 5 runs) and **why** (acts, who moved whom),
each labelled for what it is; the backtest numbers are shown with it.

## Input

A project's uploaded files are ingest Markdown with front matter (`meeting`, `agenda_item`, `source`, `type`), e.g.
`proj_7608d1aebe58`: 84 Tdocs of RAN2#136, items 9.3.1.1 (44) and 9.3.1.3.2 (40). A simulation = project + chosen
agenda items (default: all items with >= 5 Tdocs). Files without front matter are refused at Step 2 with the reason.

## Tasks

1. **Prepare (Step 2) = issue map + actors + merit per agenda item.** `backend/app/meeting/app_run.py`: from the
   project's files, per item `issue_map.build` (files filtered by front matter), `actors`, `merit.baseline_c`, the
   support + stake features; output `uploads/simulations/<sim>/meeting/<ai>/`. Progress per step through the existing
   prepare task (stage, %, message). Replaces persona/config generation for new simulations.
2. **Run (Step 3) in its own scope.** The engine (5 runs per item, gate defaults, concurrency 8) as a
   `standardsim-sim-<id>` scope with the backend wanted, like today's runner; state on disk per turn (the engine already
   records acts per run); reattach after a backend restart; stop = stop the scope. Closes phase 4's open item.
3. **Likelihood model.** `decision fit` writes `backtest/decision_model.json` (support + stake coefficients and
   standardisation, fitted on all backtest cases, decision labels, with its LOMO AUC/Brier and case list); the app
   applies it per option. Refit = rerun `decision fit` and commit the file.
4. **Read-out per proposal.** `meeting/readout.py`: per item and issue, each option with likelihood rank, simulated
   outcome distribution (agreed / WA / FFS / not pursued / compromise over runs), main pros/cons from the ledger,
   argument trail (acts that moved a stance, by whom, with which argument), the chair's way forward text. JSON for the
   UI and the report; one test on a recorded run.
5. **Report (Step 4).** `report_prompts.py` rewritten: sections per agenda item and issue, grounded in the read-out and
   the run record; no "crowd behaviour", "future rehearsal", feed metrics; background knowledge only when labelled.
   Report tools: read-out, thread record, Tdoc text search (project files); graph search stays as a labelled
   background tool. The backtest table and the method's limits are a fixed section.
6. **UI.** Step 2: agenda items to pick, issue map (issues, options, backers) and actors per item. Step 3: meetings ->
   issue threads with acts and live tallies, instead of the feed. Step 4: per-proposal table first, report below.
   Step 5: a delegate answers from its persona, its company's Tdoc positions and its acts in the run (one model call
   per message, no live environment).
7. **OASIS removed (D5).** Runner scripts, OASIS IPC, persona/config generators for the feed, feed endpoints
   (posts/comments/actions/timeline/agent-stats, env-status/close-env, interview over IPC), graph memory updates from
   feed actions, `camel-oasis`/torch/twhin-bert dependencies; frontend feed components. Old simulations: their reports
   stay readable (standalone files); running or interviewing them is gone.
8. **Docs.** README (how a simulation runs now), spark-stack CLAUDE.md StandardSim row (no OASIS, lighter memory).

Order: 1-4 (backend, tests), then 5, 6, 7, 8. Each task its own commit; full suite green after each.

**Gate:** Henrik reviews one full report for a backtest case (RAN2#136 9.3.1.1, project `proj_7608d1aebe58`) against
its real chair notes. Also measured: prepare + run time for that case, process memory, the frontend builds, no OASIS
import left (`grep -r oasis backend/app`).

## Not in phase 6

Later meetings (the project's question asks for 3-4 meetings): the backtest covers only the meeting the Tdocs were
written for. Until a later-meeting backtest exists, the read-out lists what stays open (issues without a decision, FFS,
deferred) as the agenda for the next meeting, without probabilities.

## Status (2026-12-19)

Decisions (Henrik): later meetings = open agenda only; interviews rebuilt; old feed reports stay readable.
Tasks 1-8 built: `meeting/app_run.py` (prepare/run/report), `services/meeting_runner.py` (subprocesses in scopes,
status from process + files), `backtest/decision_model.json` (`decision export`), `meeting/readout.py`,
`meeting/report.py`, `meeting/interview.py`, `/api/meeting/*`, frontend Meeting Setup + `/meeting/<id>` (Setup,
Discussion, Result, Delegates), OASIS removed (services, scripts, simulation API, feed UI, camel-oasis/camel-ai: lock
103 packages, no torch), README and spark-stack unit/CLAUDE.md.

Gate case `sim_5785f56a8d94` (RAN2#136 9.3.1.1, 44 Tdocs): prepare ~8 min (20 issues, 43 options, 41 delegates), run
5 x 20 threads 31 min incl. report, run process ~130 MB. Found on it: the delegate style prompt (phase 3) made the
model describe evidence the Tdocs never report ("field-trial data", "prototypes", "deployment experience"); delegates
repeated it as evidence in threads (66 thread files) and in interviews. Fixed: the prompt names only evidence kinds the
contributions use; code asks once more when a style text claims trials/prototypes/deployments/measurements/customer
data the company's Tdocs never mention, and drops the style text if it still does; the actor audit flags it. All 22
actor files built before had it. Gate case rerun with fixed styles (old runs kept as `runs.persona-v1`); the 11 engine
backtest cases rerun under label `persona2` (`backtest/rerun_personas.sh`).

Gate rerun with fixed styles (18:26-18:56, 30 min): audit clean; 8 of 41 delegates kept claiming unreported
evidence after the second ask and argue without a style text. Mentions of field trials / prototypes / deployment
experience in the threads: 284 -> 46, of which 35 by companies whose own Tdocs mention such evidence; 11 unbacked across
9 companies (several thousand acts), against the act prompt's "never invent" rule: left as model noise. The likelihood
ranking is unchanged (it uses no persona); simulated outcomes moved on few issues, e.g. I4 split bearer 5/5 agreed ->
1/5 agreed + 2/5 FFS (the invented evidence had pushed consensus), I8 per-bearer reliability 2/5 -> 3/5 agreed. Old
runs and report kept beside the new ones (`runs.persona-v1`, `report.md.persona-v1`). The leftover check matches
keywords only; it does not verify that a backed claim states what the Tdoc says.

Backtest rerun with fixed styles (label `persona2`, 11 engine cases, 2026-12-19 18:57 - 00:10; comparison
`backtest/persona2-comparison.md` by `backtest/compare_personas.py`): invented-evidence mentions 398 -> 64 per 8434
acts; truth-level F1 0.29 -> 0.31 (decision kinds 0.20 -> 0.21), Brier 0.241 both; option level (526 options, 47
agreed) engine AUC 0.61 -> 0.60, support+stake 0.67 alone and 0.60 / 0.61 with the old / new engine added (LOMO).
Only RAN2#136 9.3.1.3.2 moved (F1 0.13 -> 0.25), within 5-run noise. The phase 5 conclusion stands: the discussion
explains, it adds no prediction; the read-out's wording needs no change.

Open: Henrik's review of the gate report against the RAN2#136 chair notes.
