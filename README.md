# StandardSim

Simulates 3GPP standardization work: it reads a meeting's contributions (Tdocs), builds a knowledge
graph of the companies, proposals and technical concepts in them, generates delegates with company
affiliations and positions, lets them debate in a multi-agent simulation, and reports the likely outcome.

StandardSim is a fork of [MiroFish](https://github.com/666ghj/MiroFish) (multi-agent prediction engine)
and runs its agents on [OASIS](https://github.com/camel-ai/oasis) (CAMEL-AI). Its knowledge graph is
[Graphiti](https://github.com/getzep/graphiti) on Neo4j. It is built for a local inference box (a DGX Spark
serving Qwen4 behind a LiteLLM gateway) and works with any OpenAI-compatible provider, cloud included.

## Workflow

1. **Ontology** — upload documents (Markdown, PDF, text) and state what to predict; the model proposes the
   entity and relation types of the domain.
2. **Knowledge graph** — the documents are split into chunks; Graphiti extracts entities and relations from
   each, resolves them against the graph (no duplicates) and stores them with embeddings in Neo4j.
   Builds run in parallel, are checkpointed per chunk, and can be paused and resumed.
3. **Simulation prep** — agent personas from the graph's actors, plus synthetic 3GPP delegates.
4. **Simulation** — the agents interact on OASIS (Twitter- or Reddit-style platforms) over several rounds.
5. **Report** — a report agent queries the graph and the simulation; you can also interview single agents.

## 3GPP extensions

### Synthetic delegates

The upstream pipeline only creates agents from entities found in the documents. StandardSim also generates
**synthetic delegates**: fictive persons with a realistic company, working group, expertise, seniority, role
and stance, grounded in the uploaded contributions.

1. A model reads the documents, infers which 3GPP companies matter for the debate and divides a configurable
   number of delegates among them.
2. A second call generates each delegate's persona: name, bio, detailed persona, MBTI, country, expertise
   areas and stance.
3. Synthetic delegates join the graph's entities as OASIS agents (conference hours 08:00–17:00).

Company library (`backend/app/data/3gpp_companies.json`), 25 major participants:

| Region | Companies |
| ------ | --------- |
| EU | Ericsson, Nokia, Deutsche Telekom, Orange, Vodafone |
| US | Qualcomm, Intel, Apple, Google, AT&T, T-Mobile, InterDigital |
| CN | Huawei, ZTE, OPPO, vivo, China Mobile, CATT |
| APAC | Samsung, MediaTek, KDDI, NTT DOCOMO, Sharp, Panasonic, LG Electronics |

Working groups: RAN1, RAN2, RAN3, SA1, SA2, SA3, CT1, CT4.

`POST /api/simulation/prepare` takes three optional fields (also in the preparation UI):

```json
{
  "enable_synthetic_delegates": true,
  "synthetic_delegate_count": 30,
  "synthetic_delegate_config": null
}
```

`synthetic_delegate_config` takes a manual company list instead of the inferred distribution.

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
| Backend | Flask API, port 5001; graph build, simulation runner, report agent | `backend/app/` |
| Knowledge graph | Graphiti 0.32 (concurrent ingestion) on Neo4j 5 | `backend/app/services/_backends/graphiti/` |
| Embeddings | any OpenAI-compatible `/v1/embeddings`; locally Qwen3-Embedding-0.6B on CPU (llama.cpp) | `docker-compose.deps.yml` |
| Simulation | OASIS 0.2.6 / camel-ai 0.2.90, run as subprocesses | `backend/scripts/` |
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

- **UI:** https://sim.tensho.io (tailnet only, Authentik login). Pages: `/process/<projectId>`,
  `/simulation/<simulationId>`, `/simulation/<simulationId>/start` (live progress), `/report/<reportId>`.
- **On demand:** only a socket listens. The first visit starts the UI and the backend (a few seconds); the UI stops
  after 15 minutes without a visitor, the backend once the UI is gone and no simulation runs.
- **Simulations** run in their own systemd scope (`standardsim-sim-<id>-<start>`, `SIMULATION_SYSTEMD_SCOPE=true`),
  which keeps the backend up until the simulation finishes or is stopped. Logging out, closing the browser or
  restarting the backend does not affect them; a restarted backend reattaches (progress rebuilt from the action logs,
  graph memory updates resumed). A reboot ends a running simulation (marked failed afterwards).
- **Stop a simulation:** Stop in the UI, or `systemctl --user stop standardsim-sim-<id>-<start>.scope`.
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
- **Thinking, app calls** (ontology, personas, simulation config, report): `LLM_MODEL_NAME=spark-reasoning`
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
cd backend
uv run pytest            # unit tests (no model, no Neo4j needed)
```

Upgrading Python packages: `uv lock --upgrade && uv sync`. camel-oasis pins an old neo4j driver; the
override in `backend/pyproject.toml` (`[tool.uv] override-dependencies`) lets Graphiti use 5.26+.

Architecture decisions: `docs/adr/`.

## Acknowledgments

Built on [MiroFish](https://github.com/666ghj/MiroFish) by 666ghj / Shanda Group,
[OASIS](https://github.com/camel-ai/oasis) by CAMEL-AI and [Graphiti](https://github.com/getzep/graphiti)
by Zep. License: AGPL-3.0.
