"""Sanitized API error schema."""

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Standard error envelope returned to API clients."""

    error_code: str
    message: str
    request_id: str
