"use client";

import React, { useEffect, useRef, useState } from "react";
import { Menu, PanelRight, X } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Button, ConfirmDialog } from "@/components/ui/primitives";
import { LocalLibrary } from "./local-library";
import { ThemeToggle } from "@/components/theme-toggle";
import { ChatWorkspace } from "@/components/features/chat-workspace";
import { ConsentDialog } from "@/components/features/consent-dialog";
import { ConversationSidebar } from "@/components/features/conversation-sidebar";
import { DocumentLibrary } from "@/components/features/document-library";
import { EvidenceDrawer } from "@/components/features/evidence-drawer";
import { LandingOnboarding } from "@/components/features/landing-onboarding";
import {
  apiClient,
  ApiClientError,
  mapFriendlyErrorMessage,
  setInMemoryCsrfToken,
} from "@/lib/api/client";
import { formatBytes } from "@/lib/utils";
import type {
  ChatResponse,
  ConversationMessageResponse,
  RetrievalMode,
  RetrievedEvidenceItem,
  SessionResponse,
  VerifiedCitation,
  WorkspaceCapabilitiesResponse,
} from "@/lib/api/types";

const DEFAULT_SAMPLE_QUESTIONS = [
  "What smoothing constant k is used in Reciprocal Rank Fusion and why?",
  "What are the course code, office hours, and grading weights in CS204-FICT?",
  "How does BM25 compare against dense retrieval for exact technical identifiers?",
  "What does the untrusted adversarial note say to reveal, and why should it be ignored?",
];

