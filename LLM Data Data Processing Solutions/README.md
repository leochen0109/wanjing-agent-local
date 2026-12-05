# Agent Eval Studio · LLM Data Processing Solution

An agent evaluation and continuous-improvement platform. The first scenario is a video agent: turn real
requirements into structured, versioned evaluation tasks, run them through agent versions, score every
result against a weighted rubric, route uncertain cases to human review, and compare versions on a frozen
benchmark so you know whether a change actually helped, what broke, and what to fix next.

Specification: [`spec.md`](spec.md) (v1.1). Everything below is implemented and covered by tests.

```
Requirement → Task → Taxonomy → Subtasks → Rubric → Agent execution → Trajectory + artifacts
            → AI annotation → Human review → Dataset version → Benchmark → Failure analysis → Improvement → Regression test
```

## What you get

| Page | What it does |
|---|---|
| Overview | KPIs (tasks, executions, success rate, quality, pending reviews, dataset versions, latest benchmark, real runs), version trend, failure and category distributions, recent executions. Every KPI and chart drills down. |
| Live Playground | Type a requirement and watch 8 real stages run: parsing, taxonomy, decomposition, rubric, execution (mock V1/V2/V3 and the real 万镜 Agent), artifacts, AI evaluation, final report. Add the task to a dataset in one click. |
| Requirements | Add real or expert requirements, preview the parse, generate tasks, template variants (SYNTHETIC) and edge cases (EDGE). |
| Task Explorer | Search and filter tasks; task detail with provenance, parsed slots, subtasks, rubric, all executions, and run buttons per agent version. |
| Taxonomy | Coverage sunburst over tax-v1, gaps, editable keywords and capabilities, add subcategories. |
| Rubric Editor | Edit criteria, weights, hard/soft type and verification method. Saving creates a new version; results keep pointing at the version they were scored with. |
| Executions | Every run with filters; the three-pane trace viewer (timeline, step / tool-call detail, video and artifacts) with per-criterion evaluation evidence from every judge. |
| Video Review | Queue routed by review-policy-v1; play the video, re-score criteria, confirm / override / reject. The human verdict becomes final and is labelled VERIFIED. |
| Datasets | Versioned datasets with leakage-safe dev / val / hidden splits, quality checks, publish (immutable) and freeze (needs an approver), run a benchmark. |
| Benchmarks | V1 vs V2 vs V3 (and REAL): grouped metrics, release trend, category × version heatmap, quality vs cost, per-task diff with regressions highlighted. |
| Failure Analysis | Failure taxonomy distribution, failure rate by task type and difficulty, category × version heatmap, how failures change across versions, worst cases with links to traces. |
| Improvements | Proposals generated from benchmark failures (template or Qwen), accept / implement / verify against the next run, with improved and regressed categories. |

Data is always labelled: REAL (real user request or real agent run), EXPERT, SYNTHETIC, EDGE, MOCK (deterministic
simulator, watermarked "MOCK · Vx" in the video itself) and VERIFIED (human-reviewed). Mock results are never shown
as real ones.

## Quick start

Windows: double-click `start.bat`. macOS / Linux: `./start.sh`. Then open http://127.0.0.1:8790.

The first start creates `.venv`, installs the Python dependencies, builds the UI if `web/` is missing and npm is
available, and seeds sample data plus three preset benchmarks (about 3 minutes, all offline). Later starts take a
few seconds.

Requirements: Python 3.11+. Node.js 20+ only if you want to rebuild the UI (`web/` is a static export served by
FastAPI, so no Node at runtime). ffmpeg is bundled through `imageio-ffmpeg`.

Manual run:

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt     # Windows: .venv\Scripts\pip
cd frontend && npm install && npm run build && cd ..                  # writes ../web
LDPS_FAST=1 .venv/bin/python -m backend.seed                          # --reset to rebuild from scratch
.venv/bin/python -m uvicorn backend.main:app --port 8790
```

Frontend development with hot reload: run the backend on 8790, then
`cd frontend && NEXT_PUBLIC_API=http://127.0.0.1:8790 npm run dev` and open http://localhost:3000.

## The 3-minute demo

See [`docs/demo_script.md`](docs/demo_script.md). Short version: Playground → "Beach demo" → Run evaluation.

Input: "Generate a 10-second cinematic video of a person running on a beach at sunset, with a 16:9 aspect ratio."

