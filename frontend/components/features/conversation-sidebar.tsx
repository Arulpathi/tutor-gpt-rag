"use client";

import React, { useState } from "react";
import { BookOpen, MessageSquare, Plus, RotateCcw, Search, Trash2 } from "lucide-react";
import { Button, ConfirmDialog } from "@/components/ui/primitives";
import type { ConversationSummaryResponse, SessionResponse } from "@/lib/api/types";
import { cn, formatExpiryWithTimezone, formatRelativeTime } from "@/lib/utils";

export interface ConversationSidebarProps {
  conversations: ConversationSummaryResponse[];
  activeConversationId: string | null;
  session: SessionResponse | null;
  onSelectConversation: (id: string) => void;
  onCreateConversation: () => Promise<void>;
  onDeleteConversation: (id: string) => Promise<void>;
  onResetSession: () => Promise<void>;
  creatingConv: boolean;
}

export function ConversationSidebar({
  conversations,
  activeConversationId,
  session,
  onSelectConversation,
  onCreateConversation,
  onDeleteConversation,
  onResetSession,
  creatingConv,
}: ConversationSidebarProps) {
  const [convPendingDelete, setConvPendingDelete] = useState<ConversationSummaryResponse | null>(
    null,
  );
  const [resetOpen, setResetOpen] = useState(false);
  const [search, setSearch] = useState("");
  const visibleConversations = conversations.filter(conv=>conv.title.toLowerCase().includes(search.toLowerCase()));
  const [resetError, setResetError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const confirmDeleteConv = async () => {
    if (!convPendingDelete) return;
    setBusy(true);
    try {
      await onDeleteConversation(convPendingDelete.id);
      setConvPendingDelete(null);
    } finally {
      setBusy(false);
    }
  };

  const confirmResetSession = async () => {
    setBusy(true);
    setResetError(null);
    try {
      await onResetSession();
      setResetOpen(false);
    } catch (err) {
      setResetError(
        err instanceof Error
          ? err.message
          : "Failed to delete server session data. Please retry.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="conversations-heading" className="space-y-3 flex flex-col">
      <div className="flex items-center justify-between">
        <h2 id="conversations-heading" className="text-xs font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
          Conversations
        </h2>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void onCreateConversation()}
          disabled={creatingConv}
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          New Chat
        </Button>
      </div>

      {conversations.length > 2 && <label className="flex items-center gap-2 border border-[var(--border-subtle)] rounded-lg px-2 py-1.5 bg-[var(--bg-canvas)]"><Search className="h-4 w-4 text-[var(--text-secondary)]"/><input aria-label="Search conversations" value={search} onChange={e=>setSearch(e.target.value)} className="min-w-0 w-full bg-transparent text-sm" placeholder="Search chats"/></label>}
      {conversations.length === 0 ? (
        <p className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-xs text-[var(--text-secondary)]">
          No conversations yet. Ask a question below or click New Chat.
        </p>
      ) : (
        <ul className="space-y-1.5">
          {visibleConversations.length === 0 && <li className="text-xs text-[var(--text-secondary)]">No matching chats.</li>}
          {visibleConversations.map((conv) => {
            const active = conv.id === activeConversationId;
            return (
              <li key={conv.id} className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => onSelectConversation(conv.id)}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "flex-1 min-w-0 rounded-lg px-2.5 py-2 text-left text-xs transition-colors cursor-pointer",
                    active
                      ? "bg-[var(--accent-soft)] text-[var(--accent-soft-text)] font-medium"
                      : "hover:bg-[var(--bg-muted)] text-[var(--text-primary)]",
                  )}
                >
                  <div className="flex items-center gap-1.5">
                    {conv.chat_mode === "general" ? <MessageSquare className="h-4 w-4 shrink-0 opacity-75" aria-hidden="true"/> : <BookOpen className="h-4 w-4 shrink-0 opacity-75" aria-hidden="true"/>}
                    <span className="truncate">{conv.title}</span>
                  </div>
                  <div className="mt-0.5 text-[10px] text-[var(--text-secondary)]">
                    {conv.message_count} msgs · {formatRelativeTime(conv.updated_at)}
                  </div>
                </button>
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={`Delete conversation ${conv.title}`}
                  onClick={() => setConvPendingDelete(conv)}
                  className="text-[var(--text-secondary)] hover:text-red-600 shrink-0"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </li>
            );
          })}
        </ul>
      )}

      {session && (
        <div className="mt-4 pt-3 border-t border-[var(--border-subtle)] space-y-2 text-[11px] text-[var(--text-secondary)]">
          <div className="flex items-center justify-between gap-2">
            <span>Session expires</span>
            <time
              dateTime={session.expires_at}
              title={session.expires_at}
              className="font-mono text-right"
            >
              {formatExpiryWithTimezone(session.expires_at)}
            </time>
          </div>
          <Button
            variant="ghost"
            size="sm"
            className="w-full justify-start text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30"
            onClick={() => {
              setResetError(null);
              setResetOpen(true);
            }}
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Reset Session &amp; Clear Data
          </Button>
        </div>
      )}

      <ConfirmDialog
        open={convPendingDelete !== null}
        title="Delete conversation?"
        description={
          convPendingDelete
            ? `Permanently delete "${convPendingDelete.title}" and all its persisted messages?`
            : ""
        }
        confirmLabel="Delete Conversation"
        destructive
        busy={busy}
        onConfirm={() => void confirmDeleteConv()}
        onCancel={() => setConvPendingDelete(null)}
      />

      <ConfirmDialog
        open={resetOpen}
        title="Reset anonymous session?"
        description="This immediately deletes your active session cookie, uploaded documents, indexed vectors, and conversation history on the server."
        confirmLabel="Reset & Clear All"
        destructive
        busy={busy}
        errorMessage={resetError}
        onConfirm={() => void confirmResetSession()}
        onCancel={() => {
          setResetError(null);
          setResetOpen(false);
        }}
      />
    </section>
  );
}
