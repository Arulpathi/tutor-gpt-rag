import type { components } from "./schema";

export type SessionMode = "demo" | "personal";
export type WorkspaceLimitsSummary = components["schemas"]["WorkspaceLimitsSummary"];
export type WorkspaceCapabilitiesResponse = components["schemas"]["WorkspaceCapabilitiesResponse"];
export type SessionResponse = components["schemas"]["SessionResponse"];
export type SessionDeleteResponse = components["schemas"]["SessionDeleteResponse"];
export type DocumentResponse = components["schemas"]["DocumentResponse"];
export type DocumentListResponse = components["schemas"]["DocumentListResponse"];
export type DocumentDeleteResponse = components["schemas"]["DocumentDeleteResponse"];
export type DocumentChunkListResponse = components["schemas"]["DocumentChunkListResponse"];
export type ConversationSummaryResponse = components["schemas"]["ConversationSummaryResponse"];
export type ConversationListResponse = components["schemas"]["ConversationListResponse"];
export type ConversationDetailResponse = components["schemas"]["ConversationDetailResponse"];
export type ConversationMessageResponse = components["schemas"]["ConversationMessageResponse"];
export type ConversationCreateRequest = components["schemas"]["ConversationCreateRequest"];
export type ConversationDeleteResponse = components["schemas"]["ConversationDeleteResponse"];
export type ChatRequest = components["schemas"]["ChatRequest"];
export type ChatResponse = components["schemas"]["ChatResponse"];
export type ChatAnswerSegment = components["schemas"]["ChatAnswerSegment"];
export type EvidenceQuoteRef = components["schemas"]["EvidenceQuoteRef"];
export type VerifiedCitation = components["schemas"]["VerifiedCitation"];
export type RetrievalSearchRequest = components["schemas"]["RetrievalSearchRequest"];
export type RetrievalSearchResponse = components["schemas"]["RetrievalSearchResponse"];
export type RetrievedEvidenceItem = components["schemas"]["RetrievedEvidenceItem"];
export type HealthResponse = components["schemas"]["HealthResponse"];
export type ReadinessResponse = components["schemas"]["ReadinessResponse"];

export type RetrievalMode = "dense" | "bm25" | "hybrid";
export type DocumentStatus = DocumentResponse["status"];
export type AnswerStatus = ChatResponse["answer_status"];

export interface ApiErrorEnvelope {
  error_code?: string;
  message?: string;
  request_id?: string;
}

export type DemoInitPhase = "bootstrap" | "step" | "all";

export interface DemoInitResponse {
  completed?: boolean;
  phase?: "session_ready" | "uploading" | "indexing" | "complete";
  ready_count?: number;
  total_count?: number;
  current_document?: {
    filename: string;
    status: string;
  } | null;
  already_initialized: boolean;
  uploaded_count: number;
  indexed_count: number;
  documents: DocumentResponse[];
  sample_questions: string[];
  session: SessionResponse | null;
}
