"""Append-only event log and clock abstractions."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Protocol

EVENT_TYPES = (
    "run_started",
    "step_queued",
    "step_started",
    "step_retry_scheduled",
    "step_succeeded",
    "step_failed",
    "step_skipped",
    "run_finished",
)

PAYLOAD_KEYS: dict[str, frozenset[str]] = {
    "run_started": frozenset({"n"}),
    "step_queued": frozenset(),
    "step_started": frozenset({"attempt"}),
    "step_retry_scheduled": frozenset({"attempt", "retry_after_ms", "next_attempt"}),
    "step_succeeded": frozenset({"duration_ms", "result_digest"}),
    "step_failed": frozenset({"attempts", "error"}),
    "step_skipped": frozenset({"reason"}),
    "run_finished": frozenset({"status", "final_text"}),
}


class Clock(Protocol):
    def now(self) -> float: ...

    async def sleep(self, delay_ms: float) -> None: ...


class RealClock:
    def now(self) -> float:
        return time.time() * 1000.0

    async def sleep(self, delay_ms: float) -> None:
        await asyncio.sleep(delay_ms / 1000.0)


class EventLog:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._events: list[dict[str, Any]] = []

    @property
    def events(self) -> list[dict[str, Any]]:
        return list(self._events)

    @property
    def last_seq(self) -> int:
        return self._events[-1]["seq"] if self._events else 0

    def append(
        self,
        type: str,
        run_id: str,
        step_id: str | None = None,
        attempt: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if type not in EVENT_TYPES:
            raise ValueError(f"unknown_event_type:{type}")
        body = payload or {}
        if frozenset(body) != PAYLOAD_KEYS[type]:
            raise ValueError(f"payload_mismatch:{type}")
        event = {
            "seq": self.last_seq + 1,
            "ts": int(self._clock.now()),
            "type": type,
            "run_id": run_id,
            "step_id": step_id,
            "attempt": attempt,
            "payload": dict(body),
        }
        self._events.append(event)
        return event

    def replay_from(self, last_event_id: int | None) -> list[dict[str, Any]]:
        if not self._events:
            return []
        earliest = self._events[0]["seq"]
        start = earliest if last_event_id is None else max(earliest, last_event_id + 1)
        return [event for event in self._events if event["seq"] >= start]
