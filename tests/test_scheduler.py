"""Scheduler tests driven by injected clocks and scripted randomness."""

from __future__ import annotations

import asyncio

import pytest

from src.models import RunRequest, ToolConfig
from src.scheduler import run

from conftest import (  # type: ignore[import-not-found]
    BarrierClock,
    DeterministicRng,
    FakeClock,
    GatedClock,
    ScriptedRandom,
    TrackingEventLog,
    last_log,
    last_tools,
    make_plan,
    make_step,
    wait_until,
)


def _events(result, type_name: str) -> list[dict]:
    return [event for event in result.event_log.events if event["type"] == type_name]


def _starts(log) -> list[dict]:
    return [event for event in log.events if event["type"] == "step_started"]


def test_dependency_order() -> None:
    async def scenario() -> None:
        clock = GatedClock(gate_at={1, 2, 3})
        plan = make_plan(
            [
                make_step("s1", "search", args={"q": "A"}),
                make_step("s2", "search", args={"q": "B"}),
                make_step("s3", "search", args={"q": "C"}),
                make_step(
                    "sum", "summarize", depends_on=["s1", "s2", "s3"],
                    deps_policy="any",
                ),
                make_step("img", "generate_image", depends_on=["sum"]),
            ]
        )
        task = asyncio.create_task(
            run(RunRequest(plan=plan, n=3), clock=clock, rng=ScriptedRandom())
        )
        await wait_until(lambda: len(clock.waiting) == 3)
        clock.release()
        result = await task
        starts = {event["step_id"]: event["seq"] for event in _events(result, "step_started")}
        assert starts["sum"] > max(starts["s1"], starts["s2"], starts["s3"])
        assert starts["img"] > starts["sum"]

    asyncio.run(scenario())


@pytest.mark.parametrize("n", [1, 2, 3])
def test_concurrency_bound(n: int) -> None:
    async def scenario_a() -> None:
        clock = FakeClock()
        plan = make_plan([make_step(f"s{i}", "search") for i in range(n * 4)])
        result = await run(
            RunRequest(plan=plan, n=n), clock=clock, rng=ScriptedRandom()
        )
        assert result.status == "SUCCEEDED"
        assert last_tools().probe.peak <= n

    async def scenario_b() -> None:
        clock = BarrierClock(n)
        plan = make_plan([make_step(f"s{i}", "search") for i in range(n * 4)])
        task = asyncio.create_task(
            run(RunRequest(plan=plan, n=n), clock=clock, rng=ScriptedRandom())
        )
        await wait_until(lambda: len(clock.waiting) == n)
        assert last_tools().probe.peak == n
        clock.release()
        result = await task
        assert result.status == "SUCCEEDED"
        assert last_tools().probe.peak <= n

    asyncio.run(scenario_a())
    asyncio.run(scenario_b())


def test_retry_budget() -> None:
    async def scenario() -> None:
        clock = GatedClock(gate_at={2})
        rng = DeterministicRng(random_values=[0.0, 0.9])
        plan = make_plan([make_step("s1", "search", max_attempts=2)])
        task = asyncio.create_task(
            run(
                RunRequest(
                    plan=plan, n=1,
                    tools={"search": ToolConfig(failure_rate=0.5)},
                    time_scale=1.0,
                ),
                clock=clock,
                rng=rng,
            )
        )
        await wait_until(lambda: 2 in clock.waiting)
        assert clock.sleep_calls[1] == 50
        clock.release()
        result = await task
        assert result.states["s1"].attempts == 2
        assert len(_events(result, "step_retry_scheduled")) == 1
        assert result.status == "SUCCEEDED"

    asyncio.run(scenario())


def test_cancel_stops_new_starts() -> None:
    async def scenario() -> None:
        clock = GatedClock(gate_at={1, 2})
        cancel_event = asyncio.Event()
        plan = make_plan(
            [
                make_step("s1", "search", args={"q": "A"}),
                make_step("s2", "search", args={"q": "B"}),
                make_step("s3", "search", depends_on=["s1"], args={"q": "C"}),
            ]
        )
        before = len(TrackingEventLog.instances)
        task = asyncio.create_task(
            run(
                RunRequest(plan=plan, n=2),
                clock=clock,
                cancel_event=cancel_event,
                rng=ScriptedRandom(),
            )
        )
        await wait_until(lambda: len(TrackingEventLog.instances) > before, limit=200)
        log = last_log()
        await wait_until(
            lambda: len(_starts(log)) == 2 and len(clock.waiting) == 2, limit=200
        )
        cancel_seq = log.last_seq
        cancel_event.set()
        clock.release()
        result = await task
        assert result.status == "CANCELLED"
        assert all(event["seq"] <= cancel_seq for event in _starts(log))
        assert result.states["s3"].state == "CANCELLED"

    asyncio.run(scenario())


