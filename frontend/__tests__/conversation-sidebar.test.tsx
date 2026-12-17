import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConversationSidebar } from "@/components/features/conversation-sidebar";
import type { ConversationSummaryResponse } from "@/lib/api/types";

describe("ConversationSidebar deletion and session reset", () => {
  it("requires confirmation before deleting conversation or resetting session", async () => {
    const onDelete = vi.fn().mockResolvedValue(undefined);
    const onReset = vi.fn().mockResolvedValue(undefined);
    const convs: ConversationSummaryResponse[] = [
      {
        id: "conv-1",
        title: "RRF Discussion",
        chat_mode: "documents",
        selected_document_ids: [],
        message_count: 4,
        created_at: "2026-12-15T07:00:00Z",
        updated_at: "2026-12-15T07:05:00Z",
      },
    ];

    render(
      <ConversationSidebar
        conversations={convs}
        activeConversationId="conv-1"
        session={{
          session_id: "sess-1",
          mode: "demo",
          expires_at: "2026-12-16T07:00:00Z",
          csrf_token: "csrf",
          document_count: 1,
          storage_used_bytes: 1024,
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
        }}
        onSelectConversation={vi.fn()}
        onCreateConversation={vi.fn()}
        onDeleteConversation={onDelete}
        onResetSession={onReset}
        creatingConv={false}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Delete conversation RRF Discussion/i }));
    expect(screen.getByText(/Delete conversation\?/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete Conversation" }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith("conv-1"));
    await waitFor(() => expect(screen.queryByText(/Delete conversation\?/i)).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /Reset Session & Clear Data/i }));
    expect(screen.getByText(/Reset anonymous session\?/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reset & Clear All" }));
    await waitFor(() => expect(onReset).toHaveBeenCalledTimes(1));
  });

  it("keeps dialog open with an explicit alert if server session deletion fails", async () => {
    const onResetFail = vi
      .fn()
      .mockRejectedValue(new Error("Failed to delete server session data. Please retry."));

    render(
      <ConversationSidebar
        conversations={[]}
        activeConversationId={null}
        session={{
          session_id: "sess-1",
          mode: "demo",
          expires_at: "2026-12-16T07:00:00Z",
          csrf_token: "csrf",
          document_count: 1,
          storage_used_bytes: 1024,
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
        }}
        onSelectConversation={vi.fn()}
        onCreateConversation={vi.fn()}
        onDeleteConversation={vi.fn()}
        onResetSession={onResetFail}
        creatingConv={false}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Reset Session & Clear Data/i }));
    fireEvent.click(screen.getByRole("button", { name: "Reset & Clear All" }));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(/Failed to delete server session data/i),
    );
    expect(screen.getByText(/Reset anonymous session\?/i)).toBeInTheDocument();
  });
});
