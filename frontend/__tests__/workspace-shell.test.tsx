import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { WorkspaceShell } from "@/components/features/workspace-shell";
import { apiClient, ApiClientError } from "@/lib/api/client";
import type { DocumentResponse, SessionResponse } from "@/lib/api/types";

const MOCK_SESSION: SessionResponse = {
  session_id: "sess-1",
  mode: "personal",
  expires_at: "2026-12-16T10:00:00Z",
  csrf_token: "csrf-1",
  document_count: 1,
  storage_used_bytes: 2048,
  max_documents: 5,
  max_storage_bytes: 26214400,
  max_upload_bytes: 10485760,
  max_pdf_pages: 100,
  max_chunks_per_doc: 600,
  general_ai_questions_used: 0,
  max_general_ai_questions: 30,
  ai_questions_used: 0,
  max_ai_questions: 20,
  public_demo_only: false,
  personal_workspace_enabled: true,
};

const MOCK_DOC: DocumentResponse = {
  id: "doc-1",
  filename: "cs204_lecture_notes.pdf",
  content_type: "application/pdf",
  content_sha256: "a".repeat(64),
  file_size_bytes: 2048,
  page_count: 4,
  extracted_char_count: 1800,
  chunk_count: 3,
  indexed_chunk_count: 3,
  embedding_model: "BAAI/bge-small-en-v1.5",
  embedding_version: "rev",
  indexed_at: "2026-12-15T10:00:00Z",
  status: "ready",
  failure_stage: null,
  error_code: null,
  error_message: null,
  created_at: "2026-12-15T10:00:00Z",
  updated_at: "2026-12-15T10:00:00Z",
};

function renderWorkspace() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <WorkspaceShell />
    </QueryClientProvider>,
  );
}

