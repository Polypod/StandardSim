# StandardSim

Simulates a 3GPP working-group meeting: it reads the meeting's contributions (Tdocs), finds per agenda item the
issues and the options companies propose, lets one delegate per contributing company argue its company's positions
in a thread per issue, decides by a feature lead and an explicit chair rule, and reports per proposal how likely it is
to be agreed and why, with the limits the backtest against real chair notes measured.

StandardSim began as a fork of [MiroFish](https://github.com/666ghj/MiroFish) (multi-agent prediction engine); the
social-media simulation it inherited (OASIS) was replaced by the meeting engine (`docs/superpowers/plans/`). Its
knowledge graph is [Graphiti](https://github.com/getzep/graphiti) on Neo4j. It is built for a local inference box (a DGX Spark
serving Qwen4 behind a LiteLLM gateway) and works with any OpenAI-compatible provider, cloud included.

## Workflow

1. **Ontology** — upload documents (Markdown, PDF, text) and state what to predict; the model proposes the
   entity and relation types of the domain.
2. **Knowledge graph** — the documents are split into chunks; Graphiti extracts entities and relations from
   each, resolves them against the graph (no duplicates) and stores them with embeddings in Neo4j.
   Builds run in parallel, are checkpointed per chunk, and can be paused and resumed.
3. **Meeting setup** — agenda items from the Tdocs' front matter (3GPP ingest Markdown); per chosen item an issue
   map (issues, options, which Tdoc backs what, pros and cons), the companies and their delegates. The meeting
   simulation needs the Tdocs only, not the graph.
4. **Discussion** — per issue a thread: delegates raise pros and cons, rebut, concede, support or object; positions
   move with the arguments each company has heard; the feature lead drafts compromises; the chair rule decides.
   Several runs (default 5), each in its own systemd scope when supervised.
5. **Result** — per proposal a likelihood rank (weighted Tdoc support and how much its issue is discussed), how the
   runs ended for it, and why (Tdoc pros/cons, who moved, compromises); what stays open for the next meeting; a
   report; interviews with single delegates grounded in their company's Tdocs and their acts.

## 3GPP extensions

### Meeting simulation and backtest

- **Engine:** `backend/app/meeting/` (issue map, actors, merit, engine, read-out, report); CLIs for the backtest,
  `app_run.py` for the app. Social effects (persuasion, anchoring, compromise; information spread, coalitions,
  bandwagon and the trend channel off) are switchable and were chosen by ablation.
- **Delegates:** one per contributing company (more for companies with many lead Tdocs); positions come only from the
  issue map, a model writes only the manner of arguing. That style text may not claim evidence the company's Tdocs do
  not report (field trials, prototypes, deployments, measurements, customer data): it is asked again once, else
  dropped, and the actor audit flags it. Before this check delegates repeated invented trials as evidence.
- **Backtest:** `backend/app/backtest/` against the chair notes of RAN2#133bis-#136 (6G user plane, 21 agenda items);
  truth statements tagged decision / scope / procedural. What the read-out may claim follows from it: the likelihood
  ranks agreed options above the others (AUC ~0.64) but is no better calibrated than the base rate, and the
  discussion simulation adds no predictive information beyond it; it explains (confirmed after the style fix:
  `backtest/persona2-comparison.md`). Later meetings are not predicted. Results per phase:
  `docs/superpowers/plans/2026-12-18-meeting-simulation.md` and `2026-12-19-phase6-readout.md`.
- **API:** `/api/meeting/*` (`backend/app/api/meeting.py`). Reports of the earlier feed simulations stay readable
  (`/api/report/<id>`).

### Knowledge graph for standards documents

- **Extraction tuned for technical documents.** Graphiti's default entity prompt is written for chat memory
  ("never extract abstract concepts", "when in doubt, do not extract") and drops the mechanisms, procedures
  and parameters contributions are about. StandardSim replaces that one prompt
  (`backend/app/services/_backends/graphiti/prompts.py`): it extracts actors and domain concepts, never
  guesses what an abbreviation stands for (in RAN2 text "SN" is a sequence number, not a "Secondary Node"),
  and names numbered items with their Tdoc (`R2-2608128 Proposal 1`), so proposals of different companies
  stay apart.
- **Each chunk knows its document.** Uploaded files are joined with a `=== <file> ===` line; every chunk's
  extraction is told which Tdoc(s) it comes from.
- **Ontology types** label the extracted entities (company, standards body, person …).

## Architecture

| Part | What | Where |
| ---- | ---- | ----- |
| Frontend | Vue 3 + Vite, port 3000 | `frontend/` |
| Backend | Flask API, port 5001; graph build, meeting simulation (prepare/run as subprocesses), read-out, report | `backend/app/` |
| Knowledge graph | Graphiti 0.32 (concurrent ingestion) on Neo4j 5 | `backend/app/services/_backends/graphiti/` |
| Embeddings | any OpenAI-compatible `/v1/embeddings`; locally Qwen3-Embedding-0.6B on CPU (llama.cpp) | `docker-compose.deps.yml` |
| Meeting engine | issue map, actors, threads, chair rule, read-out; numpy for the likelihood model | `backend/app/meeting/` |
| Models | any OpenAI-compatible chat API (local gateway, OpenAI, OpenRouter, DeepSeek …) | `.env` |

Project files, extracted text and build checkpoints live in `backend/uploads/` (not in git); the graph lives
in Neo4j's volume `standardsim-deps_neo4j-data`.

## Quick start

Prerequisites: [bun](https://bun.sh), Node.js 18+ (Vite), Python 3.11–3.12, [uv](https://docs.astral.sh/uv/), Docker.

```bash
# 1. Configuration: copy, then fill in keys and endpoints (see Configuration below)
cp .env.example .env

# 2. Neo4j + local CPU embedder (or point GRAPHITI_EMBED_* at a hosted embedding API)
hf download Qwen/Qwen3-Embedding-0.6B-GGUF Qwen3-Embedding-0.6B-Q8_0.gguf --local-dir ~/models/embed/qwen3-embedding-0.6b
docker compose -f docker-compose.deps.yml up -d

# 3. Dependencies (bun for root + frontend, uv venv for the backend)
bun run setup:all

# 4. Run frontend and backend
bun run dev
```

Frontend `http://localhost:3000`, API `http://localhost:5001`. Docker alternative for the app itself:
`docker compose up -d` (image `mirofish-local:latest`, uses `.env`).

`.env.local`, when present, is loaded **instead of** `.env`.

### On the DGX Spark (supervised, on demand)

On the Spark, StandardSim is not started by hand: systemd user units in the `spark-stack` repo
(`systemd/user/standardsim-*`, installed by `scripts/standardsim-install.sh`) start it when needed.

- **UI:** https://sim.tensho.io (tailnet only, Authentik login). Pages: `/process/<projectId>` (graph, meeting
  setup), `/meeting/<simulationId>` (setup, discussion, result, delegates; `?tab=result` etc. opens a tab),
  `/report/<reportId>` (earlier reports).
- **On demand:** only a socket listens. The first visit starts the UI and the backend (a few seconds); the UI stops
  after 15 minutes without a visitor, the backend once the UI is gone and no simulation runs.
- **Simulations:** prepare and run each in their own systemd scope (`standardsim-sim-<id>-<phase>-<start>`,
  `SIMULATION_SYSTEMD_SCOPE=true`), which keeps the backend up until it ends. Logging out, closing the browser or
  restarting the backend does not affect them; status is read from the process and the files (threads are written
  after every turn), so nothing needs reattaching. A reboot ends a run (failed); Resume continues at the first
  unfinished thread. One run at a time (the engine uses 8 parallel model calls on the shared lane).
- **Stop a simulation:** Stop in the UI, or `systemctl --user stop standardsim-sim-<id>-<phase>-<start>.scope`.
- **Status and logs:** `systemctl --user list-units 'standardsim-*'`, `journalctl --user -u standardsim-backend -f`.
- **After a code change:** `systemctl --user restart standardsim-backend` (running simulations keep going); the UI
  is rebuilt the next time it starts (`systemctl --user stop standardsim-frontend` to force that).
- `bun run dev` is for development only: stop the units first (`systemctl --user stop standardsim-ui.socket
  standardsim-frontend standardsim-backend`); its simulations end with it (closing the terminal too).

## Configuration

All settings are environment variables (`.env`); `.env.example` lists every one with its default.

### Models

```env
LLM_API_KEY=...
LLM_BASE_URL=https://your-gateway.example/v1 # any OpenAI-compatible endpoint
LLM_MODEL_NAME=spark-general
LLM_JSON_MODE=true                            # false for servers without response_format

NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=...

GRAPHITI_EMBED_BASE_URL=http://localhost:8095/v1
GRAPHITI_EMBED_MODEL=qwen3-embedding-0.6b
GRAPHITI_EMBED_API_KEY=local
```

**Cloud providers.** Point `LLM_BASE_URL` / `LLM_MODEL_NAME` at OpenAI, OpenRouter, Together, a LiteLLM
gateway's cloud models, etc. Graphiti uses the chat-completions API with JSON-schema output; for providers
without JSON-schema support (e.g. DeepSeek) set `GRAPHITI_STRUCTURED_OUTPUT=json_object`. OpenAI reasoning
models (gpt-5, o-series) get `max_completion_tokens` and no temperature automatically. Lower
`GRAPHITI_INGEST_WINDOW` to stay under a provider's rate limit (429s are retried with backoff).

### Sampling and thinking

- **Sampling.** By default (`LLM_SAMPLING=provider`) StandardSim sends **no temperature**, so the provider's
  defaults apply. On the Spark that is right: Alzeo's proxy applies Qwen4's model-card sampling for the
  request's mode — thinking: temperature 1.0, top_p 0.95, top_k 20; non-thinking: temperature 0.7,
  top_p 0.8, top_k 20, presence_penalty 1.5 — but only when a request sets none of them.
  `LLM_SAMPLING=app` restores the temperatures written in the code (tuned for GPT-4o-mini).
- **Thinking, app calls** (ontology, issue map, delegates, discussion, judge, report, interviews): `LLM_MODEL_NAME=spark-reasoning`
  thinks at high on whatever lane serves the Spark; `LLM_REASONING_EFFORT` sets a level where the model
  name accepts one. Thinking requests get at least `LLM_REASONING_MAX_TOKENS` (16384) of output room,
  because the reasoning counts against it.
- **Thinking, graph build.** Thinking is chosen per Graphiti prompt: the prompts in
  `GRAPHITI_THINKING_PROMPTS` (default: entity and relation extraction, where reasoning finds more) go to
  `GRAPHITI_THINKING_MODEL` at `GRAPHITI_THINKING_EFFORT`; the many short calls (dedupe, attributes) stay on
  `GRAPHITI_LLM_MODEL` without reasoning. Empty `GRAPHITI_THINKING_MODEL` = no thinking.

On the Spark the `spark-*` aliases have a fixed level (`spark-general` off, `spark-reasoning` high) and
ignore a client's `reasoning_effort`; a chosen level needs the served model name (e.g. `qwen4-35b-a3b`,
levels `none` `minimal` `low` `medium` `high` `xhigh` `max`). The served name changes when the box switches
lanes; the aliases follow.

