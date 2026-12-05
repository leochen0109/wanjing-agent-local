# Data model

All tables share `id` (prefixed, e.g. `task_…`), `created_at`, `updated_at`. JSON columns hold structured
payloads. Source: `backend/models.py`.

| Entity | Key fields | Notes |
|---|---|---|
| Requirement | text, language, source/origin (real, expert, synthetic), intent, scenario, parsed, missing_info, ambiguities, parser_version, provenance | Raw input. status draft → confirmed → published; editable only while draft. |
| TaxonomyNode | parent_id, name, level (1 category, 2 subcategory), capabilities, keywords, taxonomy_version | tax-v1: 4 categories, 10 subcategories. |
| Task | requirement_id, title, prompt, taxonomy_node_id, parent/subcategory, difficulty, scenario, input_requirements.parsed, expected_deliverables, constraints, source/origin, generation_method (manual, llm, template_variant, edge_case), fingerprint, group_key, status | The unit of evaluation. `group_key` = requirement family for split leakage control. |
| Subtask | task_id, order, aspect, check_type (rule, vlm), description, expected | decomp-v1. |
| Rubric | task_id, version, status (draft, approved), generator, approved_by, note | Edits create version n+1. |
| RubricCriterion | rubric_id, code, dimension, description, expected, verification (rule:…, vlm:…), weight (normalised to 100), threshold, evidence_required, type (hard, soft) | |
| Agent / AgentVersion | key (e.g. `mock-video-agent@2.0`), label (V1, V2, V3, REAL), kind (mock, real), profile, released_at | |
| Execution | task_id, agent_version_id, mode/origin (mock, real), status, input, config, config_hash, cache_key, latency_s, est_cost_usd, retry_count, error, output (manifest or agent output), context (playground, benchmark, manual, import) | |
| ExecutionEvent | execution_id, seq, stage, kind (step, error, output…), message, data | Trajectory. |
| ToolCall | execution_id, seq, name, args, result, status, latency_s | |
| Artifact | execution_id, kind (video, image, audio, subtitle, json, text), label, path, bytes, sha256, duration_s, width, height, has_audio, origin, meta | Files under `data/artifacts` (or the 万镜 project folder for imports). |
| Annotation | execution_id, rubric_id, judge, judge_version, scoring_version, results[], weighted_score, hard_pass, success, verdict, failure_category, failure_reason, confidence, review_reasons | AI evaluation; never overwritten. |
| ReviewItem | execution_id, annotation_id, reasons, priority, status (open, done) | Review queue. |
| HumanReview | execution_id, annotation_id, reviewer, decision (confirm, override, reject_sample), overrides[{code, from, to}], final_success, final_score, final_failure_category, notes | Final verdict = latest human review, else latest annotation. |
| Dataset / DatasetVersion | name, purpose / version, status (draft, published, frozen), split_policy, rubric_version, changelog, sample_count, checks, frozen_by | Published versions are immutable. |
| DatasetSample | version_id, task_id, split (dev, val, hidden), sample_type (success, failure, regression, edge, difficult, unlabelled), reference_execution_id, rubric_id | Pins the rubric used for scoring. |
| BenchmarkRun | dataset_version_id, agent_version_id, rubric_version, judge_version, scoring_version, splits, config, status, progress, metrics, baseline_run_id | |
| EvaluationResult | benchmark_run_id, task_id, execution_id, split, success, weighted_score, hard_pass, failure_category, latency_s, cost_usd, retry_count | One row per sample per run. |
| ImprovementRecord | title, problem, evidence, proposal, proposed_by, status (proposed, accepted, implemented, verified, rejected), before/after agent version and run, outcome | |
| AccessLog | actor, action (hidden_open), execution_id, task_id | Who opened a hidden sample. |
| PipelineRun | text, agent_versions, status, stages[8], requirement_id, task_id, rubric_id, execution_ids, report | Playground runs. |

## Lineage (spec §9.2)

```
Requirement ─┬─ Task ─┬─ Subtask
             │        ├─ Rubric v1..n ── RubricCriterion
             │        └─ Execution ─┬─ ExecutionEvent / ToolCall / Artifact
             │                      ├─ Annotation (rubric_id, judges, scoring_version)
             │                      └─ HumanReview
DatasetVersion ── DatasetSample (task_id, split, rubric_id)
BenchmarkRun (dataset version, agent version, versions) ── EvaluationResult (execution_id)
ImprovementRecord (before_run_id → after_run_id)
```
