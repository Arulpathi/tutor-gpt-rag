"""Pydantic schemas for anonymous session lifecycle."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class SessionCreateRequest(BaseModel):
    """Optional session creation request specifying immutable workspace mode."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["demo", "personal"] | None = None


class WorkspaceLimitsSummary(BaseModel):
    """Server-enforced resource boundaries exposed transparently to the UI."""

    max_documents: int
    max_upload_bytes: int
    max_storage_bytes: int
    max_pdf_pages: int
    max_chunks_per_doc: int
    ttl_seconds: int
    max_ai_questions: int


class WorkspaceCapabilitiesResponse(BaseModel):
    """Public deployment policy describing available workspace modes and limits."""

    personal_workspace_enabled: bool
    public_demo_only: bool
    demo_limits: WorkspaceLimitsSummary
    personal_limits: WorkspaceLimitsSummary


class SessionResponse(BaseModel):
    """Sanitized session state returned to the authenticated client."""

    session_id: UUID
    mode: Literal["demo", "personal"] = "demo"
    expires_at: datetime
    csrf_token: str
    document_count: int
    storage_used_bytes: int
    max_documents: int
    max_storage_bytes: int
    max_upload_bytes: int
    max_pdf_pages: int = 100
    max_chunks_per_doc: int = 600
    general_ai_questions_used: int = 0
    max_general_ai_questions: int = 30
    ai_questions_used: int = 0
    max_ai_questions: int = 20
    public_demo_only: bool = False
    personal_workspace_enabled: bool = False


class SessionDeleteResponse(BaseModel):
    """Confirmation payload after deleting the current session."""

    status: Literal["deleted"]
    session_id: UUID
