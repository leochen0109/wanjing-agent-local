"""Entities from spec §5.4. Portable types only (SQLite default, PostgreSQL via DATABASE_URL).
Raw execution data, AI annotations and human reviews live in separate tables and are never
rewritten by later stages."""
from __future__ import annotations

import time

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .core.db import Base


def _now() -> float:
    return time.time()


class Entity:
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    created_at: Mapped[float] = mapped_column(Float, default=_now)
    updated_at: Mapped[float] = mapped_column(Float, default=_now, onupdate=_now)

    def to_dict(self) -> dict:
        return {c.name: getattr(self, c.name) for c in self.__table__.columns}  # type: ignore[attr-defined]


class Requirement(Entity, Base):
    __tablename__ = "requirements"
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(8), default="en")
    source: Mapped[str] = mapped_column(String(16), default="expert")     # real/expert/synthetic/edge_case
    origin: Mapped[str] = mapped_column(String(16), default="expert")
    intent: Mapped[str] = mapped_column(Text, default="")
    scenario: Mapped[str] = mapped_column(String(80), default="")
    parsed: Mapped[dict] = mapped_column(JSON, default=dict)
    missing_info: Mapped[list] = mapped_column(JSON, default=list)
    ambiguities: Mapped[list] = mapped_column(JSON, default=list)
    parser: Mapped[str] = mapped_column(String(16), default="rule")
    parser_version: Mapped[str] = mapped_column(String(40), default="")
    provenance: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="published")


class TaxonomyNode(Entity, Base):
    __tablename__ = "taxonomy_nodes"
    parent_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    name: Mapped[str] = mapped_column(String(80))
    level: Mapped[int] = mapped_column(Integer, default=1)
    capabilities: Mapped[list] = mapped_column(JSON, default=list)
    keywords: Mapped[list] = mapped_column(JSON, default=list)
    description: Mapped[str] = mapped_column(Text, default="")
    taxonomy_version: Mapped[str] = mapped_column(String(16), default="tax-v1")


class Task(Entity, Base):
    __tablename__ = "tasks"
    requirement_id: Mapped[str] = mapped_column(ForeignKey("requirements.id"))
    title: Mapped[str] = mapped_column(String(200))
    prompt: Mapped[str] = mapped_column(Text)                     # what the agent is asked to do
    taxonomy_node_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    parent_category: Mapped[str] = mapped_column(String(60), default="")
    subcategory: Mapped[str] = mapped_column(String(60), default="")
    taxonomy_version: Mapped[str] = mapped_column(String(16), default="tax-v1")
    scenario: Mapped[str] = mapped_column(String(80), default="")
    required_capabilities: Mapped[list] = mapped_column(JSON, default=list)
    difficulty: Mapped[str] = mapped_column(String(10), default="medium")
    input_requirements: Mapped[dict] = mapped_column(JSON, default=dict)
    expected_deliverables: Mapped[dict] = mapped_column(JSON, default=dict)
    constraints: Mapped[dict] = mapped_column(JSON, default=dict)
    dependencies: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(16), default="expert")
    origin: Mapped[str] = mapped_column(String(16), default="expert")
    generation_method: Mapped[str] = mapped_column(String(24), default="manual")
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    group_key: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="published")


class Subtask(Entity, Base):
    __tablename__ = "subtasks"
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    order: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    aspect: Mapped[str] = mapped_column(String(24))
    check_type: Mapped[str] = mapped_column(String(8))
    expected: Mapped[str] = mapped_column(Text, default="")


class Rubric(Entity, Base):
    __tablename__ = "rubrics"
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(12), default="approved")
    generator: Mapped[str] = mapped_column(String(32), default="rubric-template-v1")
    approved_by: Mapped[str] = mapped_column(String(60), default="")
    total_weight: Mapped[float] = mapped_column(Float, default=100.0)
    note: Mapped[str] = mapped_column(Text, default="")


