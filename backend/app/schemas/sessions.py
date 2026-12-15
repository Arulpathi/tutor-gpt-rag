"""Pydantic schemas for anonymous session lifecycle."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class SessionResponse(BaseModel):
    """Sanitized session state returned to the authenticated client."""

    session_id: UUID
    expires_at: datetime
    csrf_token: str
    document_count: int
    storage_used_bytes: int
    max_documents: int
    max_storage_bytes: int
    max_upload_bytes: int
    public_demo_only: bool = False


class SessionDeleteResponse(BaseModel):
    """Confirmation payload after deleting the current session."""

    status: Literal["deleted"]
    session_id: UUID
