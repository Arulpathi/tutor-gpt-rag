import type {
  ApiErrorEnvelope,
  ChatRequest,
  ChatResponse,
  ConversationCreateRequest,
  ConversationDeleteResponse,
  ConversationDetailResponse,
  ConversationListResponse,
  ConversationSummaryResponse,
  DemoInitResponse,
  DocumentChunkListResponse,
  DocumentDeleteResponse,
  DocumentListResponse,
  DocumentResponse,
  ReadinessResponse,
  RetrievalSearchRequest,
  RetrievalSearchResponse,
  SessionDeleteResponse,
  SessionMode,
  SessionResponse,
  WorkspaceCapabilitiesResponse,
} from "./types";

export class ApiClientError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;

  constructor(
    message: string,
    options: {
      status: number;
      errorCode?: string;
      requestId?: string | null;
      retryAfterSeconds?: number | null;
    },
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = options.status;
    this.errorCode = options.errorCode ?? "UNKNOWN_ERROR";
    this.requestId = options.requestId ?? null;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
  }

  get isSessionExpired(): boolean {
    return this.status === 401 || this.errorCode === "UNAUTHORIZED";
  }

  get isRateLimited(): boolean {
    return (
      this.status === 429 ||
      this.errorCode === "RATE_LIMIT_EXCEEDED" ||
      this.errorCode === "LLM_PROVIDER_RATE_LIMITED"
    );
  }
}

export function mapFriendlyErrorMessage(err: unknown): string {
  if (!(err instanceof ApiClientError)) {
    return err instanceof Error ? err.message : "An unexpected network error occurred.";
  }

  switch (err.errorCode) {
    case "OCR_REQUIRED":
      return "This PDF appears scanned or image-only. Digital selectable-text PDFs are required (OCR is planned post-V1).";
    case "PDF_ENCRYPTED":
      return "Password-protected or encrypted PDFs are not supported.";
    case "UNSUPPORTED_MEDIA_TYPE":
      return "Only valid PDF files (.pdf with %PDF header) are accepted.";
    case "PAYLOAD_TOO_LARGE":
      return err.message || "File exceeds the allowed upload size limit.";
    case "STORAGE_QUOTA_EXCEEDED":
    case "SESSION_STORAGE_QUOTA_EXCEEDED":
    case "DOCUMENT_QUOTA_EXCEEDED":
    case "PAGE_LIMIT_EXCEEDED":
    case "CHUNK_LIMIT_EXCEEDED":
      return err.message || "Session document limit reached. Delete an unused PDF first.";
    case "INGESTION_BUSY":
      return "The document processor is busy with another PDF right now. Wait a few seconds and click retry.";
    case "PERSONAL_WORKSPACE_DISABLED":
      return "Personal PDF workspaces are currently disabled on this server. Try Explore Demo instead.";
    case "PUBLIC_SYNTHETIC_DEMO_ONLY":
      return "Demo sessions accept sample PDFs only. Reset your session and choose Study My Documents to upload your own PDFs.";
    case "CONVERSATION_QUOTA_EXCEEDED":
      return "Maximum conversation limit reached for this session. Delete an old conversation to create a new one.";
    case "CONVERSATION_MESSAGE_LIMIT_REACHED":
      return "This conversation reached its message limit. Start a new conversation to continue.";
    case "CONVERSATION_TURN_IN_PROGRESS":
      return "Please wait for the current answer to finish before sending another question.";
    case "GENERAL_PROCESSING_CONSENT_REQUIRED":
      return "Consent is required before sending general chat prompts to external AI.";
    case "CHAT_MODE_MISMATCH":
      return "Start a new conversation in the selected chat mode.";
    case "EXTERNAL_PROCESSING_CONSENT_REQUIRED":
      return "Explicit confirmation is required before sending document excerpts to the external Groq LLM.";
    case "SOURCE_DELETED_DURING_GENERATION":
      return "A selected source document was deleted before answer generation completed.";
    case "UNAUTHORIZED":
      return "Your anonymous workspace session expired or was cleared. Start a new session to continue.";
    case "RATE_LIMIT_EXCEEDED":
    case "LLM_PROVIDER_RATE_LIMITED":
      return err.retryAfterSeconds
        ? `Rate limit reached. Try again in ${err.retryAfterSeconds}s.`
        : "Rate limit reached. Please wait briefly before retrying.";
    default:
      return err.message;
  }
}

