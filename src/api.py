"""FastAPI endpoints for run submission, snapshots, cancellation and SSE."""

from __future__ import annotations

import asyncio
import json
import random
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse

import src.scheduler as scheduler_module
from .events import EventLog, RealClock
from .models import RequestRejected, RunRequest
from .scheduler import RunResult, run
from .validation import validate

app = FastAPI()

_current_run: ContextVar[str | None] = ContextVar("current_run", default=None)
_logs: dict[str, EventLog] = {}


class ApiEventLog(EventLog):
    def __init__(self, clock: RealClock) -> None:
        super().__init__(clock)
        run_id = _current_run.get()
        if run_id is not None:
            _logs[run_id] = self


scheduler_module.EventLog = ApiEventLog  # type: ignore[assignment]


@dataclass
class RunHandle:
    request: RunRequest
    cancel_event: asyncio.Event
    task: asyncio.Task
    result: RunResult | None = None
    order: list[str] = field(default_factory=list)


_handles: dict[str, RunHandle] = {}


def _not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content={"error": "run_not_found"})


@app.exception_handler(RequestRejected)
async def rejected_handler(request: Request, exc: RequestRejected) -> JSONResponse:
    return JSONResponse(status_code=422, content={"errors": [{"error": exc.code}]})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors: list[dict[str, Any]] = []
    for item in exc.errors():
        cause = item.get("ctx", {}).get("error")
        if isinstance(cause, RequestRejected):
            errors.append({"error": cause.code})
        else:
            errors.append({"error": "invalid_request", "location": list(item.get("loc", ()))})
    return JSONResponse(status_code=422, content={"errors": errors})


@app.post("/api/runs")
async def create_run(request: RunRequest) -> JSONResponse:
    errors = validate(request.plan)
    if errors:
        return JSONResponse(status_code=422, content={"errors": errors})
    run_id = uuid.uuid4().hex
    cancel_event = asyncio.Event()

    async def execute() -> None:
        token = _current_run.set(run_id)
        try:
            result = await run(
                request, clock=RealClock(), rng=random.Random(),
                cancel_event=cancel_event,
            )
            _handles[run_id].result = result
        finally:
            _current_run.reset(token)

    task = asyncio.create_task(execute())
    handle = RunHandle(
        request=request,
        cancel_event=cancel_event,
        task=task,
        order=[step.id for step in request.plan.steps],
    )
    _handles[run_id] = handle
    return JSONResponse(status_code=202, content={"run_id": run_id})


@app.get("/api/runs/{run_id}/events")
async def stream_events(
    run_id: str, request: Request, last_event_id: int | None = None
) -> StreamingResponse:
    handle = _handles.get(run_id)
    if handle is None:
        return _not_found()
    raw = request.headers.get("last-event-id")
    try:
        cursor = int(raw) if raw is not None else (last_event_id or 0)
    except ValueError:
        cursor = last_event_id or 0

    async def generator() -> AsyncIterator[str]:
        while True:
            log = _logs.get(run_id)
            if log is not None:
                for event in log.replay_from(cursor if cursor > 0 else None):
                    cursor = event["seq"]
                    yield (
                        f"id: {event['seq']}\n"
                        f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    )
            if handle.task.done() and (
                log is None or cursor >= log.last_seq
            ):
                break
            await asyncio.sleep(0.02)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(generator(), media_type="text/event-stream", headers=headers)


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str) -> JSONResponse:
    handle = _handles.get(run_id)
    if handle is None:
        return _not_found()
    if handle.result is not None:
        return JSONResponse(content=handle.result.snapshot())
    log = _logs.get(run_id)
    return JSONResponse(
        content={
            "run_id": run_id,
            "status": "PENDING",
            "n": handle.request.n,
            "steps": [
                {"id": step_id, "state": "PENDING", "attempts": 0}
                for step_id in handle.order
            ],
            "final_text": None,
            "last_seq": log.last_seq if log is not None else 0,
        }
    )


@app.post("/api/runs/{run_id}/cancel")
async def cancel_run(run_id: str) -> JSONResponse:
    handle = _handles.get(run_id)
    if handle is None:
        return _not_found()
    handle.cancel_event.set()
    return JSONResponse(content={"run_id": run_id, "status": "CANCELLED"})


@app.get("/api/example")
async def example() -> JSONResponse:
    spec = RunRequest(
        plan={
            "steps": [
                {"id": "s1", "tool": "search", "args": {"q": "A"}},
                {"id": "s2", "tool": "search", "args": {"q": "B"}},
                {"id": "s3", "tool": "search", "args": {"q": "C"}, "required": False},
                {
                    "id": "sum",
                    "tool": "summarize",
                    "args": {"items": ["A", "B", "C"]},
                    "depends_on": ["s1", "s2", "s3"],
                    "deps_policy": "any",
                },
                {
                    "id": "img",
                    "tool": "generate_image",
                    "args": {"prompt": "comparison poster"},
                    "depends_on": ["sum"],
                },
            ]
        },
        n=2,
        tools={
            "search": {"latency_ms": 400, "failure_rate": 0.0},
            "summarize": {"latency_ms": 300, "failure_rate": 0.0},
            "generate_image": {"latency_ms": 900, "failure_rate": 0.0},
        },
        time_scale=1.0,
    )
    return JSONResponse(content=spec.model_dump(mode="json"))