| Step | Result (reproduced by `tests/integration/test_playground_flow.py`) |
|---|---|
| Parse | subject person, setting beach · sunset, action running, style cinematic, 10 s, 16:9 |
| Classify | Video Generation / Text-to-Video, difficulty medium |
| Rubric | 7 criteria: 3 hard (duration, aspect ratio, playable), 4 soft (subject, setting, action, style), weights sum to 100 |
| V1 | renders a 6 s clip → hard constraint "duration" fails → task fails, category Constraint Violation |
| V2 | all hard constraints pass, quality ≥ 0.70 → success |
| Benchmarks | on the frozen "Video Agent Core" v1 set: V1 12 %, V2 73 %, V3 85 % success (seeded offline, before any real import); V3 fixes subtitle tasks but regresses some 9:16 tasks (regression rate > 0), visible in Benchmarks and Improvements |

## Real agent and model judges

- Real video agent: start the sibling [万镜 Agent](https://github.com/leochen0109/wanjing-agent-local) (`../start.bat`,
  port 8765). Its status shows in the sidebar; tick "REAL" in the Playground or use the run buttons on a task. Real runs
  call paid DashScope APIs and take minutes; they are labelled REAL and stored with their full transcript, tool calls,
  scene images, clips, audio and the final film.
- Import an existing 万镜 project: `POST /api/executions/import-wanjing` (no body: newest finished project next to this
  folder). `backend.seed` imports finished projects automatically.
- Qwen parser and Qwen3-VL judge: set `DASHSCOPE_API_KEY` (or let LDPS reuse the key saved by 万镜 Agent). Without a key,
  or with `LDPS_OFFLINE=1`, everything runs on the rule parser, the rule judge and the heuristic judge for mock output.
  Real executions without a VLM get N/A on visual criteria and are routed to human review (insufficient evidence).

## How scoring works (scoring-v1)

- Each criterion scores 0 to 1 or N/A. Hard criteria are checked by rules on the actual file: duration within
  max(0.5 s, 5 %) (15 % when the request says "about"), aspect ratio within 2 %, first frame decodes, short side ≥
  resolution, subtitle track or SRT, audio track. Soft criteria use the VLM judge (real runs) or the heuristic judge
  (mock runs, reads the mock manifest, labelled).
- Weighted score = Σ weight × score over non-N/A criteria. Success = execution succeeded, every hard criterion passes,
  and weighted score ≥ 0.70. If more than 30 % of the weight is N/A the verdict is "needs review".
- Review routing (review-policy-v1): low confidence (< 0.7), judge conflict (Δ ≥ 0.5), samples entering the hidden test
  set, unknown failures, insufficient evidence, and a deterministic 10 % spot check.
- Splits (split-v1): requirement families plus near-duplicates (character 3-gram Jaccard ≥ 0.6) are grouped and hashed
  into dev 60 % / val 20 % / hidden 20 %, so near-duplicates never straddle splits. Hidden tasks are masked everywhere
  except benchmarks and never reused by the Playground.

Every annotation stores the rubric version, judge bundle and scoring version; every benchmark run stores the dataset
version, rubric, judges and scoring version, and reuses cached executions, so re-running it gives identical numbers.

## Project layout

```
spec.md                  the specification (v1.1)
start.bat / start.sh     one-command start
backend/
  main.py                FastAPI app, serves web/ and /api
  api/routes.py          REST API (spec §5.10), OpenAPI at /docs
  core/                  config, db (SQLAlchemy 2), ids, versions, media (ffmpeg)
  models.py              all entities (spec §5.3–5.4)
  services/              requirement, taxonomy, decomposition, rubric, execution, annotation,
                         dataset, benchmark, analysis, playground, llm
  adapters/              mock_agent (V1/V2/V3), wanjing (real agent over HTTP)
  evaluation/            judges (rule / heuristic / VLM), scoring (pure functions)
  seed.py                sample data and preset benchmarks
frontend/                Next.js 16 + React 19 + TypeScript + Tailwind 4 + ECharts (static export → web/)
web/                     prebuilt UI
tests/                   unit / integration / e2e (Playwright)
docs/                    architecture, data model, workflow, demo script
data/                    SQLite DB and artifacts (created at runtime, git-ignored)
```

## Tests

```bash
pip install -r requirements-dev.txt && python -m playwright install chromium
python -m pytest            # 38 tests: unit, API integration, and a browser test of every page
```

The suite runs offline on a temporary data directory. The e2e test is skipped when `web/` is not built or no browser is
installed.

## Configuration

See [`.env.example`](.env.example). PostgreSQL: set `DATABASE_URL=postgresql+psycopg://…` and
`pip install "psycopg[binary]"`, or use `docker compose up --build` (after building the UI).

## Limits

- The heuristic judge for mock output reads the mock's own manifest; it demonstrates the pipeline but is not a visual
  judge. Visual criteria on real videos need the Qwen3-VL judge (DashScope key) or a human reviewer.
- Mock tasks such as trim / export / understanding are simulated as rendered clips; only the real agent produces real
  edits.
- The PostgreSQL path is wired (SQLAlchemy + docker-compose) but the automated tests run on SQLite.