class RubricCriterion(Entity, Base):
    __tablename__ = "rubric_criteria"
    rubric_id: Mapped[str] = mapped_column(ForeignKey("rubrics.id"), index=True)
    code: Mapped[str] = mapped_column(String(8))
    dimension: Mapped[str] = mapped_column(String(24))
    description: Mapped[str] = mapped_column(Text)
    expected: Mapped[str] = mapped_column(Text, default="")
    verification: Mapped[str] = mapped_column(String(32))
    weight: Mapped[float] = mapped_column(Float)
    threshold: Mapped[float] = mapped_column(Float, default=0.6)
    evidence_required: Mapped[str] = mapped_column(Text, default="")
    type: Mapped[str] = mapped_column(String(8))              # hard / soft


class Agent(Entity, Base):
    __tablename__ = "agents"
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(8))              # mock / real
    description: Mapped[str] = mapped_column(Text, default="")


class AgentVersion(Entity, Base):
    __tablename__ = "agent_versions"
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"))
    key: Mapped[str] = mapped_column(String(60), unique=True)   # e.g. mock-video-agent@2.0
    label: Mapped[str] = mapped_column(String(40))              # V1 / V2 / V3 / REAL
    version: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(8))
    profile: Mapped[dict] = mapped_column(JSON, default=dict)
    description: Mapped[str] = mapped_column(Text, default="")
    released_at: Mapped[float] = mapped_column(Float, default=_now)


class Execution(Entity, Base):
    __tablename__ = "executions"
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    agent_version_id: Mapped[str] = mapped_column(ForeignKey("agent_versions.id"), index=True)
    mode: Mapped[str] = mapped_column(String(8))                # mock / real
    origin: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    input: Mapped[dict] = mapped_column(JSON, default=dict)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    config_hash: Mapped[str] = mapped_column(String(64), default="")
    cache_key: Mapped[str] = mapped_column(String(64), index=True, default="")
    started_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    latency_s: Mapped[float] = mapped_column(Float, default=0.0)
    est_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[dict] = mapped_column(JSON, default=dict)
    output: Mapped[dict] = mapped_column(JSON, default=dict)
    context: Mapped[str] = mapped_column(String(24), default="playground")   # playground / benchmark / import


class ExecutionEvent(Entity, Base):
    __tablename__ = "execution_events"
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    ts: Mapped[float] = mapped_column(Float, default=_now)
    stage: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(12))               # step / log / error / output
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class ToolCall(Entity, Base):
    __tablename__ = "tool_calls"
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(60))
    args: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12))
    latency_s: Mapped[float] = mapped_column(Float, default=0.0)


class Artifact(Entity, Base):
    __tablename__ = "artifacts"
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    label: Mapped[str] = mapped_column(String(120), default="")
    path: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    has_audio: Mapped[bool] = mapped_column(Boolean, default=False)
    origin: Mapped[str] = mapped_column(String(16), default="mock")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)


class Annotation(Entity, Base):
    __tablename__ = "annotations"
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.id"), index=True)
    rubric_id: Mapped[str] = mapped_column(ForeignKey("rubrics.id"))
    judge: Mapped[str] = mapped_column(String(40))              # e.g. rule+heuristic
    judge_version: Mapped[str] = mapped_column(String(200))
    scoring_version: Mapped[str] = mapped_column(String(16), default="scoring-v1")
    results: Mapped[list] = mapped_column(JSON, default=list)
    weighted_score: Mapped[float] = mapped_column(Float, default=0.0)
    hard_pass: Mapped[bool] = mapped_column(Boolean, default=False)
    success: Mapped[bool] = mapped_column(Boolean, default=False)
    verdict: Mapped[str] = mapped_column(String(16), default="fail")   # pass / fail / needs_review
    failure_category: Mapped[str] = mapped_column(String(32), default="")
    failure_reason: Mapped[str] = mapped_column(Text, default="")
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    review_reasons: Mapped[list] = mapped_column(JSON, default=list)


class ReviewItem(Entity, Base):
    __tablename__ = "review_items"
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.id"), index=True)
    annotation_id: Mapped[str] = mapped_column(String(40))
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    priority: Mapped[int] = mapped_column(Integer, default=2)
    status: Mapped[str] = mapped_column(String(8), default="open")


