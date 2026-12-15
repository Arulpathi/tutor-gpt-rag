import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { DocumentLibrary } from "@/components/features/document-library";
import type { DocumentResponse } from "@/lib/api/types";

const BASE_DOC: Omit<DocumentResponse, "id" | "filename" | "status"> = {
  content_type: "application/pdf",
  content_sha256: "a".repeat(64),
  file_size_bytes: 2048,
  page_count: 3,
  extracted_char_count: 1500,
  chunk_count: 4,
  indexed_chunk_count: 0,
  embedding_model: null,
  embedding_version: null,
  indexed_at: null,
  failure_stage: null,
  error_code: null,
  error_message: null,
  created_at: "2026-12-15T07:00:00Z",
  updated_at: "2026-12-15T07:00:00Z",
};

describe("DocumentLibrary lifecycle and deletion confirmation", () => {
  it("renders lifecycle badges, OCR_REQUIRED message, retry button, and delete confirmation", async () => {
    const onDelete = vi.fn().mockResolvedValue(undefined);
    const onIndex = vi.fn().mockResolvedValue(undefined);
    const docs: DocumentResponse[] = [
      { ...BASE_DOC, id: "doc-1", filename: "notes.pdf", status: "ready", indexed_chunk_count: 4 },
      { ...BASE_DOC, id: "doc-2", filename: "parsed_only.pdf", status: "parsed" },
      {
        ...BASE_DOC,
        id: "doc-3",
        filename: "scan.pdf",
        status: "failed",
        failure_stage: "parsing",
        error_code: "OCR_REQUIRED",
        error_message: "Scanned PDF detected.",
      },
      {
        ...BASE_DOC,
        id: "doc-4",
        filename: "qdrant_down.pdf",
        status: "failed",
        failure_stage: "indexing",
        error_code: "QDRANT_UNAVAILABLE",
      },
    ];

    render(
      <DocumentLibrary
        documents={docs}
        session={null}
        selectedDocIds={["doc-1"]}
        onToggleSelectDoc={vi.fn()}
        onUploadFile={vi.fn()}
        onIndexDocument={onIndex}
        onDeleteDocument={onDelete}
        indexingDocIds={[]}
      />,
    );

    expect(screen.getByText("ready")).toBeInTheDocument();
    expect(screen.getByText("parsed")).toBeInTheDocument();
    expect(screen.getByText(/OCR_REQUIRED/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Build Search Index/i }));
    expect(onIndex).toHaveBeenCalledWith("doc-2");

    fireEvent.click(screen.getByRole("button", { name: /Retry Indexing/i }));
    expect(onIndex).toHaveBeenCalledWith("doc-4");

    fireEvent.click(screen.getByRole("button", { name: "Delete notes.pdf" }));
    expect(screen.getByText(/Delete document\?/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete Document" }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith("doc-1"));
    await waitFor(() => expect(screen.queryByText(/Delete document\?/i)).not.toBeInTheDocument());
  });

  it("shows explicit synthetic-demo-only restriction when session.public_demo_only is true", () => {
    render(
      <DocumentLibrary
        documents={[]}
        session={{
          session_id: "sess-demo",
          expires_at: "2026-12-16T10:00:00Z",
          csrf_token: "csrf",
          document_count: 0,
          storage_used_bytes: 0,
          max_documents: 5,
          max_storage_bytes: 26214400,
          max_upload_bytes: 4194304,
          public_demo_only: true,
        }}
        selectedDocIds={[]}
        onToggleSelectDoc={vi.fn()}
        onUploadFile={vi.fn()}
        onIndexDocument={vi.fn()}
        onDeleteDocument={vi.fn()}
        indexingDocIds={[]}
      />,
    );

    expect(screen.getByText(/Public Demo Mode:/i)).toBeInTheDocument();
    expect(screen.getByText(/PUBLIC_DEMO_ONLY_MODE=true/i)).toBeInTheDocument();
    expect(screen.queryByText(/Drop PDF here/i)).toBeNull();
  });
});
