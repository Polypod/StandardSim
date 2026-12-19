# Meeting simulation: personas that argue grounded positions, read out as agreements (plan, 2026-12-18)

**Why:** `docs/review-2026-12-18.md`. The persona debate stays (character and expertise shape how delegates drive and
argue); what changes is what they argue about (proposals per agenda item), what they know (their own company's Tdoc
positions), where they argue (threads per issue, not a public feed), and how the debate becomes a result (feature lead
and chair steps, agreements per proposal across meetings). Public trends from large companies and operators become a
separate, switchable influence. A light, explicit layer of social dynamics (information spread, persuasion through
technical discussion, coalition forming / polarization, bandwagon) moves positions between turns; it is the mechanism
by which delegates convince each other towards consensus, and the backtest measures whether it helps.

**Goal:** for a set of RAN2 agenda items, predict per proposal its status after each of the next meetings (agreed,
working assumption, FFS, not pursued, compromise variant) with a probability and the arguments that moved it; measured
against real chair notes before it is trusted.

**Kept:** Tdoc ingestion with metadata, the technical extraction prompt and the Graphiti graph, run supervision
(systemd scopes, reattach, on-demand units), report and interview tooling (re-prompted), the frontend shell.
**Replaced:** the OASIS Twitter/Reddit feed as the debate medium, the stance-less persona generation, the
"future rehearsal / crowd behavior" report prompts. **Removed at the end:** OASIS, torch and twhin-bert from the
simulation path (after phase 4 passes its gate).

Each phase ends with a gate (numbers, measured) and is its own detailed task plan in this folder when it starts.

---

## Open decisions (Henrik)

| # | Decision | Recommendation |
|---|---|---|
| D1 | Debate engine: own small engine with structured meeting acts, or OASIS Reddit with a custom agenda feed | **Own engine.** OASIS actions are social (like, repost) and do not map to support/object/conditional; its event loop and recommenders caused the runtime problems; a structured act is needed for the read-out. Personas and threads stay. |
| D2 | Backtest meetings and agenda items | RAN2#135bis and #136, AI 9.3.1.x (6G L2): Tdocs already ingested for #136, references exist for 9.3.1.1 |
| D3 | Actors: one agent per company, or several delegates for large companies | Delegates per company in proportion to its Tdoc count in the item (cap 3); one speaks per turn |
| D4 | Company weight table (vendor/operator class, defaults) | Defaults from contribution volume and class, editable JSON, shown in the report |
| D5 | Keep the MiroFish social path | Behind a flag until the phase 4 gate, then removed |
| D7 | Social dynamics: explicit state (position + conviction per delegate and issue, updated by rules) or left to the LLM's free text | **Explicit, light state.** The LLM writes the arguments and judges them; the update rules are small, parameterised and switchable, so each effect can be ablated in the backtest instead of hoped for. See "Social dynamics" below. |
| D6 | Human labels for the ground truth | ~1–2 h per agenda item of Henrik's time to confirm parsed agreements (≥ 90 % agreement rule, as in the RLM bench) |

---

## Social dynamics (low level, explicit)

How a 3GPP discussion converges: delegates argue technically, hear arguments they had not weighed, check them against
their company's interest, and move (or not); camps form around the big contributors; once a direction has momentum,
the undecided follow. The engine models that with a small state and a few rules, not a sociophysics simulation.

**The core is a merit comparison of competing solutions.** An issue (sub-topic) has two or more alternative
solutions (option A from one camp, option B from another, sometimes a hybrid). Delegates raise pros and cons of each
option, rebut or concede them, and usually the option that comes out technically best wins, judged against views the
group already shares: established agreements from earlier meetings, and general consensus on what matters (technical
merit, market need, implementation complexity). The social effects below only modulate that: who has heard which
pro/con, how hard a company holds on, and when the room tips.

**Pros/cons ledger per issue** (kept by the feature-lead agent, visible to everyone in the thread):

| Option | Criterion (`technical` / `market` / `complexity`) | Pro or con | Claim, evidence, source company | Status: raised / rebutted / conceded / accepted |

