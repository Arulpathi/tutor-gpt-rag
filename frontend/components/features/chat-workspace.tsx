"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowUp,
  BookOpen,
  Download,
  Languages,
  Sparkles,
  AlertCircle,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  RefreshCw,
  Search,
  ShieldCheck,
  ShieldOff,
} from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import { SafeMarkdown } from "@/components/features/safe-markdown";
import { parseStudyCards, StudyPractice } from "./study-practice";
import type {
  ConversationMessageResponse,
  DocumentResponse,
  RetrievalMode,
  RetrievedEvidenceItem,
  VerifiedCitation,
} from "@/lib/api/types";

export interface ChatWorkspaceProps {
  messages: ConversationMessageResponse[];
  chatMode?: "documents" | "general";
  onChangeChatMode?: (mode: "documents" | "general") => void;
  totalMessages: number;
  loadingConversation: boolean;
  sending: boolean;
  pendingPrompt?: string | null;
  streamText?: string;
  answerLanguage?: "auto" | "en" | "ta" | "hi";
  onChangeAnswerLanguage?: (language: "auto" | "en" | "ta" | "hi") => void;
  onExportConversation?: () => Promise<void>;

  readyDocuments: DocumentResponse[];
  selectedDocIds: string[];
  retrievalMode: RetrievalMode;
  onChangeRetrievalMode: (mode: RetrievalMode) => void;
  externalConsentGranted: boolean;
  onRequestConsent: () => void;
  sampleQuestions: string[];
  chatError: { message: string; isSessionExpired: boolean; isRateLimited: boolean } | null;
  lastFailedQuery: string | null;
  onSendQuery: (query: string) => Promise<void>;
  onSearchRetrievalOnly: (query: string) => Promise<void>;
  onLoadMoreMessages: () => Promise<void>;
  onInspectCitation: (citation: VerifiedCitation, allCitations: VerifiedCitation[]) => void;
  onOpenConsentFromFallback?: () => void;
  onRecreateSession: () => Promise<void>;
  retrievalOnlyResults: RetrievedEvidenceItem[];
  sessionMode?: "demo" | "personal";
  aiQuestionsUsed?: number;
  maxAiQuestions?: number;
}

function renderStatusBadge(msg: ConversationMessageResponse) {
  if (msg.retrieval_mode === "general" && msg.answer_status === "answered") {
    return <Badge tone="indigo">General knowledge</Badge>;
  }
  if (msg.error_code === "SOURCE_DELETED_REDACTED") {
    return <Badge tone="danger">Redacted (Source Deleted)</Badge>;
  }
  switch (msg.answer_status) {
    case "answered":
      return <Badge tone="success">Grounded Answer</Badge>;
    case "insufficient_evidence":
      return <Badge tone="warning">Insufficient Evidence</Badge>;
    case "retrieval_only_fallback":
      return <Badge tone="indigo">Retrieval-Only Fallback</Badge>;
    case "provider_error":
      return <Badge tone="danger">Provider Error</Badge>;
    default:
      return null;
  }
}

const GREETING_RE = /^(?:hi|he|hey|hello|good\s+(?:morning|afternoon|evening)|thanks|thank\s+you|வணக்கம்|नमस्ते|namaste|namaskar|vanakkam|vanakam|nandri|நன்றி|धन्यवाद|dhanyavad)\s*[!.?🙏 ]*$/i;

