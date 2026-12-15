"use client";

import React from "react";
import { AlertTriangle, BookOpen, FileWarning, Info, X } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import type { RetrievedEvidenceItem, VerifiedCitation } from "@/lib/api/types";

export interface EvidenceDrawerProps {
  citations: VerifiedCitation[];
  selectedEvidenceId: string | null;
  retrievalResults: RetrievedEvidenceItem[];
  onSelectCitation: (citation: VerifiedCitation) => void;
  onClose?: () => void;
}

export function EvidenceDrawer({
  citations,
  selectedEvidenceId,
  retrievalResults,
  onSelectCitation,
  onClose,
}: EvidenceDrawerProps) {
  const activeCitation =
    citations.find((c) => c.evidence_id === selectedEvidenceId) ?? citations[0] ?? null;

  return (
    <div className="flex h-full flex-col bg-[var(--bg-surface)] text-[var(--text-primary)]">
      <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
        <div className="flex items-center gap-2">
          <BookOpen className="h-4 w-4 text-[var(--accent-primary)]" aria-hidden="true" />
          <h2 className="text-sm font-semibold">Source Evidence</h2>
        </div>
        {onClose && (
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close evidence drawer">
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {activeCitation ? (
          <>
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3.5 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Badge tone={activeCitation.source_deleted ? "danger" : "indigo"}>
                  {activeCitation.evidence_id}
                </Badge>
                <span className="text-xs font-medium text-[var(--text-secondary)]">
                  Page {activeCitation.page_number}
                </span>
              </div>

              <div className="text-xs font-medium break-all text-[var(--text-primary)]">
                {activeCitation.filename}
              </div>

              {activeCitation.source_deleted ? (
                <div className="flex items-start gap-2 rounded-lg border border-red-300 bg-red-50 p-2.5 text-xs text-red-800 dark:border-red-800 dark:bg-red-950/40 dark:text-red-200">
                  <FileWarning className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
                  <span>
                    {activeCitation.excerpt || "[Source document deleted]"} — This source document
                    was deleted from the session.
                  </span>
                </div>
              ) : (
                <blockquote className="rounded-lg border-l-2 border-[var(--accent-primary)] bg-[var(--bg-surface)] p-3 text-xs leading-relaxed text-[var(--text-primary)] whitespace-pre-wrap break-words">
                  {activeCitation.excerpt}
                </blockquote>
              )}

              <details className="text-[11px] text-[var(--text-secondary)] pt-1">
                <summary className="cursor-pointer select-none hover:text-[var(--text-primary)]">
                  Technical metadata
                </summary>
                <div className="mt-1.5 font-mono text-[10px] space-y-0.5 break-all">
                  <div>Chunk UID: {activeCitation.chunk_uid}</div>
                  <div>
                    Offsets: {activeCitation.char_start}–{activeCitation.char_end}
                  </div>
                </div>
              </details>
            </div>

            {citations.length > 1 && (
              <div className="space-y-1.5">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
                  All Citations in Response ({citations.length})
                </h3>
                <ul className="space-y-1.5">
                  {citations.map((cit) => {
                    const isActive = cit.evidence_id === activeCitation.evidence_id;
                    return (
                      <li key={`${cit.evidence_id}-${cit.chunk_id}`}>
                        <button
                          type="button"
                          onClick={() => onSelectCitation(cit)}
                          className={`w-full rounded-lg border px-2.5 py-2 text-left text-xs transition-colors cursor-pointer ${
                            isActive
                              ? "border-[var(--accent-primary)] bg-[var(--accent-soft)]"
                              : "border-[var(--border-subtle)] bg-[var(--bg-canvas)] hover:bg-[var(--bg-muted)]"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-[var(--accent-soft-text)]">
                              [{cit.evidence_id}] {cit.filename}
                            </span>
                            <span className="text-[11px] text-[var(--text-secondary)]">
                              p.{cit.page_number}
                            </span>
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </>
        ) : retrievalResults.length > 0 ? (
          <div className="space-y-2.5">
            <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
              <Info className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Retrieval-Only Excerpts ({retrievalResults.length})</span>
            </div>
            {retrievalResults.map((item) => (
              <div
                key={item.chunk_id}
                className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 space-y-1.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2 font-medium">
                  <span className="truncate">{item.filename}</span>
                  <span className="font-mono text-[11px] text-[var(--text-secondary)]">
                    #{item.rank} · p.{item.page_number}
                  </span>
                </div>
                <p className="text-[var(--text-secondary)] leading-relaxed whitespace-pre-wrap break-words">
                  {item.text}
                </p>
              </div>
            ))}
          </div>
        ) : (
          <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4 text-xs text-[var(--text-secondary)] leading-relaxed">
            Click any citation badge (<code className="font-mono">[E1]</code>) inside an assistant
            response to inspect its canonical PostgreSQL filename, page number, character offsets,
            and verified supporting excerpt.
          </div>
        )}

        <div className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)] p-3 text-[11px] text-[var(--text-secondary)] flex items-start gap-2 leading-relaxed">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" aria-hidden="true" />
          <span>
            Deterministic checks verify evidence IDs, verbatim quote occurrence, and PostgreSQL
            session ownership—they do not guarantee semantic entailment across an entire prose
            claim.
          </span>
        </div>
      </div>
    </div>
  );
}