- Seeded from the Tdocs (phase 2: the pros/cons each Tdoc already argues for its option and against the others).
- Updated by the acts in the thread: a delegate raises a pro or con, rebuts one (with evidence), or concedes one.
- **Shared criteria weights** (the group's established view, e.g. backward compatibility and UE complexity weigh
  heavily in RAN2) plus a per-company tilt (an operator weighs market, a chipset vendor UE complexity). Defaults
  editable, shown in the report, tuned on one meeting only.
- **Merit score per option** = weighted sum of accepted pros minus accepted cons (rebutted claims count little,
  conceded ones fully). It is what a neutral expert would conclude from the discussion so far.

**State per delegate and issue:** preferred option and stance towards each option in [-1, 1] (oppose … support;
conditional = a stance with a condition),
conviction in [0, 1], the set of arguments heard. Initial values from the issue map (phase 2) and the company's Tdocs.

**Arguments are typed** (from the acts in phase 4): `technical` (performance, correctness, evidence from simulations),
`market` (deployment need, operator requirement, timeline/ecosystem), `complexity` (spec effort, UE/network
implementation cost, backward compatibility, testability). Each carries its source company and a strength the judge
assigns (evidence quoted, simulation results, mere assertion).

**Mechanisms (each one switchable, each one a parameter):**

| Effect | Rule (per turn, listener-side) | Grounding |
|---|---|---|
| Information spread | A delegate only weighs arguments it has heard: in the issue thread, in the FL summary, or via offline/bilateral exchanges (a few pairs per round, more likely between allies and the same region/class). New arguments spread; repeated ones add little. | Who has read which Tdoc / attended which offline session |
| Persuasion by discussion | The delegate re-evaluates the options from the ledger entries it has heard, with the shared criteria weights and its company's tilt; its stance moves towards that evaluation by (1 − conviction) and by its expertise in the criterion (an RF expert trusts a `technical` PHY con more than a market claim). Conviction rises when its option's pros stand, falls when an unanswered strong con stands. | Pros and cons are how positions really change |
| Company anchoring | Each delegate is pulled back towards its company's interest (stubbornness weight, Friedkin–Johnsen style); a delegate cannot cross to support against a core company interest, only to `conditional` or silence. | Delegates argue for their company, not for themselves |
| Coalitions / polarization | Companies with aligned stances form a camp (co-signing, joint compromise text); arguments from the own camp weigh more, from the other camp less; opposing camps can harden (conviction up) when both repeat themselves. | Way-forward proposals with many co-signers; entrenched FFS items |
| Bandwagon / herd | When the FL tally shows a clear majority including heavy-weight companies, undecided and low-conviction delegates move towards it (threshold-based, weighted by D4 weights); a heavy-weight objector damps it. | "Majority view" in FL summaries, last-minute convergence |
| Concession and compromise | When a sustained objection meets a majority, the chair rule invites a compromise; a delegate accepts if the compromise addresses its argument type (e.g. a `complexity` objection met by an optional feature / UE capability). | Typical WA / optional-feature outcomes |

**Where the LLM is and isn't:** the LLM writes each delegate's turn (in character), picks the act (which pro/con to
raise, rebut or concede, chosen from what its expertise and company care about), and the judge types and rates
arguments and decides whether a rebuttal holds; ledger, scores and stance updates are code. The LLM sees its own stance and conviction as context, so the text
stays consistent with the state.

**Measured, not assumed:** the backtest runs the engine with all effects, with none, and with each one off (ablation);
an effect stays on by default only if it does not worsen agreement F1/Brier. The read-out shows per proposal which
effect moved whom (argument trail).

---

## Phase 0: fixes that hold either way (small, first)

- Graph memory: persistent per-platform cursor (last action line sent), resume from it on reattach; the backend does
  not stop while its queue is non-empty (drain before exit; the on-demand backend stays wanted until drained).
- Graphiti budgets: `extract_summaries_batch` output budget sized to the batch (42/95 cut today), thinking off or
  capped for `extract_edges`, skip `dedupe_edges` calls with no existing facts.