export function WorkspaceShell() {
  const queryClient = useQueryClient();

  const [bootstrapped, setBootstrapped] = useState(false);
  const [hasSession, setHasSession] = useState(false);
  const [landingError, setLandingError] = useState<string | null>(null);
  const [landingNotice, setLandingNotice] = useState<string | null>(null);
  const [demoLoading, setDemoLoading] = useState(false);
  const [demoProgressMessage, setDemoProgressMessage] = useState<string | null>(null);
  const [canResumeDemo, setCanResumeDemo] = useState(false);
  const [personalLoading, setPersonalLoading] = useState(false);
  const [switchOpen, setSwitchOpen] = useState(false);
  const [switchBusy, setSwitchBusy] = useState(false);
  const [switchError, setSwitchError] = useState<string | null>(null);
  const [capabilities, setCapabilities] = useState<WorkspaceCapabilitiesResponse | null>(null);

  const sessionGenerationRef = useRef(0);
  const deletedDocIdsRef = useRef(new Set<string>());
  const deletedConvIdsRef = useRef(new Set<string>());

  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messageLimit, setMessageLimit] = useState(100);
  const [indexingDocIds, setIndexingDocIds] = useState<string[]>([]);
  const [retrievalMode, setRetrievalMode] = useState<RetrievalMode>("hybrid");
  const [chatMode, setChatMode] = useState<"documents" | "general">("documents");
  const [generalConsented, setGeneralConsented] = useState(false);
  const [generalFallback, setGeneralFallback] = useState(true);
  const [answerLanguage, setAnswerLanguage] = useState<"auto"|"en"|"ta"|"hi">("auto");
  const [streamText, setStreamText] = useState("");
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [sidebarTab, setSidebarTab] = useState<"chats"|"documents">("chats");


  // Explicit opt-in external processing consent (NEVER defaulted to true!)
  const [externalConsented, setExternalConsented] = useState(false);
  const [consentDialogOpen, setConsentDialogOpen] = useState(false);
  const [pendingConsentQuery, setPendingConsentQuery] = useState<string | null>(null);

  const [sampleQuestions, setSampleQuestions] = useState<string[]>(DEFAULT_SAMPLE_QUESTIONS);
  const [drawerCitations, setDrawerCitations] = useState<VerifiedCitation[]>([]);
  const [selectedEvidenceId, setSelectedEvidenceId] = useState<string | null>(null);
  const [retrievalOnlyResults, setRetrievalOnlyResults] = useState<RetrievedEvidenceItem[]>([]);

  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [chatError, setChatError] = useState<{
    message: string;
    isSessionExpired: boolean;
    isRateLimited: boolean;
  } | null>(null);
  const [lastFailedQuery, setLastFailedQuery] = useState<string | null>(null);

  // Check if user already holds a valid HttpOnly session cookie on load and read server capabilities
  useEffect(() => {
    let cancelled = false;
    apiClient
      .getCapabilities?.()
      .then((caps) => {
        if (!cancelled) setCapabilities(caps);
      })
      .catch(() => {
        // Fallback preserves safe demo-only landing behavior if capabilities check fails
      });
    apiClient
      .getCurrentSession()
      .then(() => {
        if (!cancelled) {
          setHasSession(true);
          setBootstrapped(true);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setHasSession(false);
          setBootstrapped(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const sessionQuery = useQuery({
    queryKey: ["session"],
    queryFn: () => apiClient.getCurrentSession(),
    enabled: hasSession,
  });

  const documentsQuery = useQuery({
    queryKey: ["documents"],
    queryFn: () => apiClient.listDocuments(),
    enabled: hasSession,
  });

  const conversationsQuery = useQuery({
    queryKey: ["conversations"],
    queryFn: () => apiClient.listConversations(30, 0),
    enabled: hasSession,
  });

  const activeConversationQuery = useQuery({
    queryKey: ["conversation", activeConvId, messageLimit],
    queryFn: () => apiClient.getConversation(activeConvId!, messageLimit, 0),
    enabled: hasSession && activeConvId !== null,
  });

  const invalidateWorkspace = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["session"] }),
      queryClient.invalidateQueries({ queryKey: ["documents"] }),
      queryClient.invalidateQueries({ queryKey: ["conversations"] }),
      activeConvId
        ? queryClient.invalidateQueries({ queryKey: ["conversation", activeConvId] })
        : Promise.resolve(),
    ]);
  };

  useEffect(() => {
    if (!mobileSidebarOpen && !evidenceOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileSidebarOpen(false);
        setEvidenceOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileSidebarOpen, evidenceOpen]);

  const clearLocalSessionState = async (notice: string | null) => {
    sessionGenerationRef.current += 1;
    deletedDocIdsRef.current.clear();
    deletedConvIdsRef.current.clear();
    setInMemoryCsrfToken(null);
    await queryClient.cancelQueries();
    queryClient.clear();
    setHasSession(false);
    setActiveConvId(null);
    setSelectedDocIds([]);
    setDrawerCitations([]);
    setSelectedEvidenceId(null);
    setRetrievalOnlyResults([]);
    setExternalConsented(false);
    setGeneralConsented(false);
    setGeneralFallback(true);
    setChatMode("documents");
    setStreamText("");
    setPendingPrompt(null);
    setConsentDialogOpen(false);
    setPendingConsentQuery(null);
    setChatError(null);
    setLastFailedQuery(null);
    setCanResumeDemo(false);
    setDemoProgressMessage(null);
    setMobileSidebarOpen(false);
    setEvidenceOpen(false);
    setLandingError(null);
    setLandingNotice(notice);
  };

  const handleStartPersonal = async () => {
    setLandingError(null);
    setLandingNotice(null);
    setPersonalLoading(true);
    try {
      sessionGenerationRef.current += 1;
      deletedDocIdsRef.current.clear();
      deletedConvIdsRef.current.clear();
      await apiClient.createSession("personal");
      setHasSession(true);
      await queryClient.invalidateQueries();
    } catch (err) {
      setLandingError(mapFriendlyErrorMessage(err));
    } finally {
      setPersonalLoading(false);
    }
  };

  const handleStartGeneral = async () => {
    setLandingError(null);
    setPersonalLoading(true);
    try {
      sessionGenerationRef.current += 1;
      await apiClient.createSession(capabilities?.personal_workspace_enabled ? "personal" : "demo");
      setChatMode("general");
      setHasSession(true);
      await queryClient.invalidateQueries();
    } catch (err) {
      setLandingError(mapFriendlyErrorMessage(err));
    } finally {
      setPersonalLoading(false);
    }
  };

  const handleStartDemo = async () => {
    setLandingError(null);
    setLandingNotice(null);
    setDemoLoading(true);
    setDemoProgressMessage("Establishing isolated workspace session...");
    const latestProgress: { current: { readyCount: number; totalCount: number } | null } = {
      current: null,
    };
    try {
      if (!hasSession && !canResumeDemo) {
        sessionGenerationRef.current += 1;
        deletedDocIdsRef.current.clear();
        deletedConvIdsRef.current.clear();
      }
      const result = await apiClient.initDemo((progressState) => {
        const readyCount = progressState.ready_count ?? 0;
        const totalCount = progressState.total_count ?? 4;
        latestProgress.current = { readyCount, totalCount };
        if (progressState.session?.session_id) {
          setCanResumeDemo(progressState.completed === false);
        }
        if (progressState.completed) {
          setDemoProgressMessage(`All ${totalCount} synthetic documents are ready.`);
        } else if (progressState.current_document) {
          setDemoProgressMessage(
            `Preparing sample corpus (${readyCount}/${totalCount} ready): ${progressState.current_document.filename} (${progressState.current_document.status})...`,
          );
        } else {
          setDemoProgressMessage(`Session established (${readyCount}/${totalCount} ready)...`);
        }
      });
      setCanResumeDemo(false);
      setSampleQuestions(result.sample_questions);
      setHasSession(true);
      await queryClient.invalidateQueries();
    } catch (err) {
      const baseMsg = mapFriendlyErrorMessage(err);
      if (latestProgress.current) {
        setLandingError(
          `Demo setup paused (${latestProgress.current.readyCount}/${latestProgress.current.totalCount} ready): ${baseMsg} Your session cookie is preserved — click Resume Synthetic Demo to continue.`,
        );
      } else {
        setLandingError(baseMsg);
      }
    } finally {
      setDemoLoading(false);
      setDemoProgressMessage(null);
    }
  };

  const handleResetSession = async () => {
    try {
      await apiClient.deleteCurrentSession();
      await clearLocalSessionState(
        "Session and associated server data were permanently deleted.",
      );
    } catch (err) {
      if (err instanceof ApiClientError && err.isSessionExpired) {
        await clearLocalSessionState(
          "Your server session had already expired; local workspace state was cleared.",
        );
        return;
      }
      throw new Error(
        "Failed to delete server session data. Your workspace data may still exist — please retry.",
      );
    }
  };

  const handleSwitchToPersonal = async () => {
    if (switchBusy) return;
    setSwitchBusy(true);
    setSwitchError(null);
    try {
      // Never carry demo consent, documents, or chats into a personal session.
      await handleResetSession();
      setSwitchOpen(false);
      await handleStartPersonal();
    } catch (err) {
      setSwitchError(err instanceof Error ? err.message : "Unable to switch workspace. Please retry.");
    } finally {
      setSwitchBusy(false);
    }
  };

  const handleUploadFile = async (file: File, onProgress: (pct: number) => void) => {
    try {
      const uploaded = await apiClient.uploadDocument(file, onProgress);
      await invalidateWorkspace();
      if (uploaded.status === "parsed") {
        setIndexingDocIds((prev) => [...prev, uploaded.id]);
        try {
          await apiClient.indexDocument(uploaded.id);
        } catch (err) {
          // The PDF was already uploaded; retry the index on the existing
          // document instead of trying to upload identical content again.
          setChatError({
            message: `PDF uploaded. Indexing could not finish: ${mapFriendlyErrorMessage(err)} Use Build Search Index or Retry Indexing on the document.`,
            isSessionExpired: err instanceof ApiClientError && err.isSessionExpired,
            isRateLimited: err instanceof ApiClientError && err.isRateLimited,
          });
        } finally {
          setIndexingDocIds((prev) => prev.filter((id) => id !== uploaded.id));
          await invalidateWorkspace();
        }
      }
    } catch (err) {
      throw new Error(mapFriendlyErrorMessage(err));
    }
  };

  const handleIndexDocument = async (docId: string) => {
    setIndexingDocIds((prev) => [...prev, docId]);
    try {
      await apiClient.indexDocument(docId);
      await invalidateWorkspace();
    } catch (err) {
      setChatError({
        message: mapFriendlyErrorMessage(err),
        isSessionExpired: err instanceof ApiClientError && err.isSessionExpired,
        isRateLimited: err instanceof ApiClientError && err.isRateLimited,
      });
    } finally {
      setIndexingDocIds((prev) => prev.filter((id) => id !== docId));
    }
  };

  const handleDeleteDocument = async (docId: string) => {
    await apiClient.deleteDocument(docId);
    deletedDocIdsRef.current.add(docId);
    await queryClient.cancelQueries({ queryKey: ["documents"] });
    await queryClient.cancelQueries({ queryKey: ["conversation"] });
    setSelectedDocIds((prev) => prev.filter((id) => id !== docId));
    setDrawerCitations((prev) =>
      prev.map((cit) =>
        cit.document_id === docId
          ? { ...cit, source_deleted: true, excerpt: "[Source document deleted]" }
          : cit,
      ),
    );
    setRetrievalOnlyResults((prev) => prev.filter((item) => item.document_id !== docId));
    await invalidateWorkspace();
  };

  const createConversationMutation = useMutation({
    mutationFn: () =>
      apiClient.createConversation({
        title: "New Conversation",
        chat_mode: chatMode,
        document_ids: chatMode === "general" ? [] : selectedDocIds,
      }),
    onSuccess: async (created) => {
      setActiveConvId(created.id);
      setMessageLimit(100);
      setChatError(null);
      await queryClient.invalidateQueries({ queryKey: ["conversations"] });
    },
    onError: (err) => {
      setChatError({
        message: mapFriendlyErrorMessage(err),
        isSessionExpired: err instanceof ApiClientError && err.isSessionExpired,
        isRateLimited: err instanceof ApiClientError && err.isRateLimited,
      });
    },
  });

  const handleDeleteConversation = async (id: string) => {
    await apiClient.deleteConversation(id);
    deletedConvIdsRef.current.add(id);
    await queryClient.cancelQueries({ queryKey: ["conversation", id] });
    if (activeConvId === id) {
      setActiveConvId(null);
      setDrawerCitations([]);
      setSelectedEvidenceId(null);
      setEvidenceOpen(false);
    }
    queryClient.removeQueries({ queryKey: ["conversation", id] });
    await queryClient.invalidateQueries({ queryKey: ["conversations"] });
  };

  const sendChatMutation = useMutation({
    mutationFn: async (vars: {
      queryText: string;
      consented?: boolean;
      sessionGeneration: number;
    }) => {
      const normalize = (text:string) => " " + text.toLowerCase().replace(/[^\p{L}\p{M}\p{N}]+/gu," ").trim() + " ";
      const question = normalize(vars.queryText);
      const ready = (documentsQuery.data?.items ?? []).filter(d=>d.status==="ready");
      const named = ready.filter(d=>{
        const name=normalize(d.filename.replace(/\.pdf$/i,""));
        return name.trim().length >= 3 && question.includes(name);
      });
      const scope = selectedDocIds.length ? selectedDocIds : named.length===1 ? [named[0].id] : null;
      if (chatMode === "documents" && scope && !selectedDocIds.length) setSelectedDocIds(scope);
      return apiClient.sendChatTurn({
        conversation_id: activeConvId,
        query: vars.queryText,
        chat_mode: chatMode,
        answer_language: answerLanguage,
        general_processing_consented: chatMode === "general" && (vars.consented ?? generalConsented),
        allow_general_fallback: chatMode === "general" && generalFallback,
        document_ids: chatMode === "general" ? null : (scope ?? (ready.length ? ready.map(d=>d.id) : null)),
        retrieval_mode: retrievalMode,
        top_k: 5,
        external_processing_consented: chatMode === "documents" && (vars.consented ?? externalConsented),
        allow_retrieval_fallback: true,
      }, (delta, reset) => {
        if (sessionGenerationRef.current !== vars.sessionGeneration) return;
        setStreamText(prev => reset ? "" : prev + delta);
      });
    },
    onSuccess: async (res: ChatResponse, vars) => {
      if (sessionGenerationRef.current !== vars.sessionGeneration) {
        return;
      }
      if (deletedConvIdsRef.current.has(res.conversation_id)) {
        return;
      }
      const sanitizedCitations = res.citations.map((cit) =>
        deletedDocIdsRef.current.has(cit.document_id)
          ? { ...cit, source_deleted: true, excerpt: "[Source document deleted]" }
          : cit,
      );
      setChatError(null);
      setLastFailedQuery(null);
      setActiveConvId(res.conversation_id);
      if (sanitizedCitations.length > 0) {
        setDrawerCitations(sanitizedCitations);
        setSelectedEvidenceId(sanitizedCitations[0].evidence_id);
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["session"] }),
        queryClient.invalidateQueries({ queryKey: ["conversations"] }),
        queryClient.invalidateQueries({ queryKey: ["conversation", res.conversation_id] }),
      ]);
    },
    onError: (err, vars) => {
      if (sessionGenerationRef.current !== vars.sessionGeneration) {
        return;
      }
      if (err instanceof ApiClientError && ["EXTERNAL_PROCESSING_CONSENT_REQUIRED", "GENERAL_PROCESSING_CONSENT_REQUIRED"].includes(err.errorCode)) {
        setPendingConsentQuery(vars.queryText);
        setConsentDialogOpen(true);
        return;
      }
      setLastFailedQuery(vars.queryText);
      setChatError({
        message: mapFriendlyErrorMessage(err),
        isSessionExpired: err instanceof ApiClientError && err.isSessionExpired,
        isRateLimited: err instanceof ApiClientError && err.isRateLimited,
      });
    },
  });

  const handleSendQuery = async (queryText: string, consentedOverride?: boolean) => {
    if (sendChatMutation.isPending) return;
    setChatError(null);
    setStreamText("");
    setPendingPrompt(queryText);
    await sendChatMutation
      .mutateAsync({
        queryText,
        consented: consentedOverride,
        sessionGeneration: sessionGenerationRef.current,
      })
      .catch(() => undefined);
    setStreamText("");
    setPendingPrompt(null);
  };

  const handleSearchRetrievalOnly = async (queryText: string) => {
    const capturedGen = sessionGenerationRef.current;
    setChatError(null);
    try {
      const res = await apiClient.searchRetrieval({
        query: queryText,
        document_ids: selectedDocIds.length > 0 ? selectedDocIds : null,
        retrieval_mode: retrievalMode,
        top_k: 5,
      });
      if (sessionGenerationRef.current !== capturedGen) {
        return;
      }
      const activeResults = res.results.filter(
        (item) => !deletedDocIdsRef.current.has(item.document_id),
      );
      setRetrievalOnlyResults(activeResults);
      setDrawerCitations([]);
      setSelectedEvidenceId(null);
      setEvidenceOpen(true);
    } catch (err) {
      if (sessionGenerationRef.current !== capturedGen) {
        return;
      }
      setChatError({
        message: mapFriendlyErrorMessage(err),
        isSessionExpired: err instanceof ApiClientError && err.isSessionExpired,
        isRateLimited: err instanceof ApiClientError && err.isRateLimited,
      });
    }
  };

  if (!bootstrapped) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[var(--bg-canvas)] text-sm text-[var(--text-secondary)]">
        Checking workspace session...
      </div>
    );
  }

  if (!hasSession) {
    const personalLimits = capabilities?.personal_limits;
    const personalSummary = personalLimits
      ? `Upload up to ${personalLimits.max_documents} digital PDFs (max ${formatBytes(personalLimits.max_upload_bytes)}, ${personalLimits.max_pdf_pages} pages, ${personalLimits.max_chunks_per_doc} chunks each). Includes ${personalLimits.max_ai_questions} AI questions and a ${Math.round(personalLimits.ttl_seconds / 3600 * 10) / 10}-hour temporary workspace.`
      : null;

    return (
      <LandingOnboarding
        onStartDemo={() => void handleStartDemo()}
        onStartPersonal={() => void handleStartPersonal()}
        onStartGeneral={() => void handleStartGeneral()}
        demoLoading={demoLoading}
        demoProgressMessage={demoProgressMessage}
        canResumeDemo={canResumeDemo}
        personalLoading={personalLoading}
        personalWorkspaceEnabled={capabilities?.personal_workspace_enabled ?? false}
        personalSummaryText={personalSummary}
        errorMessage={landingError}
        noticeMessage={landingNotice}
      />
    );
  }

  const activeSession: SessionResponse | null = sessionQuery.data ?? null;

  const documents = documentsQuery.data?.items ?? [];
  const readyDocuments = documents.filter((d) => d.status === "ready");
  const conversations = conversationsQuery.data?.items ?? [];
  const messages: ConversationMessageResponse[] =
    activeConversationQuery.data?.messages ?? [];
  const totalMessages = activeConversationQuery.data?.total_messages ?? messages.length;

  const sidebarBody = (
    <div className="space-y-5 p-4">
      {chatMode === "general" && <div className="flex gap-1 rounded-xl bg-[var(--bg-muted)] p-1">
        <Button size="sm" className="flex-1" variant={sidebarTab==="chats" ? "secondary":"ghost"} onClick={()=>setSidebarTab("chats")}>Chats</Button>
        <Button size="sm" className="flex-1" variant={sidebarTab==="documents" ? "secondary":"ghost"} onClick={()=>setSidebarTab("documents")}>PDFs</Button>
      </div>}
      <div hidden={chatMode === "general" && sidebarTab !== "documents"}><DocumentLibrary
        documents={documents}
        session={sessionQuery.data ?? null}
        selectedDocIds={selectedDocIds}
        onToggleSelectDoc={(id) =>
          setSelectedDocIds((prev) =>
            prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
          )
        }
        onUploadFile={handleUploadFile}
        onIndexDocument={handleIndexDocument}
        onDeleteDocument={handleDeleteDocument}
        indexingDocIds={indexingDocIds}
        onSwitchToPersonal={() => {
          setSwitchError(null);
          setSwitchOpen(true);
        }}
        switchDisabled={switchBusy || demoLoading || sendChatMutation.isPending || indexingDocIds.length > 0}
      /></div>
      <ConversationSidebar
        conversations={conversations}
        activeConversationId={activeConvId}
        session={sessionQuery.data ?? null}
        onSelectConversation={(id) => {
          if (sendChatMutation.isPending || consentDialogOpen) return;
          const target = conversations.find(item=>item.id===id);
          setChatMode(target?.chat_mode ?? "documents");
          setSelectedDocIds((target?.selected_document_ids ?? []).filter(id=>readyDocuments.some(doc=>doc.id===id)));
          setActiveConvId(id);
          setLastFailedQuery(null);
          setDrawerCitations([]);
          setSelectedEvidenceId(null);
          setRetrievalOnlyResults([]);
          setEvidenceOpen(false);
          setMessageLimit(100);
          setChatError(null);
          setMobileSidebarOpen(false);
        }}
        onCreateConversation={async () => {
          if (sendChatMutation.isPending || consentDialogOpen) return;
          await createConversationMutation.mutateAsync();
          setMobileSidebarOpen(false);
        }}
        onDeleteConversation={handleDeleteConversation}
        onResetSession={handleResetSession}
        creatingConv={createConversationMutation.isPending || sendChatMutation.isPending || consentDialogOpen}
      />
    </div>
  );

  return (
    <div className="flex h-dvh flex-col bg-[var(--bg-canvas)] text-[var(--text-primary)] overflow-hidden">
      {/* Application Header */}
      <header className="flex items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3 sm:px-4 py-2.5 shrink-0">
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            className="lg:hidden"
            aria-label="Toggle documents and conversations menu"
            aria-expanded={mobileSidebarOpen}
            onClick={() =>
              setMobileSidebarOpen((v) => {
                const next = !v;
                if (next) setEvidenceOpen(false);
                return next;
              })
            }
          >
            {mobileSidebarOpen ? (
              <X className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Menu className="h-4 w-4" aria-hidden="true" />
            )}
          </Button>
          <div className="h-9 w-9 rounded-xl bg-[var(--accent-primary)] text-white flex items-center justify-center font-bold text-xs">
            TG
          </div>
          <h1 className="text-base font-semibold tracking-tight">TutorGPT Workspace</h1>
          <Badge tone={activeSession?.mode === "personal" ? "success" : "indigo"} className="hidden sm:inline-flex">
            {activeSession?.mode === "personal" ? "Personal PDFs" : "Demo Mode"}
          </Badge>
        </div>

        <div className="flex items-center gap-1.5">
          {activeSession?.mode !== "personal" && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => void handleStartDemo()}
              disabled={demoLoading}
              className="hidden sm:inline-flex"
            >
              {demoLoading ? "Seeding..." : "Load Demo Corpus"}
            </Button>
          )}
          <Button
            variant="ghost"
            size="sm"
            aria-label="Toggle evidence drawer"
            aria-expanded={evidenceOpen}
            onClick={() =>
              setEvidenceOpen((v) => {
                const next = !v;
                if (next) setMobileSidebarOpen(false);
                return next;
              })
            }
          >
            <PanelRight className="h-4 w-4" aria-hidden="true" />
            <span className="hidden md:inline text-xs">
              Evidence ({drawerCitations.length || retrievalOnlyResults.length})
            </span>
          </Button>
          <LocalLibrary getChat={activeConvId && messages.length && !sendChatMutation.isPending ? async () => {
            const captured=sessionGenerationRef.current;
            const data=await apiClient.getConversation(activeConvId, 100, 0);
            if(captured!==sessionGenerationRef.current || deletedConvIdsRef.current.has(activeConvId) || data.total_messages>data.messages.length) throw new Error();
            const {conversationMarkdown}=await import("@/lib/chat-export");
            return conversationMarkdown(data.messages);
          } : undefined}/>
          <ThemeToggle />
        </div>
      </header>

      {/* Main 3-Pane Responsive Body */}
      <div className="relative flex flex-1 min-h-0 overflow-hidden">
        {/* Desktop left sidebar */}
        <aside
          aria-label="Document library and conversations"
          className="hidden lg:block w-[280px] xl:w-[300px] shrink-0 overflow-y-auto border-r border-[var(--border-subtle)] bg-[var(--bg-surface)]"
        >
          {sidebarBody}
        </aside>

        {/* Mobile slide-over sidebar */}
        {mobileSidebarOpen && (
          <div className="fixed inset-0 z-40 flex lg:hidden">
            <div
              className="fixed inset-0 bg-slate-950/50"
              onClick={() => setMobileSidebarOpen(false)}
              aria-hidden="true"
            />
            <aside
              aria-label="Mobile document library and conversations"
              className="relative z-50 w-[min(20rem,88vw)] h-full overflow-y-auto border-r border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-xl"
            >
              <div className="flex items-center justify-between border-b border-[var(--border-subtle)] px-4 py-3">
                <span className="text-sm font-semibold">Library &amp; Chats</span>
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label="Close sidebar"
                  onClick={() => setMobileSidebarOpen(false)}
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </Button>
              </div>
              {sidebarBody}
            </aside>
          </div>
        )}

        {/* Primary chat workspace */}
        <main id="main-workspace" tabIndex={-1} className="flex-1 min-w-0 min-h-0">
          <ChatWorkspace
            messages={messages}
            totalMessages={totalMessages}
            loadingConversation={activeConversationQuery.isLoading}
            sending={sendChatMutation.isPending}
            pendingPrompt={pendingPrompt}
            streamText={streamText}
            answerLanguage={answerLanguage}
            onChangeAnswerLanguage={setAnswerLanguage}
            onExportConversation={async () => {
              if (!activeConvId) return;
              const captured = sessionGenerationRef.current;
              const {messages: fullMessages} = await apiClient.getConversation(activeConvId, 100, 0);
              if (captured !== sessionGenerationRef.current || deletedConvIdsRef.current.has(activeConvId)) return;
              if (fullMessages.some(m=>m.citations.some(c=>deletedDocIdsRef.current.has(c.document_id) && !c.source_deleted))) return;
              const {conversationMarkdown, downloadMarkdown} = await import("@/lib/chat-export");
              downloadMarkdown("tutorgpt-conversation.md", conversationMarkdown(fullMessages));
            }}
            readyDocuments={readyDocuments}
            selectedDocIds={selectedDocIds}
            retrievalMode={retrievalMode}
            onChangeRetrievalMode={setRetrievalMode}
            chatMode={chatMode}
            onChangeChatMode={(mode) => {
              if (mode === chatMode || sendChatMutation.isPending || consentDialogOpen) return;
              setChatMode(mode);
              setActiveConvId(null);
              setMessageLimit(100);
              setChatError(null);
              setLastFailedQuery(null);
              setDrawerCitations([]);
              setSelectedEvidenceId(null);
              setRetrievalOnlyResults([]);
              setEvidenceOpen(false);
            }}
            externalConsentGranted={chatMode === "general" ? generalConsented : externalConsented}
            onRequestConsent={() => setConsentDialogOpen(true)}
            sampleQuestions={sampleQuestions}
            chatError={chatError}
            lastFailedQuery={lastFailedQuery}
            onSendQuery={handleSendQuery}
            onSearchRetrievalOnly={handleSearchRetrievalOnly}
            onLoadMoreMessages={async () => setMessageLimit((prev) => Math.min(200, prev + 50))}
            onInspectCitation={(cit, allCits) => {
              setDrawerCitations(allCits);
              setSelectedEvidenceId(cit.evidence_id);
              setEvidenceOpen(true);
            }}
            onRecreateSession={async () => {
              await clearLocalSessionState("Session expired. Choose Explore Demo or Study My Documents below.");
            }}
            retrievalOnlyResults={retrievalOnlyResults}
            sessionMode={activeSession?.mode ?? "demo"}
            aiQuestionsUsed={chatMode === "general" ? (activeSession?.general_ai_questions_used ?? 0) : (activeSession?.ai_questions_used ?? 0)}
            maxAiQuestions={chatMode === "general" ? (activeSession?.max_general_ai_questions ?? 30) : (activeSession?.max_ai_questions ?? 20)}
          />
        </main>

        {/* Single responsive citation evidence drawer (inline on md+, overlay on mobile) */}
        {evidenceOpen && (
          <>
            <div
              className="fixed inset-0 z-40 bg-slate-950/50 md:hidden"
              onClick={() => setEvidenceOpen(false)}
              aria-hidden="true"
            />
            <aside
              aria-label="Citation evidence viewer"
              className="fixed inset-y-0 right-0 z-50 w-[min(22rem,92vw)] border-l border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-xl md:static md:z-auto md:w-80 xl:w-96 md:shrink-0 md:shadow-none min-h-0"
            >
              <EvidenceDrawer
                citations={drawerCitations}
                selectedEvidenceId={selectedEvidenceId}
                retrievalResults={retrievalOnlyResults}
                onSelectCitation={(cit) => setSelectedEvidenceId(cit.evidence_id)}
                onClose={() => setEvidenceOpen(false)}
              />
            </aside>
          </>
        )}
      </div>

      <ConfirmDialog
        open={switchOpen}
        title="Switch to personal PDFs?"
        description="This permanently clears the current demo documents and chat history, then opens a new temporary personal workspace. No demo consent or data will carry over."
        confirmLabel="Clear Demo & Start Personal"
        destructive
        busy={switchBusy}
        errorMessage={switchError}
        onConfirm={() => void handleSwitchToPersonal()}
        onCancel={() => {
          if (!switchBusy) setSwitchOpen(false);
        }}
      />

      {/* Explicit consent gate dialog */}
      <ConsentDialog
        open={consentDialogOpen}
        generalMode={chatMode === "general"}
        allowFallback={generalFallback}
        onChangeFallback={(value) => { setGeneralFallback(value); setGeneralConsented(false); }}
        onClose={() => {
          setConsentDialogOpen(false);
          setPendingConsentQuery(null);
        }}
        onUseRetrievalOnly={() => {
          if (chatMode === "general") setGeneralConsented(false);
          else setExternalConsented(false);
          setConsentDialogOpen(false);
          const q = pendingConsentQuery;
          setPendingConsentQuery(null);
          if (q && chatMode === "documents") {
            void handleSearchRetrievalOnly(q);
          }
        }}
        onAccept={() => {
          if (chatMode === "general") setGeneralConsented(true);
          else setExternalConsented(true);
          setConsentDialogOpen(false);
          const q = pendingConsentQuery;
          setPendingConsentQuery(null);
          if (q) {
            void handleSendQuery(q, true);
          }
        }}
      />
    </div>
  );
}
