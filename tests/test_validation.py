"""Validation tests for rejected plans."""

from __future__ import annotations

from src.models import Plan
from src.validation import PlanRejected, validate, validate_or_raise

from conftest import make_step  # type: ignore[import-not-found]


def test_cycle_rejected() -> None:
    plan = Plan(
        steps=[
            make_step("s1", depends_on=["s2"]),
            make_step("s2", depends_on=["s3"]),
            make_step("s3", depends_on=["s1"]),
        ]
    )
    errors = validate(plan)
    cycle = [error for error in errors if error["error"] == "cycle_detected"]
    assert len(cycle) == 1
    assert cycle[0]["path"] == ["s1", "s2", "s3", "s1"]
    assert cycle[0]["step_id"] == "s1"
    try:
        validate_or_raise(plan)
    except PlanRejected as exc:
        assert exc.errors[0]["error"] == "cycle_detected"
    else:
        raise AssertionError("PlanRejected was not raised")


def test_missing_dependency_rejected() -> None:
    plan = Plan(steps=[make_step("s1", depends_on=["ghost"])])
    errors = validate(plan)
    missing = [error for error in errors if error["error"] == "missing_dependency"]
    assert len(missing) == 1
    assert missing[0]["missing"] == ["ghost"]
    assert missing[0]["step_id"] == "s1"
    try:
        validate_or_raise(plan)
    except PlanRejected as exc:
        assert exc.errors[0]["error"] == "missing_dependency"
    else:
        raise AssertionError("PlanRejected was not raised")