- Finished runs exit: idle timeout in command-wait mode (default 2 h, configurable), and the report step closes the
  environments when done.
- `action_logger` total rounds from `minutes_per_round`; generated-but-unused config fields removed from the UI.

**Gate:** tests for cursor resume, drain-before-exit, idle exit; a 5-round run on the current path with graph backlog 0
at exit and no truncated Graphiti answers.

## Phase 1: backtest harness and ground truth (before any engine work)

- **Data:** extend spark-stack's ingest (`rlm/ingest/spark_3gpp.py`, fetch today covers Docs/Inbox/LSin/LSout) to fetch
  the chair notes and meeting report of a meeting; convert like other documents.
- **Ground truth:** parse chair notes per agenda item into `{statement, status, tdocs}` (agreed, WA, FFS, not pursued,
  noted); Henrik confirms a sample (D6).
- **Inputs per backtest case:** the Tdocs of meeting N (and the agreements of N-1 as starting state), never the chair
  notes of N.
- **Scoring:** match predicted proposal outcomes to ground-truth statements (deterministic matching by Tdoc/proposal
  id first, judged text match second, judge validated ≥ 90 % against labels); metrics: agreement recall and
  precision, status accuracy, Brier score of the probabilities.
- **Baselines (the simulation must beat them):** (c) merit rule: the option with the best merit score from the
  Tdoc-seeded ledger alone (no discussion); (a) tally rule: agreed if the feature-lead/Tdoc tally has a clear
  majority including no major objector; (b) the current StandardSim report.

**Gate:** ground truth for ≥ 2 agenda items confirmed; both baselines scored; harness runs offline in minutes.

## Phase 2: issue map (what is argued)

- Deterministic extraction of `Proposal N:` / `Observation N:` from every Tdoc (the helpers in
  `rlm/skills/3gpp/helpers.py` already parse Tdoc metadata and items).
- Model step: group proposals into issues per agenda item; classify each company's position per issue (support,
  oppose, conditional, silent) with a quoted line and Tdoc as evidence; feature lead summaries' tallies take
  precedence where present.
- Per issue: the alternative solutions (options) and the pros/cons each Tdoc claims for its option and against the
  others, typed by criterion, with quote and Tdoc (seed of the ledger).
- Output `issue_map.json` per project (also written to the graph as proposal/position edges).