### Graph build

| Variable | Default | Meaning |
| -------- | ------- | ------- |
| `GRAPHITI_INGEST_WINDOW` | 10 | chunks extracted and resolved at the same time (1 = one by one) |
| `GRAPHITI_MAX_COROUTINES` | 10 | model calls at the same time inside one Graphiti step |
| `GRAPHITI_LLM_MODEL` | `LLM_MODEL_NAME` | model of the non-thinking prompts |
| `GRAPHITI_THINKING_MODEL` / `_EFFORT` / `_PROMPTS` | off / – / extraction | thinking per prompt, see above |
| `GRAPHITI_LLM_MAX_TOKENS` | 4096 | output cap per call; an answer that repeats itself stops here and is retried at once |
| `GRAPHITI_THINKING_MAX_TOKENS` | 16384 | output cap of a thinking call (its reasoning included) |
| `GRAPHITI_LLM_TEMPERATURE` | not sent | temperature of Graphiti's calls |
| `GRAPHITI_STRUCTURED_OUTPUT` | `json_schema` | or `json_object` |

Chunk size (500 characters, overlap 50) is a project setting; changing it for a graph that is half built
would break its checkpoint, so it only applies to new builds.

## The graph build

- **Parallel and in order.** Up to `GRAPHITI_INGEST_WINDOW` chunks are extracted and resolved at once.
  Graphiti's concurrent ingestion commits them in document order and repairs what a chunk resolved against a
  graph state that an earlier chunk changed, so no entity is created twice and later facts still invalidate
  earlier ones. Each chunk keeps the previous chunks as context.
