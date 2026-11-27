"""Bounded-concurrency DAG executor with retry, cancellation and events."""

from __future__ import annotations

import asyncio
import hashlib
import random
import uuid
from dataclasses import dataclass, field
from typing import Any

from .events import Clock, EventLog, RealClock
from .models import Plan, RunRequest, StepSpec
from .tools import SimulatedTools, StepCancelled, ToolFailure, ToolTimeout
from .validation import validate_or_raise

TERMINAL = {"SUCCEEDED", "FAILED", "SKIPPED", "CANCELLED"}


@dataclass
class RunState:
    state: str = "PENDING"
    attempts: int = 0
    next_attempt_at: float | None = None
    enqueued: bool = False
    result: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class RunResult:
    run_id: str
    status: str
    n: int
    states: dict[str, RunState]
    final_text: str | None
    event_log: EventLog
    order: list[str] = field(default_factory=list)

    def snapshot(self, include_next_attempt_at: bool = False) -> dict[str, Any]:
        steps: list[dict[str, Any]] = []
        for step_id in self.order:
            state = self.states[step_id]
            row: dict[str, Any] = {
                "id": step_id,
                "state": state.state,
                "attempts": state.attempts,
            }
            if include_next_attempt_at:
                row["next_attempt_at"] = state.next_attempt_at
            steps.append(row)
        return {
            "run_id": self.run_id,
            "status": self.status,
            "n": self.n,
            "steps": steps,
            "final_text": self.final_text,
            "last_seq": self.event_log.last_seq,
        }

    def cancel(self, event: asyncio.Event) -> None:
        event.set()