**Gate:** against the RLM real references (RAN2#136 AI 9.3.1.1): tally recall ≥ 0.72 and precision ≥ 0.64 (the
current research harness's level), attribution ≥ 0.95, zero quotes not found in a Tdoc.

## Phase 3: grounded actors (who argues, and how)

- Companies and delegates from the issue map (who actually contributed), weights from D4; no stereotype stance
  strings.
- Persona = company positions per issue and their evidence (what to argue) + personality, seniority, expertise
  (how: insist, bridge, concede, object), generated from the company's own Tdocs, not the corpus head.
- Initial social state per delegate and issue (stance, conviction, expertise profile, company interest anchor) from
  the issue map and the company's Tdocs; camp membership from co-signed Tdocs.
- Interview stays possible per delegate.

**Gate:** persona audit: every stated position traces to the issue map (automatic check, 100 %); persona text
within budget; Henrik reviews 5 personas.

## Phase 4: meeting engine (where and when they argue)

- One thread per issue, opened by a feature-lead agent with the proposals and current tally; delegates of that agenda
  item take turns (bounded thread view: summary + last N replies).
- Structured acts, schema-validated: `raise_pro` / `raise_con` (option, criterion, claim, evidence), `rebut` (ledger
  entry, evidence), `concede` (ledger entry), `support` / `object` (option; `sustained` flag) / `conditional`
  (condition), `propose_compromise` (hybrid option, which cons it removes), `comment`; free text alongside for the
  record.
- Discussion order per issue: options presented, pros/cons round(s), rebuttals, FL summary with the ledger and merit
  scores, then positions; the chair step weighs merit and support (consensus = best-merit option with no sustained
  objection above the weight threshold).
- Social dynamics layer (section above): judge rates arguments, code updates stance/conviction, offline exchanges
  between thread rounds, bandwagon after each FL summary. All effects behind switches and parameters in the run config.
- Per meeting: k discussion rounds, feature-lead summary (way forward), chair step with an explicit rule (consensus =
  no sustained objection by a company above the weight threshold; else FFS or compromise into the next round).
  Agreements carry forward; between meetings companies update positions and may table compromise proposals.
- Several runs per case (seeds/temperature) give the probabilities. Concurrency bounded (default 8) so other lane users
  get through; no torch, no recommender.
- Supervision unchanged: run in its own scope, reattachable state on disk per turn.

**Gate:** on the backtest cases, beats baselines (a) and (c) on agreement F1 and Brier ((c) shows what the
discussion adds over the Tdocs alone); ablation table for the social effects (all / none / each off), effects that
worsen F1/Brier default off; one agenda item, one meeting, 5 runs in ≤ 1 h on the Spark; process memory ≤ 2 GB.

**Gate result (2026-12-18).** Pooled over RAN2#136 (9.3.1.1, 9.3.1.3.2; tuned there) and RAN2#135bis (9.3.1.1,
9.3.1.3.1, 9.3.1.3.2, 9.3.1.3.3; held out): 6 cases, 43 truth statements (confirmed 2026-12-19; first counted as 48:
the #135bis 9.3.1.3.3 report restates 5 decisions, now counted once). Brier pooled over all terms.

| method | found | predicted (p ≥ 0.5) | correct | F1 | Brier |
|---|---|---|---|---|---|
| (c) merit rule | 19/43 | 100 | 19 | 0.27 | 0.261 |
| engine, all effects on (held-out run) | 15/43 | 56 | 15 | 0.30 | 0.224 |
| engine, gate defaults (replay) | 18/43 | 60 | 17 | **0.34** | 0.230 |

(a) the tally rule exists only for RAN2#136 9.3.1.1 (F1 0.09). Ablation (48 statements, Brier truth-weighted per case; replay of
the recorded runs, pooled F1 / Brier with the effect off): persuasion 0.25 / 0.261, compromise 0.24 / 0.239, anchoring
0.29 / 0.255 (keep all three on); info_spread 0.33 / 0.254 (worsens F1: off, delegates read the whole thread);
coalitions 0.30 / 0.249 and bandwagon 0.30 / 0.249 (no effect: off). Runs: 26-36 min for 5 runs, max RSS 181 MB.
Limits: the defaults were chosen on both meetings, so the next meeting is the honest held-out; ablation replays the
acts, a live run with an effect off could differ. Open in phase 4: runs in their own scope (the engine is a CLI today).

**Carry-forward result (2026-12-19), off by default.** `issue_map --prior <earlier truth files>`: one model call marks
options an earlier meeting's agreements settle or exclude; the engine and (c) do not decide them again (settled
exclusive issue: no thread, outside the time budget; the FL opening names the agreements); `engine --replay` re-scores
recorded runs. Replay over the 6 gate cases: engine F1 0.33 -> 0.33, (c) 0.26 -> 0.25. Upper bound small: 6 of the
engine's false positives restate an earlier agreement (~+0.02-0.03 F1). The one-call mapping on the local model is
mostly wrong on inspection (e.g. a UDC agreement "excludes" a split-bearer option) and misses the real repeats.
Judge noise: a changed candidate list changes verdicts on untouched statements (about +-3 of 48, +-0.03 F1), so (c)
keeps carried options at p 0. Before turning it on: a reviewed mapping (Henrik confirms, like the truth files) or the
scoring judge per earlier agreement (settled only; partly circular).

