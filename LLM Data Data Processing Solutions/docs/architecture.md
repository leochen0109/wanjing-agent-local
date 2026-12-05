# Architecture

```
┌──────────────────────────── Browser ────────────────────────────┐
│ Next.js 16 static export (web/): 12 pages, ECharts, light/dark   │
│ polling (700 ms – 10 s) for live stages, benchmarks, reviews     │
└───────────────▲──────────────────────────────────────────────────┘
                │ same origin  /api/*   /api/artifacts/{id}/file
┌───────────────┴──────────── FastAPI (backend/main.py) ───────────┐
│ api/routes.py  REST contract (spec §5.10), OpenAPI at /docs       │
│ services/      requirement · taxonomy · decomposition · rubric    │
│                execution · annotation · dataset · benchmark       │
│                analysis · playground · llm                        │
│ evaluation/    judges (rule, heuristic, VLM) · scoring (pure)     │
│ adapters/      MockVideoAgent V1/V2/V3 · WanjingAgent (HTTP)      │
│ core/          config · db · ids · versions · media (ffmpeg)      │
└───────┬──────────────────────┬─────────────────────┬─────────────┘
        │ SQLAlchemy 2          │ files               │ HTTP
   SQLite data/ldps.db     data/artifacts/       万镜 Agent :8765 (real runs)
   or PostgreSQL           (mock clips, real     DashScope (Qwen parser, Qwen3-VL judge)
                            imports, SRT, JSON)
```

## Layers

| Layer | Responsibility | Key files |
|---|---|---|
| Presentation | Pages, charts, trace viewer, review UI. Query parameters instead of dynamic routes so the export stays static. | `frontend/src/app/*/page.tsx`, `components/` |
| API | Validation, hidden-sample masking, async starts (playground, benchmarks, real runs). | `backend/api/routes.py` |
| Services | Business logic per module (spec §3). Each function takes a SQLAlchemy session. | `backend/services/*` |
| Evaluation | Judges return per-criterion results; scoring is pure and unit-tested. | `backend/evaluation/*` |
| Adapters | One interface for every agent: `run(task, config, workdir, emit) -> ExecutionResult`. | `backend/adapters/*` |
| Storage | One relational schema for SQLite and PostgreSQL; media on disk with sha256. | `backend/models.py`, `core/db.py` |

## Concurrency

- Playground runs and benchmarks run in background threads, each stage in its own short transaction.
- An execution commits its "running" row before calling the agent and buffers trajectory events in memory
  (`execution.LIVE`), so a 15-minute real run never holds the SQLite write lock. Viewers read the in-memory
  events until the run is written.
- SQLite runs in WAL mode with a 30 s busy timeout.

## Determinism and reproducibility

- Mock agents draw every decision from `sha256(agent_key | task fingerprint | config hash)`; the rendered clip is
  cached by content hash, so the same inputs give byte-identical files.
- Benchmarks reuse executions by cache key (agent build included) and score against the rubric id frozen into each
  dataset sample. A stored annotation is reused only if rubric, judge version and scoring version match.
- Every annotation stores `rubric_id`, judge bundle and `scoring_version`; every benchmark run stores dataset
  version, rubric template, judges and scoring version (`backend/core/versions.py`).

## Extending

- New agent: implement `AgentAdapter.run` in `backend/adapters/`, register an `AgentVersion` row
  (`services/execution.seed_agents`) and map it in `adapter_for`.
- New criterion type: add it to `services/decomposition.ASPECTS`, `services/rubric.TEMPLATE` and a branch in a judge.
- New scenario (not video): reuse the whole pipeline; replace the taxonomy tree, the parser lexicon and the judges.