async def run(
    request: RunRequest,
    *,
    clock: Clock | None = None,
    rng: random.Random | None = None,
    cancel_event: asyncio.Event | None = None,
) -> RunResult:
    """Execute a validated plan and return the terminal result."""
    validate_or_raise(request.plan)
    clock = clock or RealClock()
    rng = rng or random.Random()
    cancel_event = cancel_event or asyncio.Event()
    event_log = EventLog(clock)
    tools = SimulatedTools(clock, request.tools, rng, request.time_scale)
    run_id = uuid.uuid4().hex
    order = [step.id for step in request.plan.steps]
    states = {step.id: RunState() for step in request.plan.steps}
    by_id = {step.id: step for step in request.plan.steps}
    children: dict[str, list[str]] = {step_id: [] for step_id in order}
    for step in request.plan.steps:
        for dep in step.depends_on:
            children.setdefault(dep, []).append(step.id)

    event_log.append("run_started", run_id, payload={"n": request.n})
    semaphore = asyncio.Semaphore(request.n)
    ready: asyncio.Queue[str] = asyncio.Queue()

    def deps_ok(step: StepSpec) -> bool:
        terminals = [states[dep].state for dep in step.depends_on]
        if not terminals:
            return True
        succeeded = sum(1 for state in terminals if state == "SUCCEEDED")
        policy = step.deps_policy
        if policy == "any":
            return succeeded > 0
        if policy.startswith("quorum:"):
            return succeeded >= int(policy.split(":", 1)[1])
        return all(state == "SUCCEEDED" for state in terminals)

    def mark_skipped(step_id: str, reason: str) -> None:
        states[step_id].state = "SKIPPED"
        states[step_id].enqueued = False
        states[step_id].next_attempt_at = None
        states[step_id].error = reason
        event_log.append(
            "step_skipped", run_id, step_id=step_id, payload={"reason": reason}
        )
        for child in children.get(step_id, []):
            if states[child].state == "PENDING":
                mark_skipped(child, reason)

    def refresh() -> None:
        for step_id in order:
            state = states[step_id]
            if state.state != "PENDING" or state.enqueued:
                continue
            step = by_id[step_id]
            if not deps_ok(step):
                if all(states[dep].state in TERMINAL for dep in step.depends_on):
                    mark_skipped(step_id, "deps_not_satisfied")
                continue
            state.enqueued = True
            ready.put_nowait(step_id)
            event_log.append("step_queued", run_id, step_id=step_id, payload={})

    async def sleep_or_cancel(delay_ms: float) -> bool:
        sleeper = asyncio.create_task(clock.sleep(delay_ms))
        stopper = asyncio.create_task(cancel_event.wait())
        done, pending = await asyncio.wait(
            {sleeper, stopper}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        return stopper in done and sleeper not in done

    async def execute(step_id: str) -> None:
        step = by_id[step_id]
        state = states[step_id]
        while True:
            if cancel_event.is_set():
                state.state = "CANCELLED"
                state.enqueued = False
                state.next_attempt_at = None
                return
            await semaphore.acquire()
            state.attempts += 1
            attempt = state.attempts
            state.state = "RUNNING"
            started = clock.now()
            event_log.append(
                "step_started", run_id, step_id=step_id, attempt=attempt,
                payload={"attempt": attempt},
            )
            result: dict[str, Any] | None = None
            error: str | None = None
            cancelled = False
            try:
                result = await tools.call(
                    step.tool, step.args, step.timeout_ms, cancel_event
                )
            except StepCancelled:
                cancelled = True
                error = "cancelled"
            except (ToolFailure, ToolTimeout) as exc:
                error = str(exc)
            finally:
                semaphore.release()
            duration_ms = clock.now() - started
            if cancelled or cancel_event.is_set():
                state.state = "CANCELLED"
                state.enqueued = False
                state.next_attempt_at = None
                state.error = "cancelled"
                return
            if error is None and result is not None:
                digest = hashlib.sha256(repr(result).encode()).hexdigest()[:12]
                state.state = "SUCCEEDED"
                state.result = result
                state.enqueued = False
                state.error = None
                event_log.append(
                    "step_succeeded", run_id, step_id=step_id, attempt=attempt,
                    payload={"duration_ms": duration_ms, "result_digest": digest},
                )
                refresh()
                return
            if attempt >= step.max_attempts:
                state.state = "FAILED"
                state.enqueued = False
                state.error = error
                event_log.append(
                    "step_failed", run_id, step_id=step_id, attempt=attempt,
                    payload={"attempts": attempt, "error": error},
                )
                refresh()
                return
            cap = min(1000, 100 * 2 ** (attempt - 1))
            delay_ms = rng.randint(0, cap) * request.time_scale
            state.state = "PENDING"
            state.next_attempt_at = clock.now() + delay_ms
            state.error = error
            event_log.append(
                "step_retry_scheduled", run_id, step_id=step_id, attempt=attempt,
                payload={
                    "attempt": attempt,
                    "retry_after_ms": delay_ms,
                    "next_attempt": attempt + 1,
                },
            )
            if await sleep_or_cancel(delay_ms):
                state.state = "CANCELLED"
                state.enqueued = False
                state.next_attempt_at = None
                state.error = "cancelled"
                return
            state.next_attempt_at = None
            ready.put_nowait(step_id)
            event_log.append(
                "step_queued", run_id, step_id=step_id, payload={}
            )
            return

    async def worker() -> None:
        while True:
            step_id = await ready.get()
            if step_id is None:
                return
            await execute(step_id)

    refresh()
    workers = [asyncio.create_task(worker()) for _ in range(request.n)]
    while not cancel_event.is_set():
        if all(state.state in TERMINAL for state in states.values()):
            break
        await asyncio.sleep(0)
    for _ in workers:
        ready.put_nowait(None)  # type: ignore[arg-type]
    await asyncio.gather(*workers)
    for step_id in order:
        state = states[step_id]
        if state.state == "PENDING":
            state.state = "CANCELLED"
            state.enqueued = False
            state.next_attempt_at = None

    if cancel_event.is_set():
        status = "CANCELLED"
        final_text = None
    elif all(states[step_id].state == "SUCCEEDED" for step_id in order):
        status = "SUCCEEDED"
        final_text = None
    else:
        required_bad = [
            step_id for step_id in order
            if by_id[step_id].required and states[step_id].state in {"FAILED", "SKIPPED"}
        ]
        if required_bad:
            status = "FAILED"
            tool_name = by_id[required_bad[0]].tool
            final_text = f"关键步骤 {tool_name} 未能完成，本次未生成海报。"
        else:
            status = "PARTIAL"
            bad = [
                step_id for step_id in order
                if states[step_id].state in {"FAILED", "SKIPPED"}
            ]
            good = [
                step_id for step_id in order
                if states[step_id].state == "SUCCEEDED"
            ]
            bad_labels = [
                str(by_id[step_id].args.get("q", step_id)) for step_id in bad
            ]
            good_labels = [
                str(by_id[step_id].args.get("q", step_id)) for step_id in good
            ]
            final_text = (
                f"{'、'.join(bad_labels)} 的资料未查到，"
                f"以下对比仅含 {'、'.join(good_labels)}。"
            )

    event_log.append(
        "run_finished", run_id, payload={"status": status, "final_text": final_text}
    )
    return RunResult(
        run_id=run_id, status=status, n=request.n, states=states,
        final_text=final_text, event_log=event_log, order=order,
    )