**Procedural decisions (2026-12-19), tried and reverted.** RAN2#135 misses many chair decisions that defer (postpone
until RAN1, leave FFS) or coordinate (send LS, continue offline). A chair rule "blocked candidate + a deferral option on
the table -> the chair records the deferral" (deferral options marked by one model call) changed nothing on #135
(F1 0.29) and added 2 false positives on #135bis/#136 (0.33 -> 0.32): the engine rarely ends blocked on those issues.
Nothing in the state separates the 3 real deferrals from the other 27 deferral options (0-2 heavy backers, 7-20 %
support vs up to 5 and 88 % for options never deferred); at #135 9.3.1.4 no Tdoc backs waiting, yet the chair postponed
for RAN1. LS decisions could come from the Tdocs' own LS proposals but gain about 3 of 91 statements, within judge
noise (+-0.03 F1). The real gap at a study item's first meeting is over-agreement (56 predicted, 15 right at #135).
Further tuning on 91 unconfirmed statements fits noise: next, Henrik confirms the truth files.

## Phase 5: trend channel (external influence)

- Broadcast channel where only large companies and operators post (statements derived from their positions and
  public requirements); delegates see the top few as background.
- Weight switch; the backtest reports its effect (on/off) instead of assuming one.

**Gate:** effect measured on the backtest cases; default on only if it does not worsen F1/Brier.

**Result (2026-12-19): built, off by default (no effect).** Effect `trend`: every heavy-weight company (weight >=
block_weight) and every operator with a position backs its company-interest option per issue as a market pro everyone
hears, rated an assertion (no new parameters; positions are the only source, no public requirement documents are
ingested). Replay over all 11 cases (86 confirmed statements): F1 0.32 -> 0.32, Brier 0.242 -> 0.240; 17 of 526
option probabilities changed, 6 crossed p 0.5 in both directions. Heavy weights mostly back the side that wins already.
Not measured: the prompt-level effect in a live run (5 runs per arm cannot resolve an effect this small).
Next (Henrik 2026-12-19): decision-model baselines (d) fitted chair model and (e) LLM chair judgement, scored against
the engine; the engine stays the explanation layer if either wins.

**Decision-model baselines (2026-12-19).** `python -m backend.app.backtest.decision fit|llm <engine predictions>...`:
(d) logistic regression on the starting state (support, backers, heavy objectors, operators, merit share, chair
candidate, exclusive, 1/options, issue stake rank), leave-one-meeting-out; (e) one LLM call per issue as the chair
(209 calls, 3.6 min for all 11 cases vs ~30 min per agenda item for the engine). Same candidates as the engine (its ids
and texts), so cached judge verdicts apply and methods differ only in p. 11 cases, 526 options, 72 agreed (14 %):

| method | option Brier | AUC | AP | F1 @ p 0.5 (truth level) | F1, threshold from the other meetings (options) |
|---|---|---|---|---|---|
| always the base rate | 0.118 | 0.50 | 0.14 | - | - |
| (c) merit rule | 0.244 | 0.58 | 0.24 | 0.27 | 0.27 |
| engine, gate defaults | 0.212 | 0.65 | 0.23 | 0.32 | 0.36 |
| (d) fitted chair model | 0.112 | 0.69 | 0.28 | 0.04 | 0.32 |
| (e) LLM chair | 0.200 | 0.65 | 0.26 | 0.28 | 0.30 |

Findings: Brier as used so far misled (the engine and (c) are worse than predicting 14 % everywhere: overconfident).
Ranking power is low for every method (AUC 0.58-0.72). Weighted Tdoc support alone ranks as well as the engine (AUC
0.66); support + issue stake rank in a 2-feature logistic model (leave-one-meeting-out) is best: Brier 0.109, AUC 0.72
(features picked after seeing all meetings: mild selection). Adding the engine's or the LLM's p to (d) changes nothing
(AUC 0.69-0.70). So on these cases the discussion simulation adds no predictive information beyond who backs an option
in the Tdocs and whether its issue gets discussed. Consequence for phase 6: predictor = a calibrated support/stake
model with a threshold fitted on other meetings; the engine stays the explanation layer (argument trail, who moved
whom); report AUC/AP and Brier against the base rate, not F1 at 0.5 alone.

