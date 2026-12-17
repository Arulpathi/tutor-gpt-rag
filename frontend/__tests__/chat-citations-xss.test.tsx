import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ChatWorkspace } from "@/components/features/chat-workspace";
import { EvidenceDrawer } from "@/components/features/evidence-drawer";
import type { ConversationMessageResponse, DocumentResponse, VerifiedCitation } from "@/lib/api/types";

const READY_DOC: DocumentResponse = {
  id: "doc-a",
  filename: '<img src=x onerror="alert(1)">notes.pdf',
  content_type: "application/pdf",
  content_sha256: "b".repeat(64),
  file_size_bytes: 1024,
  page_count: 2,
  extracted_char_count: 800,
  chunk_count: 2,
  indexed_chunk_count: 2,
  embedding_model: "BAAI/bge-small-en-v1.5",
  embedding_version: "aa8f8b06",
  indexed_at: "2026-12-15T07:00:00Z",
  status: "ready",
  failure_stage: null,
  error_code: null,
  error_message: null,
  created_at: "2026-12-15T07:00:00Z",
  updated_at: "2026-12-15T07:00:00Z",
};

const ACTIVE_CITATION: VerifiedCitation = {
  evidence_id: "E1",
  chunk_id: "chunk-1",
  chunk_uid: "p1_c0",
  document_id: "doc-a",
  filename: '<img src=x onerror="alert(1)">notes.pdf',
  page_number: 1,
  chunk_index: 0,
  char_start: 0,
  char_end: 50,
  excerpt: "Reciprocal Rank Fusion uses smoothing constant k = 60.",
  source_deleted: false,
};

describe("ChatWorkspace states, XSS prevention, duplicate guard, and EvidenceDrawer", () => {
  it("neutralizes raw HTML/script markdown, separates fake/fallback/redacted states, and disables duplicate submits", () => {
    const onSend = vi.fn().mockResolvedValue(undefined);
    const onInspect = vi.fn();

    const messages: ConversationMessageResponse[] = [
      {
        id: "m1",
        conversation_id: "c1",
        sequence_number: 1,
        role: "user",
        content: "What is k?",
        selected_document_ids: [],
        answer_status: "user_prompt",
        citations: [],
        outbound_attempts: 0,
        created_at: "2026-12-15T07:00:00Z",
      },
      {
        id: "m2",
        conversation_id: "c1",
        sequence_number: 2,
        role: "assistant",
        content:
          'RRF uses **k = 60**. ![tracking-pixel](https://evil.example/leak.png) <script>window.__xss=true</script> [click](javascript:alert(1))',
        selected_document_ids: [],
        answer_status: "answered",
        citations: [ACTIVE_CITATION],
        retrieval_mode: "hybrid",
        provider: "fake",
        model: "fake-grounded-v1",
        outbound_attempts: 0,
        retrieval_latency_ms: 12.5,
        generation_latency_ms: 1.2,
        created_at: "2026-12-15T07:00:01Z",
      },
      {
        id: "m3",
        conversation_id: "c1",
        sequence_number: 3,
        role: "assistant",
        content: "[Response redacted because a cited source document was deleted.]",
        selected_document_ids: [],
        answer_status: "answered",
        citations: [{ ...ACTIVE_CITATION, source_deleted: true, excerpt: "[Source document deleted]" }],
        error_code: "SOURCE_DELETED_REDACTED",
        outbound_attempts: 0,
        created_at: "2026-12-15T07:00:02Z",
      },
    ];

    const { container } = render(
      <ChatWorkspace
        messages={messages}
        totalMessages={3}
        loadingConversation={false}
        sending={true}
        readyDocuments={[READY_DOC]}
        selectedDocIds={[]}
        retrievalMode="hybrid"
        onChangeRetrievalMode={vi.fn()}
        externalConsentGranted={false}
        onRequestConsent={vi.fn()}
        sampleQuestions={[]}
        chatError={null}
        lastFailedQuery={null}
        onSendQuery={onSend}
        onSearchRetrievalOnly={vi.fn()}
        onLoadMoreMessages={vi.fn()}
        onInspectCitation={onInspect}
        onRecreateSession={vi.fn()}
        retrievalOnlyResults={[]}
      />,
    );

    // Zero <script> or <img> elements executed in DOM (external markdown images blocked)
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector('a[href^="javascript:"]')).toBeNull();
    expect(screen.getByText(/External image blocked: tracking-pixel/i)).toBeInTheDocument();

    expect(screen.getByText("Simulated Fake Provider")).toBeInTheDocument();
    expect(screen.getByText("Redacted (Source Deleted)")).toBeInTheDocument();

    // Send button locked while sending=true
    const askBtn = screen.getByRole("button", { name: /Sending/i });
    expect(askBtn).toBeDisabled();

    // Clicking citation badge triggers inspector callback
    const citBtns = screen.getAllByRole("button", { name: /\[E1\]/i });
    fireEvent.click(citBtns[0]);
    expect(onInspect).toHaveBeenCalledTimes(1);
  });

  it("shows deleted-source banner cleanly in EvidenceDrawer when source_deleted=true", () => {
    const deletedCit: VerifiedCitation = {
      ...ACTIVE_CITATION,
      source_deleted: true,
      excerpt: "[Source document deleted]",
    };

    render(
      <EvidenceDrawer
        citations={[deletedCit]}
        selectedEvidenceId="E1"
        retrievalResults={[]}
        onSelectCitation={vi.fn()}
      />,
    );

    expect(screen.getByText(/This source document was deleted from the session/i)).toBeInTheDocument();
  });

  it("handles greetings locally and keeps excerpt search available when AI quota is exhausted", () => {
    const onSend = vi.fn().mockResolvedValue(undefined);
    const onSearch = vi.fn().mockResolvedValue(undefined);
    render(
      <ChatWorkspace
        messages={[]}
        totalMessages={0}
        loadingConversation={false}
        sending={false}
        readyDocuments={[READY_DOC]}
        selectedDocIds={[]}
        retrievalMode="hybrid"
        onChangeRetrievalMode={vi.fn()}
        externalConsentGranted={false}
        onRequestConsent={vi.fn()}
        sampleQuestions={[]}
        chatError={null}
        lastFailedQuery={null}
        onSendQuery={onSend}
        onSearchRetrievalOnly={onSearch}
        onLoadMoreMessages={vi.fn()}
        onInspectCitation={vi.fn()}
        onRecreateSession={vi.fn()}
        retrievalOnlyResults={[]}
        sessionMode="personal"
        aiQuestionsUsed={10}
        maxAiQuestions={10}
      />,
    );
    const input = screen.getByRole("textbox", { name: /Ask a question/i });
    const ask = screen.getByRole("button", { name: "Ask" });
    fireEvent.change(input, { target: { value: "hello!" } });
    expect(ask).toBeEnabled();
    fireEvent.click(ask);
    expect(screen.getByText(/No AI question was used/i)).toBeInTheDocument();
    expect(onSend).not.toHaveBeenCalled();

    fireEvent.change(input, { target: { value: "Explain CMM" } });
    expect(ask).toBeDisabled();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Excerpts Only" }));
    expect(onSearch).toHaveBeenCalledWith("Explain CMM");
  });
});