describe("WorkspaceShell deletion, session reset failures, and in-flight isolation", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(apiClient, "getCurrentSession").mockResolvedValue(MOCK_SESSION);
    vi.spyOn(apiClient, "listDocuments").mockResolvedValue({ items: [MOCK_DOC], total: 1 });
    vi.spyOn(apiClient, "listConversations").mockResolvedValue({
      items: [],
      total: 0,
      limit: 30,
      offset: 0,
    });
  });

  it("offers a direct personal workspace switch without deleting demo data until confirmed", async () => {
    let currentSession: SessionResponse = { ...MOCK_SESSION, mode: "demo", public_demo_only: true };
    vi.spyOn(apiClient, "getCurrentSession").mockImplementation(async () => currentSession);
    const deleteSpy = vi.spyOn(apiClient, "deleteCurrentSession").mockResolvedValue({
      status: "deleted", session_id: "sess-1",
    });
    const createSpy = vi.spyOn(apiClient, "createSession").mockImplementation(async () => {
      expect(deleteSpy).toHaveBeenCalledTimes(1);
      currentSession = { ...MOCK_SESSION, session_id: "sess-2", document_count: 0 };
      return currentSession;
    });
    renderWorkspace();
    const switchButton = await screen.findByRole("button", { name: "Study My Documents" });
    fireEvent.click(switchButton);
    expect(screen.getByText(/permanently clears the current demo documents/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(deleteSpy).not.toHaveBeenCalled();
    expect(createSpy).not.toHaveBeenCalled();
    fireEvent.click(switchButton);
    fireEvent.click(screen.getByRole("button", { name: "Clear Demo & Start Personal" }));
    await waitFor(() => expect(createSpy).toHaveBeenCalledWith("personal"));
    await waitFor(() => expect(screen.getByText("Personal PDFs")).toBeInTheDocument());
  });

  it("stays in workspace and shows an error if server session deletion fails", async () => {
    vi.spyOn(apiClient, "deleteCurrentSession").mockRejectedValue(
      new ApiClientError("Database unavailable", { status: 500, errorCode: "INTERNAL_ERROR" }),
    );

    renderWorkspace();
    const resetBtn = await screen.findByRole("button", { name: /Reset Session & Clear Data/i });

    fireEvent.click(resetBtn);
    fireEvent.click(screen.getByRole("button", { name: "Reset & Clear All" }));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(/Failed to delete server session data/i),
    );
    expect(screen.getByRole("heading", { name: "TutorGPT Workspace" })).toBeInTheDocument();
  });

  it("returns cleanly to landing with expiry notice when server reports session already expired (401)", async () => {
    vi.spyOn(apiClient, "deleteCurrentSession").mockRejectedValue(
      new ApiClientError("Expired", { status: 401, errorCode: "UNAUTHORIZED" }),
    );

    renderWorkspace();
    const resetBtn = await screen.findByRole("button", { name: /Reset Session & Clear Data/i });

    fireEvent.click(resetBtn);
    fireEvent.click(screen.getByRole("button", { name: "Reset & Clear All" }));

    await waitFor(() =>
      expect(screen.getByText(/server session had already expired/i)).toBeInTheDocument(),
    );
  });

  it("immediately invalidates open EvidenceDrawer citations when cited document is deleted", async () => {
    vi.spyOn(apiClient, "sendChatTurn")
      .mockRejectedValueOnce(
        new ApiClientError("Consent required", {
          status: 403,
          errorCode: "EXTERNAL_PROCESSING_CONSENT_REQUIRED",
        }),
      )
      .mockResolvedValueOnce({
        conversation_id: "conv-1",
        user_message_id: "msg-1",
        message_id: "msg-2",
        answer_status: "answered",
        answer_text: "RRF uses k = 60 [E1].",
        segments: [
          {
            claim: "RRF uses k = 60.",
            citations: [{ evidence_id: "E1", quote: "RRF constant k = 60 is used for fusion." }],
          },
        ],
        citations: [
          {
            evidence_id: "E1",
            chunk_id: "c1",
            chunk_uid: "p1_c0",
            document_id: "doc-1",
            filename: "cs204_lecture_notes.pdf",
            page_number: 1,
            chunk_index: 0,
            char_start: 0,
            char_end: 40,
            excerpt: "RRF constant k = 60 is used for fusion.",
            source_deleted: false,
          },
        ],
        retrieval_mode: "hybrid",
        retrieval_latency_ms: 8,
        generation_latency_ms: 5,
        provider: "fake",
        model: "fake-grounded-v1",
        outbound_attempts: 0,
        provider_invocations: 1,
        external_http_attempts: 0,
        fake_invocations: 1,
        retry_attempts: 0,
        repair_attempts: 0,
        fallback_used: false,
      });
    vi.spyOn(apiClient, "getConversation").mockResolvedValue({
      conversation: {
        id: "conv-1",
        title: "New",
        chat_mode: "documents",
        selected_document_ids: [],
        message_count: 1,
        created_at: "2026-12-15T10:00:00Z",
        updated_at: "2026-12-15T10:00:01Z",
      },
      messages: [],
      total_messages: 1,
      limit: 50,
      offset: 0,
    });
    vi.spyOn(apiClient, "deleteDocument").mockResolvedValue({
      status: "deleted",
      document_id: "doc-1",
    });

    renderWorkspace();
    await screen.findByText("cs204_lecture_notes.pdf");

    const input = screen.getByLabelText(/Ask a question about your indexed documents/i);
    fireEvent.change(input, { target: { value: "What constant k?" } });
    fireEvent.click(screen.getByRole("button", { name: /^Ask$/i }));

    // Explicitly accept consent gate
    await waitFor(() =>
      expect(screen.getByText(/External LLM Processing Disclosure/i)).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("checkbox", { name: /I acknowledge that selected document/i }));
    fireEvent.click(screen.getByRole("button", { name: /Accept & Enable AI Chat/i }));

    // Open EvidenceDrawer on citation
    await waitFor(() => expect(screen.getByText(/Evidence \(1\)/i)).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: /Toggle evidence drawer/i }));
    expect(screen.getByText(/RRF constant k = 60 is used for fusion/i)).toBeInTheDocument();

    // Delete doc-1 -> EvidenceDrawer excerpt must immediately switch to deleted-source state
    fireEvent.click(screen.getByRole("button", { name: "Delete cs204_lecture_notes.pdf" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete Document" }));

    await waitFor(() =>
      expect(screen.getByText(/This source document was deleted from the session/i)).toBeInTheDocument(),
    );
    expect(screen.queryByText(/RRF constant k = 60 is used for fusion/i)).toBeNull();
  });

  it("displays progressive demo progress and offers Resume Demo Setup if interrupted mid-init", async () => {
    vi.spyOn(apiClient, "getCapabilities").mockResolvedValue({
      personal_workspace_enabled: true,
      public_demo_only: false,
      demo_limits: {
        max_documents: 5,
        max_upload_bytes: 4194304,
        max_storage_bytes: 26214400,
        max_pdf_pages: 100,
        max_chunks_per_doc: 600,
        ttl_seconds: 86400,
        max_ai_questions: 20,
      },
      personal_limits: {
        max_documents: 2,
        max_upload_bytes: 2097152,
        max_storage_bytes: 4194304,
        max_pdf_pages: 20,
        max_chunks_per_doc: 40,
        ttl_seconds: 7200,
        max_ai_questions: 5,
      },
    });
    vi.spyOn(apiClient, "getCurrentSession").mockRejectedValue(
      new ApiClientError("No session", { status: 401, errorCode: "UNAUTHORIZED" }),
    );
    let attempt = 0;
    const initSpy = vi
      .spyOn(apiClient, "initDemo")
      .mockImplementation(async (onProgress) => {
        attempt += 1;
        if (attempt === 1) {
          onProgress?.({
            completed: false,
            phase: "indexing",
            ready_count: 2,
            total_count: 4,
            current_document: { filename: "cs204_benchmark_guide.pdf", status: "parsed" },
            already_initialized: false,
            uploaded_count: 0,
            indexed_count: 0,
            documents: [],
            sample_questions: [],
            session: MOCK_SESSION,
          });
          throw new ApiClientError("Temporarily busy", {
            status: 503,
            errorCode: "INGESTION_BUSY",
          });
        }
        onProgress?.({
          completed: true,
          phase: "complete",
          ready_count: 4,
          total_count: 4,
          current_document: null,
          already_initialized: false,
          uploaded_count: 1,
          indexed_count: 2,
          documents: [MOCK_DOC],
          sample_questions: ["What smoothing constant k is used in Reciprocal Rank Fusion?"],
          session: MOCK_SESSION,
        });
        return {
          completed: true,
          phase: "complete",
          ready_count: 4,
          total_count: 4,
          already_initialized: false,
          uploaded_count: 1,
          indexed_count: 2,
          documents: [MOCK_DOC],
          sample_questions: ["What smoothing constant k is used in Reciprocal Rank Fusion?"],
          session: MOCK_SESSION,
        };
      });

    renderWorkspace();
    const launchBtn = await screen.findByRole("button", { name: /Explore Demo/i });
    fireEvent.click(launchBtn);

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Demo setup paused \(2\/4 ready\).*click Resume Synthetic Demo/i,
      ),
    );
    // Must NOT enter workspace before all 4 documents are ready
    expect(screen.queryByRole("heading", { name: "TutorGPT Workspace" })).toBeNull();

    const resumeBtn = screen.getByRole("button", { name: /Resume Demo Setup/i });
    fireEvent.click(resumeBtn);

    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "TutorGPT Workspace" })).toBeInTheDocument(),
    );
    expect(initSpy).toHaveBeenCalledTimes(2);
  });

  it("supports Study My Documents mode when enabled and disables it cleanly in demo-only mode", async () => {
    vi.spyOn(apiClient, "getCurrentSession").mockRejectedValue(
      new ApiClientError("No session", { status: 401, errorCode: "UNAUTHORIZED" }),
    );
    vi.spyOn(apiClient, "listDocuments").mockResolvedValue({ items: [], total: 0 });
    vi.spyOn(apiClient, "getCapabilities").mockResolvedValue({
      personal_workspace_enabled: false,
      public_demo_only: true,
      demo_limits: {
        max_documents: 5,
        max_upload_bytes: 4194304,
        max_storage_bytes: 26214400,
        max_pdf_pages: 100,
        max_chunks_per_doc: 600,
        ttl_seconds: 86400,
        max_ai_questions: 20,
      },
      personal_limits: {
        max_documents: 2,
        max_upload_bytes: 2097152,
        max_storage_bytes: 4194304,
        max_pdf_pages: 20,
        max_chunks_per_doc: 40,
        ttl_seconds: 7200,
        max_ai_questions: 5,
      },
    });

    const disabledView = renderWorkspace();
    const disabledPersonalBtn = await screen.findByRole("button", {
      name: /Personal Uploads Disabled/i,
    });
    expect(disabledPersonalBtn).toBeDisabled();
    disabledView.unmount();

    vi.spyOn(apiClient, "getCapabilities").mockResolvedValue({
      personal_workspace_enabled: true,
      public_demo_only: false,
      demo_limits: {
        max_documents: 5,
        max_upload_bytes: 4194304,
        max_storage_bytes: 26214400,
        max_pdf_pages: 100,
        max_chunks_per_doc: 600,
        ttl_seconds: 86400,
        max_ai_questions: 20,
      },
      personal_limits: {
        max_documents: 2,
        max_upload_bytes: 2097152,
        max_storage_bytes: 4194304,
        max_pdf_pages: 20,
        max_chunks_per_doc: 40,
        ttl_seconds: 7200,
        max_ai_questions: 5,
      },
    });
    const personalSess: SessionResponse = {
      ...MOCK_SESSION,
      mode: "personal",
      max_documents: 2,
      max_storage_bytes: 4194304,
      max_upload_bytes: 2097152,
      max_pdf_pages: 20,
      max_chunks_per_doc: 40,
      general_ai_questions_used: 0,
      max_general_ai_questions: 30,
      ai_questions_used: 0,
      max_ai_questions: 5,
      public_demo_only: false,
      personal_workspace_enabled: true,
    };
    const createSpy = vi.spyOn(apiClient, "createSession").mockResolvedValue(personalSess);
    vi.spyOn(apiClient, "getCurrentSession")
      .mockRejectedValueOnce(new ApiClientError("No session", { status: 401 }))
      .mockResolvedValue(personalSess);

    renderWorkspace();
    const studyBtn = await screen.findByRole("button", { name: /Study My Documents/i });
    fireEvent.click(studyBtn);

    await waitFor(() => expect(createSpy).toHaveBeenCalledWith("personal"));
    await waitFor(() =>
      expect(screen.getByText(/Upload and index a PDF to start studying/i)).toBeInTheDocument(),
    );
    expect(screen.getByText("AI Questions: 0/5")).toBeInTheDocument();
  });
});