export function ChatWorkspace({
  messages,
  chatMode = "documents",
  onChangeChatMode,
  totalMessages,
  loadingConversation,
  sending,
  pendingPrompt,
  streamText = "",
  answerLanguage = "auto",
  onChangeAnswerLanguage,
  onExportConversation,
  readyDocuments,
  selectedDocIds,
  retrievalMode,
  onChangeRetrievalMode,
  externalConsentGranted,
  onRequestConsent,
  sampleQuestions,
  chatError,
  lastFailedQuery,
  onSendQuery,
  onSearchRetrievalOnly,
  onLoadMoreMessages,
  onInspectCitation,
  onRecreateSession,
  sessionMode = "demo",
  aiQuestionsUsed = 0,
  maxAiQuestions = 20,
}: ChatWorkspaceProps) {
  const [draft, setDraft] = useState("");
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [openDiagIds, setOpenDiagIds] = useState<Record<string, boolean>>({});
  const [searchingRetrievalOnly, setSearchingRetrievalOnly] = useState(false);
  const [localGreeting, setLocalGreeting] = useState("");
  const [exportError, setExportError] = useState(false);
  const [exporting, setExporting] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const pinnedBottom = useRef(true);
  useEffect(() => {
    if (pinnedBottom.current) endRef.current?.scrollIntoView?.({block: "end", behavior: "instant"});
  }, [messages, sending, streamText, localGreeting]);


  const isGeneral = chatMode === "general";
  const hasReadyDocs = readyDocuments.length > 0;
  const canAsk = isGeneral || hasReadyDocs;
  const [studyToolsOpen, setStudyToolsOpen] = useState(false);
  const quotaExhausted = aiQuestionsUsed >= maxAiQuestions;
  const draftIsGreeting = GREETING_RE.test(draft.trim());
  const scopeLabel =
    selectedDocIds.length > 0
      ? `${selectedDocIds.length} selected`
      : hasReadyDocs
        ? `All ${readyDocuments.length} indexed`
        : "No indexed documents";

  const submitDraft = async () => {
    const clean = draft.trim();
    if (!clean || sending) return;
    if (GREETING_RE.test(clean)) {
      setDraft("");
      if (isGeneral) { pinnedBottom.current = true; await onSendQuery(clean); }
      else { pinnedBottom.current = true; setLocalGreeting(clean); }
      return;
    }
    if (!canAsk || quotaExhausted) return;
    setLocalGreeting("");
    pinnedBottom.current = true;
    setDraft("");
    await onSendQuery(clean);
  };

  const handleRetrievalSearch = async () => {
    const clean = draft.trim();
    if (!clean || searchingRetrievalOnly) return;
    setSearchingRetrievalOnly(true);
    try {
      await onSearchRetrievalOnly(clean);
    } finally {
      setSearchingRetrievalOnly(false);
    }
  };

  const copyMessage = async (msg: ConversationMessageResponse) => {
    try {
      await navigator.clipboard.writeText(msg.content);
      setCopiedId(msg.id);
      setTimeout(() => setCopiedId((prev) => (prev === msg.id ? null : prev)), 1500);
    } catch {
      // Clipboard API unavailable in restricted headless contexts
    }
  };

  const toggleDiagnostics = (id: string) => {
    setOpenDiagIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--bg-canvas)]">
      {/* Top workspace control bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 sm:px-5 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          {onChangeChatMode && (
            <div className="inline-flex rounded-lg border border-[var(--border-subtle)] p-0.5" aria-label="Chat mode">
              <Button size="sm" variant={isGeneral ? "primary" : "ghost"} disabled={sending} onClick={() => { setDraft(""); setLocalGreeting(""); onChangeChatMode("general"); }}>General Chat</Button>
              <Button size="sm" variant={!isGeneral ? "primary" : "ghost"} disabled={sending} onClick={() => { setDraft(""); setLocalGreeting(""); onChangeChatMode("documents"); }}>Ask PDFs</Button>
            </div>
          )}
          {!isGeneral && <>
          <span className="font-medium text-[var(--text-primary)]">Scope:</span>
          <Badge tone={hasReadyDocs ? "neutral" : "warning"}>{scopeLabel}</Badge>
          <label htmlFor="retrieval-mode-select" className="sr-only">
            Retrieval Mode
          </label>
          <select
            id="retrieval-mode-select"
            value={retrievalMode}
            onChange={(e) => onChangeRetrievalMode(e.target.value as RetrievalMode)}
            aria-label="Retrieval Mode"
            title="Hybrid combines Dense vector search + BM25 via RRF (k=60). Dense captures semantic similarity; BM25 captures exact identifiers and numbers."
            className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2 py-1 text-xs text-[var(--text-primary)]"
          >
            <option value="hybrid">Hybrid (RRF k=60)</option>
            <option value="dense">Dense Only</option>
            <option value="bm25">BM25 Lexical</option>
          </select>
          </>}
          <Button size="sm" variant="ghost" onClick={() => setStudyToolsOpen((v) => !v)} aria-expanded={studyToolsOpen}><BookOpen className="h-4 w-4"/> Study tools</Button>
          <Badge tone={aiQuestionsUsed >= maxAiQuestions ? "warning" : "neutral"}>
            {isGeneral ? "General AI" : "AI Questions"}: {aiQuestionsUsed}/{maxAiQuestions}
          </Badge>
        </div>

        <div className="flex flex-wrap items-center gap-2">
        {onChangeAnswerLanguage && <label className="flex items-center gap-1 rounded-lg border border-[var(--border-subtle)] px-2 py-1.5" title="Answer language; source quotes remain in their original language">
          <Languages className="h-4 w-4" aria-hidden="true"/>
          <select aria-label="Answer language" title="Choose the language for AI answers. Source quotes stay in the original language." value={answerLanguage} onChange={e=>onChangeAnswerLanguage(e.target.value as "auto"|"en"|"ta"|"hi")} className="bg-transparent text-xs" disabled={sending}>
            <option value="auto">Auto · match question</option><option value="en">English</option><option value="ta">தமிழ்</option><option value="hi">हिन्दी</option>
          </select>
        </label>}
        {onExportConversation && messages.length > 0 && <Button variant="ghost" size="sm" aria-label="Export entire conversation" disabled={exporting || sending} onClick={async () => {
          setExporting(true); setExportError(false);
          try { await onExportConversation(); } catch { setExportError(true); } finally { setExporting(false); }
        }}><Download className="h-4 w-4"/></Button>}
        <button
          type="button"
          onClick={onRequestConsent}
          className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-2.5 py-1 text-xs cursor-pointer hover:bg-[var(--bg-muted)]"
        >
          {externalConsentGranted ? (
            <>
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
              <span>AI Synthesis Consented</span>
            </>
          ) : (
            <>
              <ShieldOff className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" aria-hidden="true" />
              <span>Consent Required for External LLM</span>
            </>
          )}
        </button>
        </div>
      </div>
      {exportError && <p role="alert" className="px-4 py-2 text-xs text-red-600">Unable to export this conversation. Try again before the workspace expires.</p>}

      {isGeneral && <p className="px-4 py-2 text-xs text-[var(--text-secondary)] border-b border-[var(--border-subtle)]">General knowledge, not verified against your PDFs. No document excerpts or document-chat history are shared.</p>}
      {studyToolsOpen && (
        <div className="flex flex-wrap items-center gap-2 px-4 py-2 border-b border-[var(--border-subtle)]">
          {[
            ["Study notes", "Create concise study notes with headings and key points"],
            ["Summary", "Summarize the main concepts and key takeaways"],
            ["Flashcards", "Create five concise study flashcards. Format each on its own line as Q: question | A: answer."],
            ["Practice quiz", "Create five practice questions with answers. Format each on its own line as Q: question | A: answer."],
          ].map(([label, prompt]) => <Button key={label} size="sm" variant="outline" disabled={!canAsk || sending || quotaExhausted} onClick={() => {
            setDraft(isGeneral ? prompt + (messages.length ? "\nUse the topic we are discussing." : "\nTopic: ") : prompt + "\nUse the selected PDFs as sources.");
            document.getElementById("chat-query-input")?.focus();
          }}>{label}</Button>)}
          <span className="text-xs text-[var(--text-secondary)]">Practice cards and quizzes use the generated answer, with no extra AI requests.</span>
        </div>
      )}
      {/* Chat scroll container */}
      <div ref={scrollRef} onScroll={() => {
        const el=scrollRef.current; if(el) pinnedBottom.current=el.scrollHeight-el.scrollTop-el.clientHeight < 100;
      }} className="flex-1 min-h-0 overflow-y-auto px-4 sm:px-6 py-6 space-y-5">
        {totalMessages > messages.length && (
          <div className="flex justify-center">
            <Button variant="outline" size="sm" onClick={() => void onLoadMoreMessages()}>
              Load older messages ({totalMessages - messages.length} remaining)
            </Button>
          </div>
        )}

        {loadingConversation ? (
          <p className="text-xs text-[var(--text-secondary)]">Loading conversation history...</p>
        ) : messages.length === 0 ? (
          <div className="mx-auto mt-[min(7vh,3rem)] max-w-2xl p-3 sm:p-6 space-y-6">
            <div className="text-center">
              <div className="mx-auto mb-5 grid h-14 w-14 place-items-center rounded-2xl bg-[var(--accent-soft)] text-[var(--accent-soft-text)]"><Sparkles className="h-7 w-7"/></div>
              <h2 className="text-2xl sm:text-3xl font-semibold tracking-tight">
                {isGeneral ? "What would you like to learn today?"
                  : hasReadyDocs
                  ? "Ask grounded questions across indexed PDFs"
                  : sessionMode === "personal"
                    ? "Upload and index a PDF to start studying"
                    : "Index sample documents to start"}
              </h2>
              <p className="mt-3 text-sm text-[var(--text-secondary)] leading-relaxed">
                {isGeneral ? "Ask about programming, general knowledge, interview preparation, or any topic. No PDFs required."
                  : hasReadyDocs
                  ? "Ask a question and inspect the source pages used in your answer."
                  : "Add a digital PDF in Documents. Once it is ready, ask questions, make study notes, or practice with flashcards."}
              </p>
            </div>

            {isGeneral && <div className="grid gap-2 sm:grid-cols-2">{["Explain a topic simply", "Help me prepare for a coding interview", "Teach me about machine learning", "Create a study plan"].map((q) => <Button key={q} size="sm" variant="outline" onClick={() => setDraft(q)}>{q}</Button>)}</div>}
            {!isGeneral && sessionMode !== "personal" && sampleQuestions.length > 0 && (
              <div className="space-y-2">
                <span className="text-xs font-medium text-[var(--text-secondary)]">
                  Suggested questions from the synthetic corpus:
                </span>
                <div className="grid grid-cols-1 gap-2">
                  {sampleQuestions.map((q) => (
                    <button
                      key={q}
                      type="button"
                      disabled={!hasReadyDocs || sending}
                      onClick={() => setDraft(q)}
                      className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] px-3 py-2 text-left text-xs text-[var(--text-primary)] hover:border-[var(--accent-primary)] hover:bg-[var(--accent-soft)] transition-colors disabled:opacity-50 cursor-pointer"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="mx-auto max-w-[48rem] space-y-6">
            {messages.map((msg) => {
              const isUser = msg.role === "user";
              const diagOpen = Boolean(openDiagIds[msg.id]);

              if (isUser) {
                return (
                  <div key={msg.id} className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-br-md bg-[var(--accent-soft)] px-4 py-3 text-sm text-[var(--text-primary)]">
                      <p className="whitespace-pre-wrap break-words">{msg.content}</p>
                    </div>
                  </div>
                );
              }

              return (
                <article
                  key={msg.id}
                  aria-label="Assistant response"
                  className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 sm:p-5 space-y-4 shadow-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {renderStatusBadge(msg)}
                      {msg.provider === "fake" && (
                        <Badge tone="neutral">Simulated Fake Provider</Badge>
                      )}
                      {msg.provider && msg.provider !== "fake" && msg.answer_status === "answered" && (
                        <Badge tone="neutral">{msg.provider}</Badge>
                      )}
                    </div>
                    <div className="flex items-center gap-1">
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label="Copy answer"
                        onClick={() => void copyMessage(msg)}
                      >
                        {copiedId === msg.id ? (
                          <Check className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                      </Button>
                      <Button variant="ghost" size="sm" aria-label="Download answer as Markdown" onClick={() => {
                        const sources = msg.citations.map((c) => `- [${c.evidence_id}] ${c.filename}, page ${c.page_number}`).join("\n");
                        const url = URL.createObjectURL(new Blob([msg.content, sources ? "\n\nSources\n" + sources : ""], {type: "text/markdown"}));
                        const anchor = document.createElement("a");
                        anchor.href = url;
                        anchor.download = "tutorgpt-answer.md";
                        anchor.click();
                        setTimeout(() => URL.revokeObjectURL(url), 1000);
                      }}>Export</Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-expanded={diagOpen}
                        aria-label="Toggle retrieval diagnostics"
                        onClick={() => toggleDiagnostics(msg.id)}
                      >
                        <Activity className="h-3.5 w-3.5" aria-hidden="true" />
                        <span className="text-[11px]">Diagnostics</span>
                        {diagOpen ? (
                          <ChevronUp className="h-3 w-3" aria-hidden="true" />
                        ) : (
                          <ChevronDown className="h-3 w-3" aria-hidden="true" />
                        )}
                      </Button>
                    </div>
                  </div>

                  {msg.answer_status === "answered" && parseStudyCards(msg.content).length > 0
                    ? <details><summary className="cursor-pointer text-sm">View full answer key</summary><SafeMarkdown content={msg.content}/></details>
                    : <SafeMarkdown content={msg.content} />}
                  {msg.answer_status === "answered" && msg.error_code !== "SOURCE_DELETED_REDACTED" && parseStudyCards(msg.content).length > 0 &&
                    <StudyPractice key={msg.id} cards={parseStudyCards(msg.content)}/>}


                  {msg.answer_status === "retrieval_only_fallback" && msg.error_code !== "SOURCE_DELETED_REDACTED" &&
                    msg.citations.filter(c=>!c.source_deleted).slice(0,3).map(c=>
                      <blockquote key={c.evidence_id} className="border-l-2 border-[var(--accent-primary)] pl-3 text-sm leading-relaxed">
                        <p>{c.excerpt}</p>
                        <button className="text-xs text-[var(--accent-soft-text)] underline" onClick={()=>onInspectCitation(c,msg.citations)}>{c.filename} · page {c.page_number}</button>
                      </blockquote>)}
                  {msg.citations.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t border-[var(--border-subtle)]">
                      <span className="text-[11px] font-medium text-[var(--text-secondary)] mr-1">
                        Sources:
                      </span>
                      {msg.citations.map((cit) => (
                        <button
                          key={`${msg.id}-${cit.evidence_id}-${cit.chunk_id}`}
                          type="button"
                          title={`${cit.filename} (Page ${cit.page_number})`}
                          onClick={() => onInspectCitation(cit, msg.citations)}
                          className={`inline-flex max-w-full min-w-0 items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium cursor-pointer transition-colors ${
                            cit.source_deleted
                              ? "border-red-300 bg-red-50 text-red-700 dark:border-red-800 dark:bg-red-950/40 dark:text-red-300"
                              : "border-indigo-300/60 bg-[var(--accent-soft)] text-[var(--accent-soft-text)] hover:opacity-85"
                          }`}
                        >
                          <span className="shrink-0">[{cit.evidence_id}]</span>
                          <span className="min-w-0 max-w-[160px] sm:max-w-[220px] truncate">
                            {cit.filename}
                          </span>
                          <span className="shrink-0">p.{cit.page_number}</span>
                        </button>
                      ))}
                    </div>
                  )}

                  {msg.answer_status === "answered" && msg.error_code !== "SOURCE_DELETED_REDACTED" && msg.id === messages.at(-1)?.id && !sending && <div className="flex flex-wrap gap-1 pt-1">
                    {["Explain more simply", "Give an example", "Summarize in 3 points"].map(prompt => <Button key={prompt} size="sm" variant="ghost" onClick={()=>{setDraft(prompt);document.getElementById("chat-query-input")?.focus();}}>{prompt}</Button>)}
                  </div>}
                  {diagOpen && (
                    <dl className="grid grid-cols-2 sm:grid-cols-3 gap-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2.5 text-[11px]">
                      <div>
                        <dt className="text-[var(--text-secondary)]">Retrieval Mode</dt>
                        <dd className="font-mono">{msg.retrieval_mode ?? "hybrid"}</dd>
                      </div>
                      <div>
                        <dt className="text-[var(--text-secondary)]">Evidence Count</dt>
                        <dd className="font-mono">{msg.citations.length}</dd>
                      </div>
                      <div>
                        <dt className="text-[var(--text-secondary)]">Provider / Model</dt>
                        <dd className="font-mono truncate" title={`${msg.provider} / ${msg.model}`}>
                          {msg.provider ?? "-"} · {msg.model ?? "-"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[var(--text-secondary)]">Retrieval Latency</dt>
                        <dd className="font-mono">
                          {msg.retrieval_latency_ms !== null && msg.retrieval_latency_ms !== undefined
                            ? `${msg.retrieval_latency_ms} ms`
                            : "n/a"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[var(--text-secondary)]">Generation Latency</dt>
                        <dd className="font-mono">
                          {msg.generation_latency_ms !== null && msg.generation_latency_ms !== undefined
                            ? `${msg.generation_latency_ms} ms`
                            : "n/a"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[var(--text-secondary)]">Tokens (HTTP Calls)</dt>
                        <dd className="font-mono">
                          {msg.total_tokens ?? "n/a"} ({msg.outbound_attempts})
                        </dd>
                      </div>
                    </dl>
                  )}
                </article>
              );
            })}
          </div>
        )}

        {sending && pendingPrompt && <div className="mx-auto max-w-[48rem] flex justify-end"><div className="max-w-[85%] rounded-2xl rounded-br-md bg-[var(--accent-soft)] px-4 py-3 text-sm whitespace-pre-wrap break-words">{pendingPrompt}</div></div>}
        {sending && (
          <div
            aria-live="polite"
            className="mx-auto max-w-3xl rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs text-[var(--text-secondary)]"
          >
            {streamText && isGeneral ? <div className="whitespace-pre-wrap text-sm leading-relaxed text-[var(--text-primary)]">{streamText}<span className="stream-cursor" aria-hidden="true"/></div>
              : <span className="flex items-center gap-2"><span className="stream-spinner" aria-hidden="true"/>{isGeneral ? "Preparing your answer..." : "Searching PDFs and verifying citations..."}</span>}
          </div>
        )}

        {localGreeting && (
          <div role="status" className="mx-auto max-w-3xl rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-sm">
            {answerLanguage === "ta" || (answerLanguage === "auto" && /^(?:vana|nandri|[஀-௿])/i.test(localGreeting))
              ? "வணக்கம்! உங்கள் PDF பற்றிக் கேளுங்கள். இதற்கு AI கேள்வி எதுவும் பயன்படுத்தப்படவில்லை."
              : answerLanguage === "hi" || (answerLanguage === "auto" && /^(?:namas|dhany|[ऀ-ॿ])/i.test(localGreeting))
              ? "नमस्ते! अपनी PDF के बारे में पूछें। इस अभिवादन के लिए आपका AI कोटा इस्तेमाल नहीं हुआ।"
              : "Hi! Ask me about your PDFs, or choose General Chat for other topics. No AI question was used."}
          </div>
        )}

        {chatError && (
          <div
            role="alert"
            className="mx-auto max-w-3xl rounded-xl border border-red-300 bg-red-50 p-3.5 text-xs text-red-800 dark:border-red-800 dark:bg-red-950/50 dark:text-red-200 flex flex-wrap items-center justify-between gap-2"
          >
            <div className="flex items-start gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{quotaExhausted && chatError.isRateLimited && !chatError.isSessionExpired
                ? (isGeneral ? "General chat quota reached. You can still use Ask PDFs." : "You have used all AI questions for this session. You can still search your PDFs without AI.")
                : chatError.message}</span>
            </div>
            <div className="flex items-center gap-2">
              {chatError.isSessionExpired ? (
                <Button variant="primary" size="sm" onClick={() => void onRecreateSession()}>
                  Start New Session
                </Button>
              ) : !isGeneral && chatError.isRateLimited && quotaExhausted && lastFailedQuery ? (
                <Button variant="outline" size="sm" onClick={() => void onSearchRetrievalOnly(lastFailedQuery)} disabled={searchingRetrievalOnly || !hasReadyDocs}>
                  Search excerpts
                </Button>
              ) : (
                lastFailedQuery && (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void onSendQuery(lastFailedQuery)}
                    disabled={sending}
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    Retry
                  </Button>
                )
              )}
            </div>
          </div>
        )}
        <div ref={endRef}/>
      </div>

      {/* Message composer */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submitDraft();
        }}
        className="bg-[var(--bg-canvas)] px-3 sm:px-5 pb-4 pt-2"
      >
        <div className="mx-auto max-w-[48rem] space-y-2">
          {quotaExhausted && (
            <p role="status" className="text-xs text-[var(--text-secondary)]">
              All {maxAiQuestions} AI questions used. {isGeneral ? "Ask PDFs has its own allowance." : "Excerpts Only still searches your PDFs without AI."}
            </p>
          )}
          <label htmlFor="chat-query-input" className="sr-only">
            {isGeneral ? "Ask a general question" : "Ask a question about your indexed documents"}
          </label>
          <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-sm p-2 flex flex-col gap-2 focus-within:border-[var(--accent-primary)]">
            <textarea
              id="chat-query-input"
              rows={2}
              maxLength={2000}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  void submitDraft();
                }
              }}
              placeholder={
                isGeneral ? "Ask TutorGPT anything (Enter to send)..."
                  : hasReadyDocs
                  ? "Ask a grounded question about your indexed PDFs (Enter to send, Shift+Enter for newline)..."
                  : "Upload and index at least one digital PDF before asking questions..."
              }
              disabled={sending}
              className="w-full resize-none rounded-xl bg-transparent px-3 py-2 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-secondary)] outline-none focus-visible:outline-none"
            />
            <div className="flex items-center gap-2 justify-end">
              <Button
                type="submit"
                variant="primary"
                disabled={!draft.trim() || sending || (!draftIsGreeting && (!canAsk || quotaExhausted))}
                className="flex-1 sm:flex-initial"
              >
                <ArrowUp className="h-4 w-4" aria-hidden="true" />
                <span>{sending ? "Sending..." : "Ask"}</span>
              </Button>
              {!isGeneral && <Button
                type="button"
                variant="outline"
                size="sm"
                title="Run local hybrid/BM25/dense search without calling an LLM"
                disabled={!draft.trim() || !hasReadyDocs || searchingRetrievalOnly}
                onClick={() => void handleRetrievalSearch()}
              >
                <Search className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="text-xs">Excerpts Only</span>
              </Button>}
            </div>
          </div>
          <p className="text-center text-[11px] text-[var(--text-secondary)]">{isGeneral ? "AI can make mistakes. Verify important information." : "Answers are limited to your PDFs. Source quotes are verified before display."}</p>
        </div>
      </form>
    </div>
  );
}