class HumanReview(Entity, Base):
    __tablename__ = "human_reviews"
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.id"), index=True)
    annotation_id: Mapped[str] = mapped_column(String(40))
    reviewer: Mapped[str] = mapped_column(String(60))
    decision: Mapped[str] = mapped_column(String(16))           # confirm / override / reject_sample
    overrides: Mapped[list] = mapped_column(JSON, default=list)
    final_success: Mapped[bool] = mapped_column(Boolean)
    final_score: Mapped[float] = mapped_column(Float)
    final_failure_category: Mapped[str] = mapped_column(String(32), default="")
    notes: Mapped[str] = mapped_column(Text, default="")


class Dataset(Entity, Base):
    __tablename__ = "datasets"
    name: Mapped[str] = mapped_column(String(120))
    purpose: Mapped[str] = mapped_column(Text, default="")


class DatasetVersion(Entity, Base):
    __tablename__ = "dataset_versions"
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="draft")    # draft / published / frozen
    split_policy: Mapped[str] = mapped_column(String(16), default="split-v2")
    rubric_version: Mapped[str] = mapped_column(String(32), default="rubric-template-v1")
    changelog: Mapped[str] = mapped_column(Text, default="")
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
    frozen_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    frozen_by: Mapped[str] = mapped_column(String(60), default="")


class DatasetSample(Entity, Base):
    __tablename__ = "dataset_samples"
    version_id: Mapped[str] = mapped_column(ForeignKey("dataset_versions.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))
    split: Mapped[str] = mapped_column(String(8))
    sample_type: Mapped[str] = mapped_column(String(16), default="unlabelled")
    reference_execution_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rubric_id: Mapped[str | None] = mapped_column(String(40), nullable=True)


class BenchmarkRun(Entity, Base):
    __tablename__ = "benchmark_runs"
    name: Mapped[str] = mapped_column(String(120), default="")
    dataset_version_id: Mapped[str] = mapped_column(ForeignKey("dataset_versions.id"))
    agent_version_id: Mapped[str] = mapped_column(ForeignKey("agent_versions.id"))
    rubric_version: Mapped[str] = mapped_column(String(32))
    judge_version: Mapped[str] = mapped_column(String(200))
    scoring_version: Mapped[str] = mapped_column(String(16), default="scoring-v1")
    splits: Mapped[list] = mapped_column(JSON, default=list)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="pending")
    progress: Mapped[dict] = mapped_column(JSON, default=dict)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    baseline_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    started_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    ended_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class EvaluationResult(Entity, Base):
    __tablename__ = "evaluation_results"
    benchmark_run_id: Mapped[str] = mapped_column(ForeignKey("benchmark_runs.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))
    execution_id: Mapped[str] = mapped_column(ForeignKey("executions.id"))
    split: Mapped[str] = mapped_column(String(8))
    success: Mapped[bool] = mapped_column(Boolean)
    weighted_score: Mapped[float] = mapped_column(Float)
    hard_pass: Mapped[bool] = mapped_column(Boolean)
    failure_category: Mapped[str] = mapped_column(String(32), default="")
    latency_s: Mapped[float] = mapped_column(Float, default=0.0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)


class ImprovementRecord(Entity, Base):
    __tablename__ = "improvements"
    title: Mapped[str] = mapped_column(String(200))
    problem: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    proposal: Mapped[str] = mapped_column(Text)
    proposed_by: Mapped[str] = mapped_column(String(12), default="ai")
    status: Mapped[str] = mapped_column(String(12), default="proposed")
    before_agent_version: Mapped[str] = mapped_column(String(60), default="")
    after_agent_version: Mapped[str] = mapped_column(String(60), default="")
    before_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    after_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    outcome: Mapped[dict] = mapped_column(JSON, default=dict)
    decided_by: Mapped[str] = mapped_column(String(60), default="")


class PipelineRun(Entity, Base):
    __tablename__ = "pipeline_runs"
    text: Mapped[str] = mapped_column(Text)
    agent_versions: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(12), default="running")
    stages: Mapped[list] = mapped_column(JSON, default=list)
    requirement_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rubric_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    execution_ids: Mapped[list] = mapped_column(JSON, default=list)
    report: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")


class AccessLog(Entity, Base):
    """Every time hidden test content is opened or reviewed (spec v2 F3)."""
    __tablename__ = "access_logs"
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(24))             # hidden_open / hidden_review
    execution_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    task_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
