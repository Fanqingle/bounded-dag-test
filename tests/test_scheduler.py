"""Scheduler tests driven by injected clocks and scripted randomness."""

from __future__ import annotations

import asyncio

import pytest

from src.models import RunRequest, ToolConfig
from src.scheduler import run

from conftest import (  # type: ignore[import-not-found]
    GatedClock,
    ScriptedRandom,
    last_tools,
    make_plan,
    make_step,
    wait_until,
)


def _events(result, type_name: str) -> list[dict]:
    return [event for event in result.event_log.events if event["type"] == type_name]


def test_dependency_order() -> None:
    async def scenario() -> None:
        clock = GatedClock()
        plan = make_plan(
            [
                make_step("s1", "search", args={"q": "A"}),
                make_step("s2", "summarize", depends_on=["s1"]),
            ]
        )
        result = await run(RunRequest(plan=plan, n=2), clock=clock, rng=ScriptedRandom())
        assert result.status == "SUCCEEDED"
        s1_done = _events(result, "step_succeeded")[0]["seq"]
        s2_start = _events(result, "step_started")[1]["seq"]
        assert s1_done < s2_start
        assert last_tools().probe.peak <= 2

    asyncio.run(scenario())


@pytest.mark.parametrize("n", [1, 2, 3])
def test_concurrency_bound(n: int) -> None:
    async def scenario() -> None:
        gate_at = set(range(1, n + 1))
        clock = GatedClock(gate_at=gate_at)
        plan = make_plan([make_step(f"s{i}", "search") for i in range(5)])
        task = asyncio.create_task(
            run(RunRequest(plan=plan, n=n), clock=clock, rng=ScriptedRandom())
        )
        await wait_until(lambda: len(clock.waiting) == n)
        assert last_tools().probe.current == n
        assert last_tools().probe.peak == n
        clock.release()
        result = await task
        assert result.status == "SUCCEEDED"
        assert last_tools().probe.peak <= n

    asyncio.run(scenario())


def test_retry_budget() -> None:
    async def scenario() -> None:
        clock = GatedClock(gate_at={2})
        rng = ScriptedRandom(random_values=[0.0, 0.9], ints=[10])
        plan = make_plan(
            [
                make_step(
                    "s1",
                    "search",
                    max_attempts=2,
                )
            ]
        )
        task = asyncio.create_task(
            run(
                RunRequest(plan=plan, n=1, tools={"search": ToolConfig(failure_rate=0.5)}),
                clock=clock,
                rng=rng,
            )
        )
        await wait_until(lambda: 2 in clock.waiting)
        assert last_tools().probe.current == 0
        clock.release()
        result = await task
        assert result.states["s1"].attempts == 2
        assert len(_events(result, "step_retry_scheduled")) == 1
        assert result.status == "SUCCEEDED"

    asyncio.run(scenario())


def test_cancel_stops_new_steps() -> None:
    async def scenario() -> None:
        clock = GatedClock(gate_at={1})
        cancel_event = asyncio.Event()
        plan = make_plan(
            [
                make_step("s1", "search", args={"q": "A"}),
                make_step("s2", "summarize", depends_on=["s1"]),
            ]
        )
        task = asyncio.create_task(
            run(RunRequest(plan=plan, n=1), clock=clock, cancel_event=cancel_event)
        )
        await wait_until(lambda: 1 in clock.waiting)
        cancel_event.set()
        clock.release()
        result = await task
        assert result.status == "CANCELLED"
        assert result.states["s1"].state == "CANCELLED"
        assert result.states["s2"].state == "CANCELLED"
        assert len(_events(result, "step_started")) == 1

    asyncio.run(scenario())


def test_backoff_releases_slot() -> None:
    async def scenario() -> None:
        clock = GatedClock(gate_at={2})
        rng = ScriptedRandom(random_values=[0.0, 0.9], ints=[50])
        plan = make_plan([make_step("s1", "search", max_attempts=2)])
        task = asyncio.create_task(
            run(
                RunRequest(plan=plan, n=1, tools={"search": ToolConfig(failure_rate=0.5)}),
                clock=clock,
                rng=rng,
            )
        )
        await wait_until(lambda: 2 in clock.waiting)
        assert last_tools().probe.current == 0
        assert clock.sleep_calls[1] == 50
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
