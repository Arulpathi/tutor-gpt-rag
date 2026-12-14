"""Health and readiness response schemas."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Liveness response payload."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str


class ReadinessCheck(BaseModel):
    """Individual dependency readiness state."""

    status: Literal["ok", "skipped", "unavailable"]


class ReadinessResponse(BaseModel):
    """Readiness response payload."""

    status: Literal["ready", "not_ready"]
    service: str
    version: str
    checks: dict[str, ReadinessCheck]
