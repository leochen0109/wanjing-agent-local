# Workflow

## 1. Requirement → task (Module 1–3)

1. A requirement arrives (Requirements page, Playground, or import from 万镜 Agent). Source is recorded.
2. `requirement.parse`: rule parser (lexicons for subject, setting, time, action, style; regexes for duration,
   aspect ratio, resolution, subtitles, narration, music, operation), optionally refined by Qwen when a key is set.
   Missing info and ambiguities are recorded, not guessed.
3. `generate_tasks`: main task + template variants (aspect 9:16, 5 s, anime) + edge cases (0.5 s, aspect conflict),
   deduplicated by fingerprint, all in one `group_key`.
4. `taxonomy.classify` → node + difficulty; `decomposition.decompose` → subtasks; `rubric.generate` → weighted criteria
   from rubric-template-v1.

## 2. Execution (Module 4)

`execution.execute(task, agent_version)` creates the Execution, calls the adapter, stores events, tool calls and
artifacts (with probe data and sha256). Mock agents render real MP4 files watermarked "MOCK · Vx". The real adapter
drives 万镜 Agent over HTTP (create project → chat → poll → download final film) and records its transcript.

## 3. Evaluation and review (Module 5)

`annotation.evaluate`: rule judge on the file + heuristic judge (mock) or VLM judge (real) → `scoring.merge` →
`scoring.score` → `classify_failure` → `review_reasons`. A ReviewItem is opened when any reason applies. Reviewers
confirm, override per criterion or reject the sample; the human verdict becomes final.

## 4. Datasets and benchmarks (Module 6–7)

Create a dataset version from tasks → automatic split by leakage group → checks (leaks, duplicates, distribution)
→ publish (immutable) → freeze (approver; enough hidden samples, each with a human-reviewed reference run). A benchmark runs one agent version over the chosen splits, reusing
cached executions, scoring against each sample's pinned rubric, and computes success rate, hard-pass rate, quality,
latency, cost, retry rate, per-category and per-difficulty success, failure categories, and regression vs a baseline.

## 5. Improvement loop (Module 8)

From a benchmark run, "Suggest improvements" creates proposals per failure category (template, or Qwen when
available) with evidence executions. Accept → implement in the agent → run the benchmark for the new version →
verify: the record stores before/after success and quality, improved and regressed categories and regressed tasks.

## Statuses

| Object | Statuses |
|---|---|
| Requirement | draft → confirmed → published (or published at once) |
| Task | draft → published or rejected |
| Execution | pending → running → succeeded / failed / timeout / cancelled; needs_review while the judges have no verdict |
| Annotation verdict | pass / fail / needs_review |
| ReviewItem | open → done |
| Rubric | draft → approved |
| DatasetVersion | draft → published → frozen (unfreeze needs an approver) |
| BenchmarkRun | pending → running → done / failed / cancelled |
| ImprovementRecord | proposed → accepted → implemented → verified, or rejected |
