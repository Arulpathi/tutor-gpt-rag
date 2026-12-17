"use client";

import React, { useEffect, useId, useRef, useState } from "react";
import { ShieldAlert, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/primitives";

export interface ConsentDialogProps {
  open: boolean;
  generalMode?: boolean;
  allowFallback?: boolean;
  onChangeFallback?: (value: boolean) => void;
  onAccept: () => void;
  onUseRetrievalOnly: () => void;
  onClose: () => void;
}

export function ConsentDialog(props: ConsentDialogProps) {
  if (!props.open) return null;
  return <ConsentDialogInner {...props} />;
}

function ConsentDialogInner({
  onAccept,
  generalMode = false,
  allowFallback = true,
  onChangeFallback,
  onUseRetrievalOnly,
  onClose,
}: ConsentDialogProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const checkboxId = useId();
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    const el = dialogRef.current;
    if (!el || el.open) return;
    if (typeof el.showModal === "function") {
      el.showModal();
    } else {
      el.setAttribute("open", "");
    }
    return () => {
      if (el.open) {
        if (typeof el.close === "function") {
          el.close();
        } else {
          el.removeAttribute("open");
        }
      }
    };
  }, []);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="m-auto w-[min(34rem,calc(100vw-2rem))] rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 text-[var(--text-primary)] shadow-2xl"
    >
      <div className="flex items-start gap-3">
        <div className="rounded-lg bg-[var(--accent-soft)] p-2 text-[var(--accent-soft-text)]">
          <ShieldAlert className="h-5 w-5" aria-hidden="true" />
        </div>
        <div>
          <h1 id={titleId} className="text-base font-semibold">
            External LLM Processing Disclosure &amp; Consent
          </h1>
          <p className="mt-1 text-xs text-[var(--text-secondary)]">
            {generalMode ? "Review how general chat prompts are processed before enabling AI." : "Review how document excerpts are processed before enabling AI answer synthesis."}
          </p>
        </div>
      </div>

      {generalMode ? (
        <div className="mt-4 space-y-3 rounded-lg border border-[var(--border-subtle)] p-3.5 text-xs text-[var(--text-secondary)]">
          <p>Your general questions and recent general-chat history may be sent to Cloudflare Workers AI. Uploaded PDFs, retrieved excerpts and document-chat history are excluded. General answers are not source-verified.</p>
          <p>Do not enter sensitive or confidential information. Resetting TutorGPT removes local session data but cannot retract content already sent to external providers.</p>
          <label className="flex items-start gap-2"><input type="checkbox" checked={allowFallback} onChange={(e) => onChangeFallback?.(e.target.checked)} /> Allow a limited Groq fallback if Cloudflare is unavailable.</label>
        </div>
      ) : <ul className="mt-4 space-y-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)] p-3.5 text-xs text-[var(--text-secondary)] leading-relaxed">
        <li>
          <strong className="text-[var(--text-primary)]">Local embeddings:</strong> Vector
          embeddings (<code className="font-mono">BAAI/bge-small-en-v1.5</code>) are computed
          locally inside the TutorGPT backend.
        </li>
        <li>
          <strong className="text-[var(--text-primary)]">External synthesis:</strong> When AI
          chat runs in <code className="font-mono">groq</code> mode, your question, retrieved
          document excerpts, and non-redacted recent history are sent to Groq&apos;s API.
        </li>
        <li>
          <strong className="text-[var(--text-primary)]">Temporary workspace:</strong> PDF text chunks are stored for your active
          session. Personal sessions expire at the displayed time and data is cleaned up when the server
          is running. Reset Session deletes your active workspace, but cannot erase data already
          sent to Groq. Do not upload confidential, personal, or sensitive documents.
        </li>
      </ul>}

      <label
        htmlFor={checkboxId}
        className="mt-4 flex cursor-pointer items-start gap-2.5 text-sm text-[var(--text-primary)]"
      >
        <input
          id={checkboxId}
          type="checkbox"
          checked={checked}
          onChange={(e) => setChecked(e.target.checked)}
          className="mt-1 h-4 w-4 rounded border-[var(--border-subtle)] accent-[var(--accent-primary)]"
        />
        <span>
          {generalMode ? "I consent to external processing of my general chat prompts by Cloudflare and, if enabled above, Groq. I will not submit confidential data." : "I acknowledge that selected document excerpts and chat prompts may be transmitted to an external LLM provider (Groq) for answer generation, and this workspace contains no confidential data."}
        </span>
      </label>

      <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        {!generalMode && <Button variant="outline" onClick={onUseRetrievalOnly}>
          Decline — Use Retrieval-Only Search
        </Button>}
        <Button
          variant="primary"
          disabled={!checked}
          onClick={onAccept}
        >
          <ShieldCheck className="h-4 w-4" aria-hidden="true" />
          Accept &amp; Enable AI Chat
        </Button>
      </div>
    </dialog>
  );
}