**Decisions vs study scope (2026-12-19).** Early study meetings agree study directions, not outcomes (Henrik): every truth
statement now has a kind (`ground_truth tag`, model-tagged, Henrik spot-checks; a set kind is kept): decision / scope /
procedural. Decisions per meeting: #133bis 6 of 49, #134 7 of 30, #135 22 of 43, #135bis 11 of 21, #136 21 of 35
(#131bis-#133 ingested as context only: almost nothing but study direction). Scored on decisions only (`score --kinds
decision`, `decision fit --kinds decision`; the committed chair-fit files use these labels), 11 cases, 47 of 526 options
agreed (9 %): base rate Brier 0.081; (c) 0.249 / AUC 0.54; engine 0.217 / 0.61; (d) 0.083 / 0.61; (e) 0.199 / 0.61;
support + stake LOMO 0.079 / 0.67 (only it beats the constant). Decisions found at p >= 0.5: (c) 24/49, engine 17/49,
(e) 18/49. Part of the earlier ranking signal came from scope statements; which concrete decision is recorded is only
weakly predictable from the contributions. #133bis/#134 have truth but no cases yet (`run_heldout.sh <folder> candidates
<items>`: issue map, actors, (c), candidate list, judge verdicts; no engine runs).

**Early study meetings as cases (2026-12-19).** #133bis/#134 built as candidate cases (10 agenda items, 163 issues, 417
options, no engine runs; (d) refitted on all 21 cases, decision labels). Only 11 of 417 options match a decision
(2.6 %, vs 8.9 % at #135-#136). Brier / AUC on decisions:

| cases | agreed | base rate | support + stake (LOMO) | (d) | (e) | (c) |
|---|---|---|---|---|---|---|
| all 5 meetings | 58 / 943 (6.2 %) | 0.058 | 0.057 / 0.64 | 0.059 / 0.60 | 0.184 / 0.61 | 0.233 / 0.54 |
| #135-#136 | 47 / 526 | 0.081 | 0.081 / 0.68 | 0.082 / 0.62 | 0.199 / 0.61 | 0.249 / 0.54 |
| #133bis-#134 | 11 / 417 | 0.026 | 0.028 / 0.73 | 0.029 / 0.72 | 0.165 / 0.61 | 0.212 / 0.57 |

At study meetings "nothing is decided" is as good as any model; support and stake rank the few decisions there about as
well as later (AUC 0.73 on 11 positives: noisy). No method beats the constant on calibration. Phase 6: support + stake as
a ranking (most likely outcomes first), not a probability; meeting stage as an input; the engine as the explanation
layer.

## Phase 6: read-out, report, UI

- Result per proposal: status timeline over meetings, probability, argument trail (who moved it, with which act).
- Report prompts rewritten: grounded in the issue map and the run; no "crowd behavior"; background knowledge only when
  labelled.
- UI: Step 3 shows meetings, threads and live tallies instead of a feed; Step 4 the per-proposal table first.
- README and spark-stack CLAUDE.md updated; OASIS path removed (D5).

**Gate:** Henrik reviews one full report for a backtest case against its real chair notes.

---

## Risks

- **Few ground-truth cases:** two meetings and a handful of agenda items cannot prove generalisation; add meetings
  (ingest is cheap) before tuning on one case.
- **Position classification errors** propagate into every run: phase 2's gate is strict for that reason.
- **Too many knobs:** the social effects add parameters; keep each to one or two, fix defaults on one meeting, and
  prefer turning an effect off over tuning it.
- **Overfitting the rule:** the chair rule and weights are parameters; tune them on one meeting, report on another.
- **Lane load:** runs share the Spark's model with other users; bounded concurrency and runs off-hours.
- **Scope creep:** the trend channel and UI come last; phases 1–4 alone answer "does it predict better than a tally".

## Order and size (rough)

| Phase | Size |
|---|---|
| 0 fixes | 1 day |
| 1 backtest + ground truth | 2–3 days + D6 labelling |
| 2 issue map | 2–3 days |
| 3 actors | 1–2 days |
| 4 engine + social dynamics | 4–6 days |
| 5 trend channel | 1 day |
| 6 read-out/report/UI | 2–3 days |