- **Checkpointed.** Every finished chunk is recorded in `backend/uploads/graph_checkpoints/<graph>.json`.
- **Pause and resume.** *Pause Build* (or `POST /api/graph/build/pause {"project_id": …}`) lets the running
  chunks finish, then stops; *Resume Build* (`POST /api/graph/build {"project_id": …, "resume": true}`)
  continues with the next chunk. A build cut off by a crash or restart shows as paused and resumes the same way.
- **Progress** shows chunks done and the time left at the current rate; the backend log prints, every 200
  model calls, a table of calls, seconds, tokens and truncations per Graphiti prompt.

Measured on RAN2#136 (84 Tdocs, 1.78 M characters, 5,310 chunks of 500), Qwen4-35B-A3B on a DGX Spark,
first 40 chunks:

| | Graphiti 0.11, one chunk at a time | StandardSim, window 10, no thinking | StandardSim, window 10, thinking `low` in extraction |
| --- | --- | --- | --- |
| Seconds per chunk | 41 | 9–13 | 21 |
| Entities / relations | 114 / 212 | 125 / 237 | 162 / 296 |
| Duplicate entities | yes (e.g. "RLC" twice, four invented meanings of "SN") | none | none |

Thinking costs time almost only in relation extraction (about 2,200 output tokens per call) and finds about
30 % more entities and 25 % more relations (e.g. "HARQ-failure-triggered ARQ retransmission",
"outdated RLC SDU", the agenda item). For the whole meeting that is roughly 30 h with thinking against
roughly 18 h without, at window 10.

