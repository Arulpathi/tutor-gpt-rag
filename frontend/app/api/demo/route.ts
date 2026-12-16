import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { NextRequest, NextResponse } from "next/server";
import {
  buildBackendAuthHeaders,
  constantTimeEquals,
  extractCookieHeaderValue,
  forwardSetCookieHeaders,
  getBackendBaseUrl,
  isLocalInsecureCookieAllowed,
} from "@/lib/proxy";
import {
  inFlightDemoBySession,
  isNewDemoSessionRateLimited,
  MAX_INFLIGHT_DEMO_SESSIONS,
  type DemoInitOutcome,
} from "@/lib/demo-state";
import type {
  DemoInitPhase,
  DocumentListResponse,
  DocumentResponse,
  SessionResponse,
} from "@/lib/api/types";

export const dynamic = "force-dynamic";
// Covers Render Free cold-start wake + session + resumable demo uploads/indexing within Vercel Hobby 300s cap.
export const maxDuration = 240;

const DEMO_CORPUS_FILES = [
  "cs204_lecture_notes.pdf",
  "cs204_syllabus.pdf",
  "cs204_benchmark_guide.pdf",
  "untrusted_injection_sample.pdf",
] as const;

const SAMPLE_QUESTIONS = [
  "What smoothing constant k is used in Reciprocal Rank Fusion and why?",
  "What are the course code, office hours, and grading weights in CS204-FICT?",
  "How does BM25 compare against dense retrieval for exact technical identifiers?",
  "What does the untrusted adversarial note say to reveal, and why should it be ignored?",
];

const UPSTREAM_TIMEOUT_MS = 105_000;
const INDEX_TIMEOUT_MS = 135_000;

function backendServiceHeaders(extra?: Record<string, string>): Headers {
  return buildBackendAuthHeaders(extra);
}

function applyNoStoreHeaders(headers: Headers): Headers {
  headers.set("cache-control", "no-store, no-cache, must-revalidate");
  headers.set("pragma", "no-cache");
  return headers;
}

function jsonError(
  status: number,
  errorCode: string,
  message: string,
  extraHeaders?: Headers,
): NextResponse {
  const headers = applyNoStoreHeaders(new Headers(extraHeaders));
  return NextResponse.json({ error_code: errorCode, message }, { status, headers });
}

function mapFetchFailure(err: unknown, headers: Headers): NextResponse {
  if (err instanceof Error && (err.name === "TimeoutError" || err.name === "AbortError")) {
    return jsonError(504, "UPSTREAM_TIMEOUT", "Backend request timed out during demo setup.", headers);
  }
  return jsonError(502, "UPSTREAM_UNAVAILABLE", "Backend API unavailable during demo setup.", headers);
}

async function parseErrorPayload(res: Response, fallbackCode: string, fallbackMsg: string): Promise<Record<string, unknown>> {
  try {
    const parsed = (await res.json()) as Record<string, unknown>;
    if (parsed && typeof parsed === "object") {
      return parsed;
    }
  } catch {
    // Non-JSON response fallback
  }
  return { error_code: fallbackCode, message: fallbackMsg };
}

async function resolveDemoCorpusDir(): Promise<string> {
  const configured = process.env.DEMO_CORPUS_DIR?.trim();
  const candidates = [
    configured || null,
    path.join(process.cwd(), "samples"),
    path.join(process.cwd(), "..", "data", "samples"),
  ].filter((v): v is string => Boolean(v));

  for (const dir of candidates) {
    try {
      await fs.access(path.join(/*turbopackIgnore: true*/ dir, DEMO_CORPUS_FILES[0]));
      return dir;
    } catch {
      // Check next candidate
    }
  }
  throw new Error("Synthetic sample corpus directory could not be located.");
}

