"use client";

import React, { useId, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, FileText, Loader2, RefreshCw, Trash2, UploadCloud } from "lucide-react";
import { Badge, Button, ConfirmDialog } from "@/components/ui/primitives";
import type { DocumentResponse, SessionResponse } from "@/lib/api/types";
import { cn, formatBytes, formatExpiryWithTimezone } from "@/lib/utils";

const MAX_CLIENT_UPLOAD_BYTES = 10 * 1024 * 1024;

export interface DocumentLibraryProps {
  documents: DocumentResponse[];
  session: SessionResponse | null;
  selectedDocIds: string[];
  onToggleSelectDoc: (docId: string) => void;
  onUploadFile: (file: File, onProgress: (pct: number) => void) => Promise<void>;
  onIndexDocument: (docId: string) => Promise<void>;
  onDeleteDocument: (docId: string) => Promise<void>;
  indexingDocIds: string[];
  onSwitchToPersonal?: () => void;
  switchDisabled?: boolean;
}

function statusBadgeTone(status: DocumentResponse["status"]) {
  switch (status) {
    case "ready":
      return "success";
    case "failed":
      return "danger";
    case "indexing":
    case "parsing":
      return "indigo";
    default:
      return "neutral";
  }
}

export function DocumentLibrary({
  documents,
  session,
  selectedDocIds,
  onToggleSelectDoc,
  onUploadFile,
  onIndexDocument,
  onDeleteDocument,
  indexingDocIds,
  onSwitchToPersonal,
  switchDisabled = false,
}: DocumentLibraryProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const inputId = useId();
  const [dragActive, setDragActive] = useState(false);
  const [uploadPercent, setUploadPercent] = useState<number | null>(null);
  const [clientError, setClientError] = useState<string | null>(null);
  const [failedFile, setFailedFile] = useState<File | null>(null);
  const [docPendingDelete, setDocPendingDelete] = useState<DocumentResponse | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);

  const maxUploadBytes = session?.max_upload_bytes ?? MAX_CLIENT_UPLOAD_BYTES;
  const maxPdfPages = session?.max_pdf_pages ?? 100;
  const maxChunksPerDoc = session?.max_chunks_per_doc ?? 600;
  const isPersonalMode = session?.mode === "personal";
  const uploadsBlocked = Boolean(session?.public_demo_only || session?.mode === "demo");
  const quotaReached = Boolean(session && session.document_count >= session.max_documents);
  const storageRemaining = session ? Math.max(0, session.max_storage_bytes - session.storage_used_bytes) : 0;
  const uploadDisabled = !session || uploadsBlocked || quotaReached || storageRemaining === 0 || uploadPercent !== null || indexingDocIds.length > 0;

  const handleSelectedFile = async (file: File | undefined) => {
    if (!file || uploadDisabled) return;
    setClientError(null);
    setFailedFile(null);

    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setClientError("Only .pdf files are supported. Scanned images require selectable PDF text.");
      return;
    }
    if (file.size === 0) {
      setClientError("Selected PDF file is empty (0 bytes).");
      return;
    }
    if (file.size > maxUploadBytes) {
      setClientError(`File exceeds the ${formatBytes(maxUploadBytes)} upload limit.`);
      return;
    }

    if (file.size > storageRemaining) {
      setClientError(`Only ${formatBytes(storageRemaining)} of workspace storage remains. Delete an unneeded document or choose a smaller PDF.`);
      return;
    }

    setUploadPercent(0);
    try {
      await onUploadFile(file, (pct) => setUploadPercent(pct));
    } catch (err) {
      setFailedFile(file);
      setClientError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setUploadPercent(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const confirmDelete = async () => {
    if (!docPendingDelete) return;
    setDeleteBusy(true);
    try {
      await onDeleteDocument(docPendingDelete.id);
      setDocPendingDelete(null);
    } finally {
      setDeleteBusy(false);
    }
  };

  return (
    <section aria-labelledby="doc-library-heading" className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 id="doc-library-heading" className="text-xs font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
          Documents
        </h2>
        {session && (
          <span className="text-xs text-[var(--text-secondary)]">
            {session.document_count}/{session.max_documents} · {formatBytes(session.storage_used_bytes)}
            /{formatBytes(session.max_storage_bytes)}
          </span>
        )}
      </div>

      {/* Drag & drop + native accessible file input (disabled cleanly in demo mode) */}
      {!session ? (
        <p role="status" className="text-xs text-[var(--text-secondary)]">Loading workspace limits…</p>
      ) : uploadsBlocked ? (
        <div
          role="note"
          className="rounded-xl border border-amber-300/70 bg-amber-50/70 p-3 text-xs text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200 leading-relaxed"
        >
          <strong>Public Demo Mode:</strong>{" "}
          {session?.personal_workspace_enabled
            ? "This demo session uses four sample PDFs. To upload your own PDFs, switch to a new personal workspace."
            : "This deployment supports the four curated sample PDFs. Personal uploads are currently unavailable."}
          {session.mode === "demo" && session.personal_workspace_enabled && onSwitchToPersonal && (
            <Button
              variant="outline"
              size="sm"
              disabled={switchDisabled}
              onClick={onSwitchToPersonal}
              className="mt-2 w-full"
            >
              Study My Documents
            </Button>
          )}
        </div>
      ) : (
        <div
          onDragOver={(e) => {
            e.preventDefault();
            if (!uploadDisabled) setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            if (!uploadDisabled) void handleSelectedFile(e.dataTransfer.files?.[0]);
          }}
          className={cn(
            "rounded-xl border border-dashed p-3 text-center transition-colors",
            dragActive
              ? "border-[var(--accent-primary)] bg-[var(--accent-soft)]"
              : "border-[var(--border-subtle)] bg-[var(--bg-canvas)]",
          )}
        >
          <input
            ref={fileInputRef}
            id={inputId}
            type="file"
            accept=".pdf,application/pdf"
            className="sr-only"
            disabled={uploadDisabled}
            onChange={(e) => void handleSelectedFile(e.target.files?.[0])}
          />
          <label htmlFor={inputId} className={cn("flex flex-col items-center gap-1 py-1", uploadDisabled ? "cursor-not-allowed opacity-60" : "cursor-pointer")}>
            <UploadCloud className="h-5 w-5 text-[var(--accent-primary)]" aria-hidden="true" />
            <span className="text-xs font-medium text-[var(--text-primary)]">
              {quotaReached ? "Document limit reached" : storageRemaining === 0 ? "Storage limit reached" : uploadPercent !== null || indexingDocIds.length > 0 ? "Processing document…" : <>Drop PDF here or <span className="text-[var(--accent-primary)] underline">browse</span></>}
            </span>
            <span className="text-[11px] text-[var(--text-secondary)]">
              Digital PDF · Max {formatBytes(maxUploadBytes)} · {maxPdfPages} pages · {maxChunksPerDoc} chunks
            </span>
          </label>

          {isPersonalMode && (
            <p className="mt-1.5 text-[10px] text-[var(--text-secondary)] leading-snug">
              Expires {formatExpiryWithTimezone(session.expires_at)} · Do not upload confidential files.
            </p>
          )}

          {(quotaReached || storageRemaining === 0) && (
            <p role="status" className="mt-2 text-[11px] text-[var(--text-secondary)]">Delete a document to free space before uploading another PDF.</p>
          )}
          {uploadPercent !== null && (
            <div className="mt-2 space-y-1">
              <div className="flex justify-between text-[11px] text-[var(--text-secondary)]">
                <span>{uploadPercent < 100 ? "Uploading PDF..." : "Extracting text & chunks..."}</span>
                <span>{uploadPercent}%</span>
              </div>
              <progress value={uploadPercent} max={100} className="w-full h-1.5 rounded overflow-hidden" />
            </div>
          )}
        </div>
      )}

      {clientError && (
        <div
          role="alert"
          className="space-y-2 rounded-lg border border-red-300 bg-red-50 px-2.5 py-2 text-xs text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200"
        >
          <div className="flex items-start gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{clientError}</span>
          </div>
          {failedFile && (
            <Button
              variant="outline"
              size="sm"
              className="w-full"
              disabled={uploadDisabled}
              onClick={() => void handleSelectedFile(failedFile)}
            >
              <RefreshCw className="h-3 w-3" aria-hidden="true" />
              Retry Upload ({failedFile.name})
            </Button>
          )}
        </div>
      )}

      {documents.length === 0 ? (
        <p className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-xs text-[var(--text-secondary)] leading-relaxed">
          {uploadsBlocked
            ? "No demo documents loaded yet."
            : "No PDFs added yet. Upload a digital PDF above — once indexed as ready, ask grounded questions or search excerpts."}
        </p>
      ) : (
        <ul className="space-y-2">
          {documents.map((doc) => {
            const isSelected = selectedDocIds.includes(doc.id);
            const isBusyIndexing = indexingDocIds.includes(doc.id) || doc.status === "indexing";
            const isReady = doc.status === "ready";
            const canIndex = doc.status === "parsed" || (doc.status === "failed" && doc.failure_stage === "indexing");

            return (
              <li
                key={doc.id}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-2.5 text-xs space-y-2"
              >
                <div className="flex items-start gap-2">
                  <input
                    type="checkbox"
                    aria-label={`Include ${doc.filename} in chat scope`}
                    checked={isSelected}
                    disabled={!isReady}
                    onChange={() => onToggleSelectDoc(doc.id)}
                    className="mt-0.5 h-4 w-4 rounded border-[var(--border-subtle)] accent-[var(--accent-primary)] disabled:opacity-40"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--text-secondary)]" aria-hidden="true" />
                      <span className="truncate font-medium text-[var(--text-primary)]" title={doc.filename}>
                        {doc.filename}
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-secondary)]">
                      <Badge tone={statusBadgeTone(doc.status)}>
                        {isReady && <CheckCircle2 className="h-3 w-3" aria-hidden="true" />}
                        {isBusyIndexing && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
                        <span>{isBusyIndexing ? "indexing" : doc.status}</span>
                      </Badge>
                      <span>{formatBytes(doc.file_size_bytes)}</span>
                      {doc.page_count !== null && <span>{doc.page_count}p</span>}
                      {doc.chunk_count > 0 && <span>{doc.chunk_count} chunks</span>}
                    </div>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-label={`Delete ${doc.filename}`}
                    onClick={() => setDocPendingDelete(doc)}
                    className="text-[var(--text-secondary)] hover:text-red-600"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                </div>

                {doc.status === "failed" && (
                  <p className="rounded bg-red-50 dark:bg-red-950/40 px-2 py-1.5 text-[11px] text-red-700 dark:text-red-300">
                    {doc.error_code === "OCR_REQUIRED"
                      ? "Scanned / image-only PDF rejected (OCR_REQUIRED). Upload a digital text PDF."
                      : doc.error_message || "Document processing failed."}
                  </p>
                )}

                {canIndex && (
                  <Button
                    variant="secondary"
                    size="sm"
                    className="w-full"
                    disabled={isBusyIndexing}
                    onClick={() => void onIndexDocument(doc.id)}
                  >
                    <RefreshCw className="h-3 w-3" aria-hidden="true" />
                    {doc.status === "failed" ? "Retry Indexing" : "Build Search Index"}
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <ConfirmDialog
        open={docPendingDelete !== null}
        title="Delete document?"
        description={
          docPendingDelete
            ? `Delete "${docPendingDelete.filename}"? Its indexed chunks and vectors will be removed, and any assistant answers citing it will be conservatively redacted.`
            : ""
        }
        confirmLabel="Delete Document"
        destructive
        busy={deleteBusy}
        onConfirm={() => void confirmDelete()}
        onCancel={() => setDocPendingDelete(null)}
      />
    </section>
  );
}
