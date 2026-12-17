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
          mode: "demo",
          expires_at: "2026-12-16T10:00:00Z",
          csrf_token: "csrf",
          document_count: 0,
          storage_used_bytes: 0,
          max_documents: 5,
          max_storage_bytes: 26214400,
          max_upload_bytes: 4194304,
          max_pdf_pages: 100,
          max_chunks_per_doc: 600,
          general_ai_questions_used: 0,
          max_general_ai_questions: 30,
          ai_questions_used: 0,
          max_ai_questions: 20,
          public_demo_only: true,
          personal_workspace_enabled: false,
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
    expect(screen.getByText(/Personal uploads are currently unavailable/i)).toBeInTheDocument();
    expect(screen.queryByText(/Drop PDF here/i)).toBeNull();
  });

  it("displays personal workspace quotas and offers retry on failed upload", async () => {
    let attempts = 0;
    const onUploadFile = vi.fn(async () => {
      attempts += 1;
      if (attempts === 1) {
        throw new Error("The document processor is busy with another PDF right now.");
      }
    });

    render(
      <DocumentLibrary
        documents={[]}
        session={{
          session_id: "sess-personal",
          mode: "personal",
          expires_at: "2026-12-17T02:00:00Z",
          csrf_token: "csrf",
          document_count: 0,
          storage_used_bytes: 0,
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
        }}
        selectedDocIds={[]}
        onToggleSelectDoc={vi.fn()}
        onUploadFile={onUploadFile}
        onIndexDocument={vi.fn()}
        onDeleteDocument={vi.fn()}
        indexingDocIds={[]}
      />,
    );

    expect(screen.getByText(/20 pages · 40 chunks/i)).toBeInTheDocument();
    expect(screen.getByText(/Do not upload confidential files/i)).toBeInTheDocument();

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const validFile = new File(["%PDF-1.4\nStudy"], "study.pdf", { type: "application/pdf" });
    fireEvent.change(fileInput, { target: { files: [validFile] } });

    const retryBtn = await screen.findByRole("button", { name: /Retry Upload \(study\.pdf\)/i });
    fireEvent.click(retryBtn);

    await waitFor(() => expect(onUploadFile).toHaveBeenCalledTimes(2));
  });
});

it("prevents upload when the current session has reached its document limit", () => {
  const onUploadFile = vi.fn();
  render(
    <DocumentLibrary
      documents={[]}
      session={{
        session_id: "sess-personal-full",
        mode: "personal",
        expires_at: "2026-12-17T08:00:00Z",
        csrf_token: "csrf",
        document_count: 4,
        storage_used_bytes: 4000000,
        max_documents: 4,
        max_storage_bytes: 12582912,
        max_upload_bytes: 3145728,
        max_pdf_pages: 30,
        max_chunks_per_doc: 60,
        general_ai_questions_used: 0,
        max_general_ai_questions: 30,
        ai_questions_used: 0,
        max_ai_questions: 10,
        public_demo_only: false,
        personal_workspace_enabled: true,
      }}
      selectedDocIds={[]}
      onToggleSelectDoc={vi.fn()}
      onUploadFile={onUploadFile}
      onIndexDocument={vi.fn()}
      onDeleteDocument={vi.fn()}
      indexingDocIds={[]}
    />,
  );
  expect(screen.getByText(/Document limit reached/i)).toBeInTheDocument();
  expect(screen.getByText(/Delete a document to free space/i)).toBeInTheDocument();
  const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
  expect(fileInput).toBeDisabled();
  fireEvent.change(fileInput, {
    target: { files: [new File(["%PDF-1.4"], "extra.pdf", { type: "application/pdf" })] },
  });
  expect(onUploadFile).not.toHaveBeenCalled();
});
