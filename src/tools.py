"""Deterministic simulated tools with a shared concurrency probe."""

from __future__ import annotations

import asyncio
import random
from typing import Any

from .events import Clock
from .models import ToolConfig


class StepCancelled(Exception):
    """The run was cancelled while a tool call was waiting."""


class ToolFailure(Exception):
    def __init__(self, tool: str) -> None:
        super().__init__(f"tool_failed:{tool}")
        self.tool = tool


class ToolTimeout(Exception):
    def __init__(self, tool: str, latency_ms: float, budget_ms: float) -> None:
        super().__init__(f"tool_timeout:{tool}")
        self.tool = tool
        self.latency_ms = latency_ms
        self.budget_ms = budget_ms


class ConcurrencyProbe:
    def __init__(self) -> None:
        self.current = 0
        self.peak = 0

    def enter(self) -> None:
        self.current += 1
        self.peak = max(self.peak, self.current)

    def leave(self) -> None:
        self.current -= 1


class SimulatedTools:
    def __init__(
        self,
        clock: Clock,
        configs: dict[str, ToolConfig],
        rng: random.Random,
        time_scale: float = 1.0,
    ) -> None:
        self._clock = clock
        self._configs = configs
        self._rng = rng
        self._time_scale = time_scale
        self.probe = ConcurrencyProbe()

    async def call(
        self,
        name: str,
        args: dict[str, Any],
        timeout_ms: int,
        cancel_event: asyncio.Event | None = None,
    ) -> dict[str, Any]:
        config = self._configs.get(name, ToolConfig())
        latency_ms = config.latency_ms * self._time_scale
        budget_ms = timeout_ms * self._time_scale
        self.probe.enter()
        try:
            if cancel_event is None:
                await self._clock.sleep(latency_ms)
            else:
                sleeper = asyncio.create_task(self._clock.sleep(latency_ms))
                stopper = asyncio.create_task(cancel_event.wait())
                done, pending = await asyncio.wait(
                    {sleeper, stopper}, return_when=asyncio.FIRST_COMPLETED
                )
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                if stopper in done and sleeper not in done:
                    raise StepCancelled(name)
        finally:
            self.probe.leave()
        if latency_ms > budget_ms:
            raise ToolTimeout(name, latency_ms, budget_ms)
        if self._rng.random() < config.failure_rate:
            raise ToolFailure(name)
        if name == "search":
            return {"query": args.get("q"), "hits": 3}
        if name == "summarize":
            return {"summary": "summary of N items"}
        return {"image": "placeholder"}