def test_backoff_releases_slot() -> None:
    async def scenario() -> None:
        clock = GatedClock(gate_at={2})
        rng = DeterministicRng(random_values=[0.0, 0.9])
        plan = make_plan([make_step("s1", "search", max_attempts=2)])
        before = len(TrackingEventLog.instances)
        task = asyncio.create_task(
            run(
                RunRequest(
                    plan=plan, n=1,
                    tools={"search": ToolConfig(failure_rate=0.5)},
                    time_scale=1.0,
                ),
                clock=clock,
                rng=rng,
            )
        )
        await wait_until(lambda: len(TrackingEventLog.instances) > before)
        log = last_log()
        await wait_until(lambda: 2 in clock.waiting)
        assert last_tools().probe.current == 0
        retry = [e for e in log.events if e["type"] == "step_retry_scheduled"][0]
        assert retry["payload"]["retry_after_ms"] == 50
        assert retry["payload"]["retry_after_ms"] > 0
        cap = min(1000, 100 * 2 ** (retry["payload"]["attempt"] - 1))
        assert rng.randint(0, cap) <= cap
        clock.release()
        result = await task
        assert result.status == "SUCCEEDED"
        assert last_tools().probe.peak == 1

    asyncio.run(scenario())


def test_skip_propagation() -> None:
    async def scenario() -> None:
        clock = GatedClock()
        plan = make_plan(
            [
                make_step("s1", "search", required=False, max_attempts=1),
                make_step("s2", "search", depends_on=["s1"], required=False, max_attempts=1),
                make_step("s3", "search", depends_on=["s2"], required=False, max_attempts=1),
            ]
        )
        result = await run(
            RunRequest(plan=plan, n=3, tools={"search": ToolConfig(failure_rate=1.0)}),
            clock=clock,
            rng=ScriptedRandom(random_values=[0.0, 0.0, 0.0]),
        )
        assert result.states["s1"].state == "FAILED"
        assert result.states["s2"].state == "SKIPPED"
        assert result.states["s3"].state == "SKIPPED"
        assert len(_events(result, "step_skipped")) == 2
        assert result.status == "PARTIAL"

    asyncio.run(scenario())


def test_timeout_retry() -> None:
    """Locks: timeout is a numeric latency_ms > timeout_ms check, clock-independent."""
    async def scenario() -> None:
        clock = FakeClock()
        plan = make_plan([make_step("s1", "search", timeout_ms=50, max_attempts=2)])
        result = await run(
            RunRequest(
                plan=plan, n=1,
                tools={"search": ToolConfig(latency_ms=100, failure_rate=0.0)},
                time_scale=1.0,
            ),
            clock=clock,
            rng=ScriptedRandom(ints=[0]),
        )
        assert len(_events(result, "step_retry_scheduled")) == 1
        failed = _events(result, "step_failed")
        assert len(failed) == 1
        assert failed[0]["payload"]["attempts"] == 2
        assert "tool_timeout" in failed[0]["payload"]["error"]

    asyncio.run(scenario())


def test_queue_event_present() -> None:
    async def scenario() -> None:
        clock = FakeClock()
        plan = make_plan(
            [
                make_step("s1", "search"),
                make_step("s2", "summarize", depends_on=["s1"]),
            ]
        )
        result = await run(RunRequest(plan=plan, n=2), clock=clock, rng=ScriptedRandom())
        for step_id in ("s1", "s2"):
            queued = [e["seq"] for e in _events(result, "step_queued") if e["step_id"] == step_id]
            started = [e["seq"] for e in _events(result, "step_started") if e["step_id"] == step_id]
            assert queued and started and queued[0] < started[0]

    asyncio.run(scenario())


def test_snapshot_roundtrip() -> None:
    async def scenario() -> None:
        clock = FakeClock()
        plan = make_plan([make_step("s1", "search")])
        result = await run(RunRequest(plan=plan, n=1), clock=clock, rng=ScriptedRandom())
        snapshot = result.snapshot()
        assert snapshot["run_id"] == result.run_id
        assert snapshot["status"] == "SUCCEEDED"
        assert snapshot["n"] == 1
        assert snapshot["final_text"] is None
        assert snapshot["last_seq"] == result.event_log.last_seq
        assert snapshot["steps"] == [{"id": "s1", "state": "SUCCEEDED", "attempts": 1}]
        assert "next_attempt_at" in result.snapshot(include_next_attempt_at=True)["steps"][0]

    asyncio.run(scenario())


def test_partial_text() -> None:
    async def scenario() -> None:
        clock = FakeClock()
        plan = make_plan(
            [
                make_step("s1", "search", args={"q": "A"}),
                make_step("s2", "search", args={"q": "B"}),
                make_step(
                    "s3", "summarize", depends_on=["s1", "s2"],
                    args={"q": "C"}, required=False, max_attempts=1,
                ),
            ]
        )
        result = await run(
            RunRequest(
                plan=plan, n=3,
                tools={
                    "search": ToolConfig(failure_rate=0.0),
                    "summarize": ToolConfig(failure_rate=1.0),
                },
            ),
            clock=clock,
            rng=ScriptedRandom(random_values=[1.0, 1.0, 0.0]),
        )
        assert result.status == "PARTIAL"
        assert result.final_text is not None
        assert "C" in result.final_text
        assert "A、B" in result.final_text
        assert "，" in result.final_text

    asyncio.run(scenario())