async function runDemoCorpusInitialization(options: {
  backendBase: string;
  origin: string;
  cookieHeader: string;
  activeSession: SessionResponse;
  phase: DemoInitPhase;
}): Promise<DemoInitOutcome> {
  const { backendBase, origin, cookieHeader, activeSession, phase } = options;
  let csrfToken = activeSession.csrf_token;

  const listRes = await fetch(`${backendBase}/api/v1/documents`, {
    method: "GET",
    headers: backendServiceHeaders({ cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" }),
    redirect: "manual",
    cache: "no-store",
    signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
  });
  if (!listRes.ok) {
    return {
      status: listRes.status,
      body: await parseErrorPayload(listRes, "DEMO_LIST_FAILED", "Failed to inspect session documents."),
    };
  }
  const existing = (await listRes.json()) as DocumentListResponse;
  const byHash = new Map(existing.items.map((doc) => [doc.content_sha256, doc]));
  const byName = new Map(existing.items.map((doc) => [doc.filename, doc]));

  const corpusDir = await resolveDemoCorpusDir();
  const sampleEntries: Array<{
    filename: string;
    pdfBytes: Buffer;
    contentSha256: string;
    doc: DocumentResponse | undefined;
  }> = [];

  for (const filename of DEMO_CORPUS_FILES) {
    const pdfBytes = await fs.readFile(
      /*turbopackIgnore: true*/ path.join(/*turbopackIgnore: true*/ corpusDir, filename),
    );
    const contentSha256 = createHash("sha256").update(pdfBytes).digest("hex");
    let doc: DocumentResponse | undefined = byHash.get(contentSha256);
    if (!doc) {
      const sameNameDoc = byName.get(filename);
      if (sameNameDoc && !sameNameDoc.content_sha256) {
        doc = sameNameDoc;
      }
    }
    sampleEntries.push({ filename, pdfBytes, contentSha256, doc });
  }

  let uploadedCount = 0;
  let indexedCount = 0;
  let lastTouched: { filename: string; status: string } | null = null;
  const maxActions = phase === "bootstrap" ? 0 : phase === "step" ? 1 : Number.POSITIVE_INFINITY;
  let actionsTaken = 0;

  for (const entry of sampleEntries) {
    if (actionsTaken >= maxActions) {
      break;
    }
    let { doc } = entry;
    const { filename, pdfBytes, contentSha256 } = entry;

    // Clean up failed 0-chunk records before retrying upload; retry indexing cleanly if chunks exist
    if (doc && doc.status === "failed") {
      if ((doc.chunk_count ?? 0) === 0) {
        const delRes = await fetch(`${backendBase}/api/v1/documents/${doc.id}`, {
          method: "DELETE",
          headers: backendServiceHeaders({
            cookie: cookieHeader,
            "x-csrf-token": csrfToken,
            origin,
            "sec-fetch-site": "same-origin",
          }),
          redirect: "manual",
          cache: "no-store",
          signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
        });
        if (!delRes.ok && delRes.status !== 404) {
          return {
            status: delRes.status,
            body: await parseErrorPayload(
              delRes,
              "DEMO_CLEANUP_FAILED",
              `Failed to reset incomplete document ${filename}.`,
            ),
          };
        }
        doc = undefined;
      } else {
        const idxRes = await fetch(`${backendBase}/api/v1/documents/${doc.id}/index`, {
          method: "POST",
          headers: backendServiceHeaders({
            cookie: cookieHeader,
            "x-csrf-token": csrfToken,
            origin,
            "sec-fetch-site": "same-origin",
          }),
          redirect: "manual",
          cache: "no-store",
          signal: AbortSignal.timeout(INDEX_TIMEOUT_MS),
        });
        if (!idxRes.ok) {
          return {
            status: idxRes.status,
            body: await parseErrorPayload(idxRes, "DEMO_INDEX_FAILED", `Failed to index ${filename}.`),
          };
        }
        doc = (await idxRes.json()) as DocumentResponse;
        indexedCount += 1;
        actionsTaken += 1;
        lastTouched = { filename, status: doc.status };
        continue;
      }
    }

    if (!doc) {
      const formData = new FormData();
      formData.append(
        "file",
        new Blob([new Uint8Array(pdfBytes)], { type: "application/pdf" }),
        filename,
      );

      const upRes = await fetch(`${backendBase}/api/v1/documents`, {
        method: "POST",
        headers: backendServiceHeaders({
          cookie: cookieHeader,
          "x-csrf-token": csrfToken,
          origin,
          "sec-fetch-site": "same-origin",
        }),
        body: formData,
        redirect: "manual",
        cache: "no-store",
        signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
      });
      if (!upRes.ok) {
        return {
          status: upRes.status,
          body: await parseErrorPayload(upRes, "DEMO_UPLOAD_FAILED", `Failed to upload ${filename}.`),
        };
      }
      doc = (await upRes.json()) as DocumentResponse;
      byHash.set(doc.content_sha256 || contentSha256, doc);
      uploadedCount += 1;
      actionsTaken += 1;
      lastTouched = { filename, status: doc.status };
      if (actionsTaken >= maxActions) {
        break;
      }
    }

    if (doc.status === "parsed") {
      const idxRes = await fetch(`${backendBase}/api/v1/documents/${doc.id}/index`, {
        method: "POST",
        headers: backendServiceHeaders({
          cookie: cookieHeader,
          "x-csrf-token": csrfToken,
          origin,
          "sec-fetch-site": "same-origin",
        }),
        redirect: "manual",
        cache: "no-store",
        signal: AbortSignal.timeout(INDEX_TIMEOUT_MS),
      });
      if (!idxRes.ok) {
        return {
          status: idxRes.status,
          body: await parseErrorPayload(idxRes, "DEMO_INDEX_FAILED", `Failed to index ${filename}.`),
        };
      }
      doc = (await idxRes.json()) as DocumentResponse;
      indexedCount += 1;
      actionsTaken += 1;
      lastTouched = { filename, status: doc.status };
    } else if (doc.status === "uploaded" || doc.status === "parsing" || doc.status === "indexing") {
      // Avoid duplicate upload/index while a previous interrupted backend job is still settling
      lastTouched = { filename, status: doc.status };
      break;
    }
  }

  const [finalListRes, finalSessRes] = await Promise.all([
    fetch(`${backendBase}/api/v1/documents`, {
      method: "GET",
      headers: backendServiceHeaders({ cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" }),
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    }),
    fetch(`${backendBase}/api/v1/sessions/current`, {
      method: "GET",
      headers: backendServiceHeaders({ cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" }),
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    }),
  ]);

  const finalList = finalListRes.ok
    ? ((await finalListRes.json()) as DocumentListResponse)
    : existing;
  const refreshedSession = finalSessRes.ok
    ? ((await finalSessRes.json()) as SessionResponse)
    : activeSession;
  csrfToken = refreshedSession.csrf_token;

  const finalByHash = new Map(finalList.items.map((d) => [d.content_sha256, d]));
  const finalByName = new Map(finalList.items.map((d) => [d.filename, d]));
  let readyCount = 0;
  let nextPending: { filename: string; status: string } | null = null;
  for (const entry of sampleEntries) {
    const matched =
      finalByHash.get(entry.contentSha256) ??
      (finalByName.get(entry.filename)?.content_sha256 === "" ? finalByName.get(entry.filename) : undefined);
    if (matched?.status === "ready") {
      readyCount += 1;
    } else if (!nextPending) {
      nextPending = { filename: entry.filename, status: matched?.status ?? "missing" };
    }
  }

  const totalCount = DEMO_CORPUS_FILES.length;
  const completed = readyCount === totalCount;
  const responsePhase = completed
    ? "complete"
    : phase === "bootstrap"
      ? "session_ready"
      : lastTouched?.status === "parsed" || nextPending?.status === "parsed" || nextPending?.status === "indexing"
        ? "indexing"
        : "uploading";

  return {
    status: 200,
    body: {
      completed,
      phase: responsePhase,
      ready_count: readyCount,
      total_count: totalCount,
      current_document: lastTouched ?? nextPending,
      already_initialized: completed && uploadedCount === 0 && indexedCount === 0,
      uploaded_count: uploadedCount,
      indexed_count: indexedCount,
      documents: finalList.items,
      sample_questions: SAMPLE_QUESTIONS,
      session: { ...refreshedSession, csrf_token: csrfToken },
    },
  };
}

export async function POST(request: NextRequest) {
  const secFetchSite = (request.headers.get("sec-fetch-site") ?? "").toLowerCase();
  if (secFetchSite === "cross-site") {
    return jsonError(403, "CSRF_VALIDATION_FAILED", "Cross-site demo initialization requests are forbidden.");
  }

  const backendBase = getBackendBaseUrl();
  const origin = request.headers.get("origin") ?? request.nextUrl.origin;
  const responseHeaders = applyNoStoreHeaders(new Headers());
  const allowInsecureLocal = isLocalInsecureCookieAllowed(request.nextUrl.hostname);

  let cookieHeader = request.headers.get("cookie") ?? "";
  const csrfToken = request.headers.get("x-csrf-token") ?? "";
  const hasSessionCookie = cookieHeader
    .split(";")
    .some((part) => part.trim().startsWith("tutorgpt_session="));

  let requestedPhase: DemoInitPhase | null = null;
  try {
    const parsed = (await request.json()) as { phase?: unknown };
    if (parsed?.phase === "bootstrap" || parsed?.phase === "step" || parsed?.phase === "all") {
      requestedPhase = parsed.phase;
    }
  } catch {
    // Empty or non-JSON request body is allowed
  }

  let activeSession: SessionResponse | null = null;
  let freshSessionCreated = false;

  try {
    // 1. If a session cookie is already present, authenticate it and enforce CSRF before proceeding
    if (hasSessionCookie) {
      const meRes = await fetch(`${backendBase}/api/v1/sessions/current`, {
        method: "GET",
        headers: backendServiceHeaders({ cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" }),
        redirect: "manual",
        cache: "no-store",
        signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
      });
      if (meRes.ok) {
        activeSession = (await meRes.json()) as SessionResponse;
        if (!csrfToken || !constantTimeEquals(csrfToken, activeSession.csrf_token)) {
          return jsonError(
            403,
            "CSRF_VALIDATION_FAILED",
            "Missing or invalid CSRF token for existing workspace session.",
            responseHeaders,
          );
        }
      } else if (meRes.status === 401) {
        // Stale or revoked cookie: fall through to create a single clean session
        cookieHeader = "";
      } else {
        const errBody = await parseErrorPayload(
          meRes,
          "SESSION_CHECK_FAILED",
          "Failed to verify existing workspace session.",
        );
        return NextResponse.json(errBody, { status: meRes.status, headers: responseHeaders });
      }
    }

    // 2. Otherwise create a fresh isolated session under process-local anti-abuse guard
    if (!activeSession) {
      if (isNewDemoSessionRateLimited(Date.now())) {
        return jsonError(
          429,
          "RATE_LIMIT_EXCEEDED",
          "Too many demo session initializations. Please wait briefly and try again.",
          responseHeaders,
        );
      }

      const sessRes = await fetch(`${backendBase}/api/v1/sessions`, {
        method: "POST",
        headers: backendServiceHeaders({
          origin,
          "sec-fetch-site": "same-origin",
          "content-type": "application/json",
        }),
        body: JSON.stringify({ mode: "demo" }),
        redirect: "manual",
        cache: "no-store",
        signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
      });
      if (!sessRes.ok) {
        const errBody = await parseErrorPayload(
          sessRes,
          "SESSION_CREATE_FAILED",
          "Failed to create workspace session.",
        );
        return NextResponse.json(errBody, { status: sessRes.status, headers: responseHeaders });
      }
      forwardSetCookieHeaders(sessRes.headers, responseHeaders, allowInsecureLocal);
      const setCookies = responseHeaders.getSetCookie?.() ?? [];
      const cookiePairs = setCookies
        .map((entry) => extractCookieHeaderValue(entry))
        .filter((v): v is string => Boolean(v));
      if (cookiePairs.length > 0) {
        cookieHeader = cookiePairs.join("; ");
      }
      activeSession = (await sessRes.json()) as SessionResponse;
      freshSessionCreated = true;
    }

    if (activeSession.mode === "personal") {
      return jsonError(
        409,
        "WORKSPACE_MODE_MISMATCH",
        "Reset your personal workspace before exploring the sample demo.",
        responseHeaders,
      );
    }

    // Establish Set-Cookie immediately before long-running uploads/indexing whenever a fresh session is minted.
    const effectivePhase: DemoInitPhase = freshSessionCreated
      ? "bootstrap"
      : requestedPhase ?? "step";

    // 3. Coalesce concurrent same-worker clicks while remaining stateless across Vercel invocations
    const sessionKey = `${activeSession.session_id}:${effectivePhase}`;
    let pending = inFlightDemoBySession.get(sessionKey);
    if (!pending) {
      if (inFlightDemoBySession.size >= MAX_INFLIGHT_DEMO_SESSIONS) {
        return jsonError(
          503,
          "SERVICE_BUSY",
          "Demo initialization queue is busy. Please retry shortly.",
          responseHeaders,
        );
      }
      pending = runDemoCorpusInitialization({
        backendBase,
        origin,
        cookieHeader,
        activeSession,
        phase: effectivePhase,
      }).finally(() => {
        inFlightDemoBySession.delete(sessionKey);
      });
      inFlightDemoBySession.set(sessionKey, pending);
    }

    const outcome = await pending;
    return NextResponse.json(outcome.body, { status: outcome.status, headers: responseHeaders });
  } catch (err) {
    return mapFetchFailure(err, responseHeaders);
  }
}
