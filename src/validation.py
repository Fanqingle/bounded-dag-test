"""Structural validation that returns stable, ordered error records."""

from __future__ import annotations

import re
from collections import Counter

from .models import ALLOWED_TOOLS, Plan, StepSpec

_QUORUM = re.compile(r"^quorum:(\d+)$")


class PlanRejected(ValueError):
    """The plan failed structural validation."""

    def __init__(self, errors: list[dict]) -> None:
        super().__init__("plan_rejected")
        self.errors = errors


def _quorum_k(policy: str) -> int | None:
    match = _QUORUM.fullmatch(policy)
    return int(match.group(1)) if match else None


def _duplicate_errors(steps: list[StepSpec]) -> list[dict]:
    counts = Counter(step.id for step in steps)
    return [
        {"error": "duplicate_step_id", "step_id": step_id, "count": count}
        for step_id, count in sorted(counts.items())
        if count > 1
    ]


def _self_errors(steps: list[StepSpec]) -> list[dict]:
    return [
        {"error": "self_dependency", "step_id": step.id, "dependency": step.id}
        for step in steps
        if step.id in step.depends_on
    ]


def _missing_errors(steps: list[StepSpec]) -> list[dict]:
    known = {step.id for step in steps}
    errors: list[dict] = []
    for step in steps:
        missing = sorted(set(step.depends_on) - known)
        if missing:
            errors.append(
                {"error": "missing_dependency", "step_id": step.id, "missing": missing}
            )
    return errors


def _tool_errors(steps: list[StepSpec]) -> list[dict]:
    return [
        {"error": "unknown_tool", "step_id": step.id, "tool": step.tool}
        for step in steps
        if step.tool not in ALLOWED_TOOLS
    ]


def _quorum_errors(steps: list[StepSpec]) -> list[dict]:
    errors: list[dict] = []
    for step in steps:
        k = _quorum_k(step.deps_policy)
        if k is None:
            continue
        count = len(set(step.depends_on))
        if not 1 <= k <= count:
            errors.append(
                {
                    "error": "invalid_quorum",
                    "step_id": step.id,
                    "k": k,
                    "dependency_count": count,
                }
            )
    return errors


def _cycle_errors(steps: list[StepSpec]) -> list[dict]:
    known = {step.id for step in steps}
    graph = {step.id: [] for step in steps}
    for step in steps:
        for dep in step.depends_on:
            if dep in known and dep != step.id:
                graph[step.id].append(dep)
    for deps in graph.values():
        deps.sort()

    state: dict[str, int] = {}
    stack: list[str] = []
    cycles: list[list[str]] = []

    def visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for dep in graph[node]:
            if state.get(dep, 0) == 0:
                visit(dep)
            elif state.get(dep) == 1:
                cycle = stack[stack.index(dep) :]
                smallest = min(cycle)
                pivot = cycle.index(smallest)
                path = cycle[pivot:] + cycle[:pivot] + [smallest]
                cycles.append(path)
        stack.pop()
        state[node] = 2

    for step_id in sorted(graph):
        if state.get(step_id, 0) == 0:
            visit(step_id)

    if not cycles:
        return []
    path = min(cycles, key=lambda item: (item[0], len(item), item))
    return [{"error": "cycle_detected", "step_id": path[0], "path": path}]


def validate(plan: Plan) -> list[dict]:
    """Return all structural errors in the fixed order defined by the spec."""
    steps = plan.steps
    errors: list[dict] = []
    errors.extend(_duplicate_errors(steps))
    errors.extend(_self_errors(steps))
    errors.extend(_missing_errors(steps))
    errors.extend(_tool_errors(steps))
    errors.extend(_quorum_errors(steps))
    errors.extend(_cycle_errors(steps))
    return errors


def validate_or_raise(plan: Plan) -> None:
    errors = validate(plan)
    if errors:
        raise PlanRejected(errors)