// Strict in-memory CSRF holder (paired with HttpOnly session cookie; never saved in localStorage)
let inMemoryCsrfToken: string | null = null;

export function setInMemoryCsrfToken(token: string | null): void {
  inMemoryCsrfToken = token;
}

export function getInMemoryCsrfToken(): string | null {
  return inMemoryCsrfToken;
}

async function parseErrorResponse(res: Response): Promise<ApiClientError> {
  const retryAfterHeader = res.headers.get("retry-after");
  const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : null;
  let envelope: ApiErrorEnvelope = {};
  try {
    envelope = (await res.json()) as ApiErrorEnvelope;
  } catch {
    envelope = {};
  }
  return new ApiClientError(
    envelope.message || `Request failed with status ${res.status}.`,
    {
      status: res.status,
      errorCode: envelope.error_code || (res.status === 401 ? "UNAUTHORIZED" : "HTTP_ERROR"),
      requestId: envelope.request_id || res.headers.get("x-request-id"),
      retryAfterSeconds: Number.isFinite(retryAfter) ? retryAfter : null,
    },
  );
}

async function requestJson<T>(
  path: string,
  options: RequestInit & { requireCsrf?: boolean } = {},
): Promise<T> {
  const { requireCsrf = false, headers: customHeaders, ...rest } = options;
  const headers = new Headers(customHeaders);
  if (requireCsrf && inMemoryCsrfToken) {
    headers.set("x-csrf-token", inMemoryCsrfToken);
  }
  if (rest.body && typeof rest.body === "string" && !headers.has("content-type")) {
    headers.set("content-type", "application/json");
  }

  let res: Response;
  try {
    res = await fetch(path, {
      ...rest,
      headers,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiClientError("Network request failed. Check that the service is running.", {
      status: 0,
      errorCode: "NETWORK_ERROR",
    });
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  return (await res.json()) as T;
}

export const apiClient = {
  async getReadiness(): Promise<ReadinessResponse> {
    return requestJson<ReadinessResponse>("/api/health", { method: "GET" });
  },

  async getCapabilities(): Promise<WorkspaceCapabilitiesResponse> {
    return requestJson<WorkspaceCapabilitiesResponse>("/api/v1/sessions/capabilities", {
      method: "GET",
    });
  },

  async createSession(mode?: SessionMode): Promise<SessionResponse> {
    const data = await requestJson<SessionResponse>("/api/v1/sessions", {
      method: "POST",
      ...(mode ? { body: JSON.stringify({ mode }) } : {}),
    });
    setInMemoryCsrfToken(data.csrf_token);
    return data;
  },

  async getCurrentSession(): Promise<SessionResponse> {
    const data = await requestJson<SessionResponse>("/api/v1/sessions/current", { method: "GET" });
    setInMemoryCsrfToken(data.csrf_token);
    return data;
  },

  async deleteCurrentSession(): Promise<SessionDeleteResponse> {
    const data = await requestJson<SessionDeleteResponse>("/api/v1/sessions/current", {
      method: "DELETE",
      requireCsrf: true,
    });
    setInMemoryCsrfToken(null);
    return data;
  },

  async initDemo(
    onProgress?: (state: DemoInitResponse) => void,
    options?: { retryDelayBaseMs?: number; pollDelayMs?: number },
  ): Promise<DemoInitResponse> {
    const retryDelayBaseMs = options?.retryDelayBaseMs ?? 3000;
    const pollDelayMs = options?.pollDelayMs ?? 2000;
    const isTransientFailure = (err: unknown): boolean =>
      err instanceof ApiClientError
        ? [429, 502, 503, 504].includes(err.status) || err.status === 0
        : true;

    const callDemoPhase = async (phase: "bootstrap" | "step"): Promise<DemoInitResponse> => {
      const data = await requestJson<DemoInitResponse>("/api/demo", {
        method: "POST",
        requireCsrf: Boolean(inMemoryCsrfToken),
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ phase }),
      });
      if (data.session?.csrf_token) {
        setInMemoryCsrfToken(data.session.csrf_token);
      }
      return data;
    };

    let state = await callDemoPhase("bootstrap");
    onProgress?.(state);
    if (state.completed !== false) {
      return { ...state, completed: true };
    }

    const MAX_DEMO_STEPS = 24;
    const MAX_TRANSIENT_RETRIES_PER_STEP = 4;
    let totalUploaded = state.uploaded_count ?? 0;
    let totalIndexed = state.indexed_count ?? 0;

    for (let stepIdx = 0; stepIdx < MAX_DEMO_STEPS && state.completed === false; stepIdx += 1) {
      let stepResult: DemoInitResponse | null = null;
      for (let attempt = 0; attempt <= MAX_TRANSIENT_RETRIES_PER_STEP; attempt += 1) {
        try {
          stepResult = await callDemoPhase("step");
          break;
        } catch (err) {
          if (attempt >= MAX_TRANSIENT_RETRIES_PER_STEP || !isTransientFailure(err)) {
            throw err;
          }
          const delayMs = Math.min(10_000, retryDelayBaseMs * (attempt + 1));
          await new Promise((r) => setTimeout(r, delayMs));
        }
      }
      if (!stepResult) {
        break;
      }
      totalUploaded += stepResult.uploaded_count ?? 0;
      totalIndexed += stepResult.indexed_count ?? 0;
      state = {
        ...stepResult,
        uploaded_count: totalUploaded,
        indexed_count: totalIndexed,
      };
      onProgress?.(state);

      if (state.completed !== false) {
        return { ...state, completed: true };
      }
      if (
        (stepResult.uploaded_count ?? 0) === 0 &&
        (stepResult.indexed_count ?? 0) === 0 &&
        stepResult.current_document &&
        ["uploaded", "parsing", "indexing"].includes(stepResult.current_document.status)
      ) {
        await new Promise((r) => setTimeout(r, pollDelayMs));
      }
    }

    if (state.completed === false) {
      throw new ApiClientError(
        `Sample initialization paused at ${state.ready_count ?? 0}/${state.total_count ?? 4} ready documents. Your session is saved — click Resume to finish.`,
        { status: 504, errorCode: "DEMO_INIT_INCOMPLETE" },
      );
    }
    return state;
  },

  async listDocuments(): Promise<DocumentListResponse> {
    return requestJson<DocumentListResponse>("/api/v1/documents", { method: "GET" });
  },

  uploadDocument(
    file: File,
    onProgress?: (percent: number) => void,
  ): Promise<DocumentResponse> {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/v1/documents");
      xhr.withCredentials = true;
      if (inMemoryCsrfToken) {
        xhr.setRequestHeader("x-csrf-token", inMemoryCsrfToken);
      }

      if (xhr.upload && onProgress) {
        xhr.upload.addEventListener("progress", (evt) => {
          if (evt.lengthComputable && evt.total > 0) {
            onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
          }
        });
      }

      xhr.addEventListener("load", () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText) as DocumentResponse);
          } catch {
            reject(
              new ApiClientError("Server returned unreadable upload JSON.", {
                status: xhr.status,
                errorCode: "INVALID_RESPONSE",
              }),
            );
          }
          return;
        }
        let envelope: ApiErrorEnvelope = {};
        try {
          envelope = JSON.parse(xhr.responseText) as ApiErrorEnvelope;
        } catch {
          envelope = {};
        }
        reject(
          new ApiClientError(
            envelope.message || `Upload failed with status ${xhr.status}.`,
            {
              status: xhr.status,
              errorCode: envelope.error_code || "UPLOAD_FAILED",
              requestId: envelope.request_id || xhr.getResponseHeader("x-request-id"),
            },
          ),
        );
      });

      xhr.addEventListener("error", () => {
        reject(
          new ApiClientError("Upload failed due to a network error.", {
            status: 0,
            errorCode: "NETWORK_ERROR",
          }),
        );
      });

      const body = new FormData();
      body.append("file", file);
      xhr.send(body);
    });
  },

  async indexDocument(documentId: string): Promise<DocumentResponse> {
    return requestJson<DocumentResponse>(`/api/v1/documents/${documentId}/index`, {
      method: "POST",
      requireCsrf: true,
    });
  },

  async deleteDocument(documentId: string): Promise<DocumentDeleteResponse> {
    return requestJson<DocumentDeleteResponse>(`/api/v1/documents/${documentId}`, {
      method: "DELETE",
      requireCsrf: true,
    });
  },

  async getDocumentChunks(
    documentId: string,
    limit = 50,
    offset = 0,
  ): Promise<DocumentChunkListResponse> {
    return requestJson<DocumentChunkListResponse>(
      `/api/v1/documents/${documentId}/chunks?limit=${limit}&offset=${offset}`,
      { method: "GET" },
    );
  },

  async searchRetrieval(payload: RetrievalSearchRequest): Promise<RetrievalSearchResponse> {
    return requestJson<RetrievalSearchResponse>("/api/v1/retrieval/search", {
      method: "POST",
      requireCsrf: true,
      body: JSON.stringify(payload),
    });
  },

  async listConversations(limit = 30, offset = 0): Promise<ConversationListResponse> {
    return requestJson<ConversationListResponse>(
      `/api/v1/conversations?limit=${limit}&offset=${offset}`,
      { method: "GET" },
    );
  },

  async createConversation(
    payload: ConversationCreateRequest,
  ): Promise<ConversationSummaryResponse> {
    return requestJson<ConversationSummaryResponse>("/api/v1/conversations", {
      method: "POST",
      requireCsrf: true,
      body: JSON.stringify(payload),
    });
  },

  async getConversation(
    conversationId: string,
    limit = 50,
    offset = 0,
  ): Promise<ConversationDetailResponse> {
    return requestJson<ConversationDetailResponse>(
      `/api/v1/conversations/${conversationId}?limit=${limit}&offset=${offset}`,
      { method: "GET" },
    );
  },

  async deleteConversation(conversationId: string): Promise<ConversationDeleteResponse> {
    return requestJson<ConversationDeleteResponse>(`/api/v1/conversations/${conversationId}`, {
      method: "DELETE",
      requireCsrf: true,
    });
  },

  async sendChatTurn(payload: ChatRequest, onDelta?: (text: string, reset?: boolean) => void): Promise<ChatResponse> {
    if (onDelta) {
      const headers = new Headers({"content-type": "application/json", "accept": "application/x-ndjson"});
      if (inMemoryCsrfToken) headers.set("x-csrf-token", inMemoryCsrfToken);
      const res = await fetch("/api/v1/chat", {
        method: "POST", headers, credentials: "same-origin", cache: "no-store",
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw await parseErrorResponse(res);
      // Older backends and mocked browser tests can return the original JSON format.
      if (!res.headers.get("content-type")?.includes("application/x-ndjson")) return res.json();
      if (!res.body) throw new Error("Empty response stream");
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let result: ChatResponse | undefined;
      let bytes = 0;
      try {
        while (true) {
          const {done, value} = await reader.read();
          if (done) break;
          bytes += value.byteLength;
          if (bytes > 4 * 1024 * 1024) throw new Error("Response exceeded size limit.");
          buffer += decoder.decode(value, {stream: true});
          let newline: number;
          while ((newline = buffer.indexOf("\n")) !== -1) {
            const line = buffer.slice(0, newline);
            buffer = buffer.slice(newline + 1);
            if (!line.trim()) continue;
            const event = JSON.parse(line);
            if (event.type === "delta" && typeof event.text === "string") onDelta(event.text);
            if (event.type === "reset") onDelta("", true);
            if (event.type === "result") result = event.data as ChatResponse;
            if (event.type === "error") throw new ApiClientError(event.message, {
              status: event.status, errorCode: event.error_code,
              retryAfterSeconds: event.retry_after ? Number(event.retry_after) : null,
            });
          }
        }
        if (!result) throw new Error("Response interrupted. Check your conversation before retrying.");
        return result;
      } finally {
        await reader.cancel().catch(() => undefined);
        reader.releaseLock();
      }
    }
    return requestJson<ChatResponse>("/api/v1/chat", {
      method: "POST",
      requireCsrf: true,
      body: JSON.stringify(payload),
    });
  },
};
