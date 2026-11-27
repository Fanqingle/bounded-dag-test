"""Request and plan models with strict field handling."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_TOOLS = ("search", "summarize", "generate_image")


class RequestRejected(ValueError):
    """A request-level constraint was violated."""

    def __init__(self, code: str, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class StepSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    deps_policy: str = "all"
    required: bool = True
    max_attempts: int = 3
    timeout_ms: int = 2000


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[StepSpec] = Field(default_factory=list)


class ToolConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latency_ms: int = 400
    failure_rate: float = 0.0

    @field_validator("failure_rate")
    @classmethod
    def check_failure_rate(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise RequestRejected("invalid_failure_rate")
        return value


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan: Plan
    n: int = 2
    tools: dict[str, ToolConfig] = Field(default_factory=dict)
    time_scale: float = 1.0

    @field_validator("n")
    @classmethod
    def check_n(cls, value: int) -> int:
        if value < 1:
            raise RequestRejected("invalid_concurrency")
        return value

    @field_validator("time_scale")
    @classmethod
    def check_time_scale(cls, value: float) -> float:
        if not 0.0 < value <= 10.0:
            raise RequestRejected("invalid_time_scale")
        return value