## Development

```bash
git config core.hooksPath .githooks          # once per clone: pre-commit check, see below
backend/.venv/bin/python -m pytest -q backend/tests   # unit tests from the repo root (no model, no Neo4j needed)
```

Upgrading Python packages: `uv lock --upgrade && uv sync`.

**3GPP text stays out of git.** This repository is public and 3GPP's terms of use forbid redistributing Tdocs and
chair notes. The pre-commit hook (`.githooks/check_3gpp_text.py`) blocks a commit that stages a private data folder,
adds more than 20 Tdoc numbers to a file, or adds text found word for word in the local 3GPP corpus
(`~/data/3gpp/md_files`, or `STANDARDSIM_3GPP_CORPUS`; indexed once into `~/.cache/standardsim`). A reviewed false
positive: `git commit --no-verify`.

Architecture decisions: `docs/adr/`.

## Disclaimer

All output is simulated. Company names only identify the authors of the public 3GPP contributions used as
input; delegates, their statements, scores and outcomes are model-generated and are not statements, positions or
views of any company or person, nor predictions of 3GPP decisions. Not affiliated with 3GPP or ETSI. Full notice:
[DISCLAIMER.md](DISCLAIMER.md).

## Acknowledgments

Built on [MiroFish](https://github.com/666ghj/MiroFish) by 666ghj / Shanda Group (its OASIS-based simulation by
CAMEL-AI was used until phase 6) and [Graphiti](https://github.com/getzep/graphiti) by Zep. License: AGPL-3.0.
