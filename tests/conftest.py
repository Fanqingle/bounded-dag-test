"""Deterministic test fixtures for scheduler verification."""

from __future__ import annotations

import asyncio
import random
import sys
from pathlib import Path
from typing import Any, Callable

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.scheduler as scheduler_module  # noqa: E402
from src.events import Clock, EventLog  # noqa: E402
from src.models import Plan, StepSpec, ToolConfig  # noqa: E402
from src.tools import SimulatedTools  # noqa: E402


class TrackingTools(SimulatedTools):
    """Test-side factory that records the instance created by run()."""

    instances: list[SimulatedTools] = []

    def __init__(self, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self.instances.append(self)


class TrackingEventLog(EventLog):
    """Test-side log that records the instance created by run()."""

    instances: list[EventLog] = []

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.instances.append(self)


scheduler_module.SimulatedTools = TrackingTools  # type: ignore[assignment]
scheduler_module.EventLog = TrackingEventLog  # type: ignore[assignment]


def last_tools() -> SimulatedTools:
    return TrackingTools.instances[-1]


def last_log() -> EventLog:
    return TrackingEventLog.instances[-1]


class FakeClock(Clock):
    """Virtual clock: sleep advances time immediately without real waiting."""

    def __init__(self, start_ms: float = 1000.0) -> None:
        self._now = start_ms
        self.sleep_calls: list[float] = []

    def now(self) -> float:
        return self._now

    async def sleep(self, delay_ms: float) -> None:
        self.sleep_calls.append(delay_ms)
        self._now += delay_ms
        await asyncio.sleep(0)


class GatedClock(FakeClock):
    """Fake clock that blocks selected sleep calls until release()."""

    def __init__(self, gate_at: set[int] | None = None, start_ms: float = 1000.0) -> None:
        super().__init__(start_ms)
        self.gate_at = gate_at or set()
        self._gates: dict[int, asyncio.Event] = {}
        self.waiting: set[int] = set()

    async def sleep(self, delay_ms: float) -> None:
        index = len(self.sleep_calls) + 1
        self.sleep_calls.append(delay_ms)
        if index in self.gate_at:
            gate = asyncio.Event()
            self._gates[index] = gate
            self.waiting.add(index)
            try:
                await gate.wait()
            finally:
                self.waiting.discard(index)
        self._now += delay_ms
        await asyncio.sleep(0)

    def release(self) -> None:
        for gate in self._gates.values():
            gate.set()


class BarrierClock(GatedClock):
    """Gate the first ``count`` sleeps so ``count`` tasks can be observed."""

    def __init__(self, count: int, start_ms: float = 1000.0) -> None:
        super().__init__(gate_at=set(range(1, count + 1)), start_ms=start_ms)


class ScriptedRandom(random.Random):
    """Random source with scripted outcomes; no reliance on a fixed seed."""

    def __init__(self, random_values: list[float] | None = None, ints: list[int] | None = None) -> None:
        self.random_values = list(random_values or [])
        self.int_values = list(ints or [])

    def random(self) -> float:
        return self.random_values.pop(0) if self.random_values else 1.0

    def randint(self, a: int, b: int) -> int:
        if self.int_values:
            return self.int_values.pop(0)
        return a


class DeterministicRng(random.Random):
    """Midpoint randint plus scripted failure draws; no fixed-seed luck."""

    def __init__(self, random_values: list[float] | None = None) -> None:
        self.random_values = list(random_values or [])

    def random(self) -> float:
        return self.random_values.pop(0) if self.random_values else 1.0

    def randint(self, a: int, b: int) -> int:
        return (a + b) // 2


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def make_step(
    step_id: str,
    tool: str = "search",
    depends_on: list[str] | None = None,
    *,
    deps_policy: str = "all",
    required: bool = True,
    max_attempts: int = 1,
    timeout_ms: int = 2000,
    args: dict[str, Any] | None = None,
) -> StepSpec:
    return StepSpec(
        id=step_id,
        tool=tool,
        args=args or {},
        depends_on=depends_on or [],
        deps_policy=deps_policy,
        required=required,
        max_attempts=max_attempts,
        timeout_ms=timeout_ms,
    )


def make_plan(steps: list[StepSpec]) -> Plan:
    return Plan(steps=steps)


def make_tools(
    clock: Clock,
    rng: random.Random,
    configs: dict[str, ToolConfig] | None = None,
    time_scale: float = 1.0,
) -> SimulatedTools:
    return SimulatedTools(clock, configs or {}, rng, time_scale)


async def wait_until(predicate: Callable[[], bool], limit: int = 2000) -> None:
    for _ in range(limit):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("wait_until timed out")
