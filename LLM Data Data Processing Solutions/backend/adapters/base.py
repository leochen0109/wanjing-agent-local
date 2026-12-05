"""Unified Agent Adapter interface (spec §5.7)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


@dataclass
class ExecutionResult:
    status: str                                  # succeeded / failed / timeout / cancelled
    events: list[dict] = field(default_factory=list)       # {stage, kind, message, data}
    tool_calls: list[dict] = field(default_factory=list)   # {name, args, result, status, latency_s}
    artifacts: list[dict] = field(default_factory=list)    # {kind, label, path, meta}
    output: dict = field(default_factory=dict)
    error: dict = field(default_factory=dict)
    latency_s: float = 0.0
    est_cost_usd: float = 0.0
    retry_count: int = 0


Emit = Callable[[str, str, str, dict], None]   # (stage, kind, message, data)


class AgentAdapter:
    key: str = ""
    mode: str = "mock"

    def health(self) -> dict:
        return {"ok": True}

    def run(self, task: dict, config: dict, workdir, emit: Emit) -> ExecutionResult:  # pragma: no cover
        raise NotImplementedError
