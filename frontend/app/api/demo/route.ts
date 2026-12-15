import fs from "node:fs/promises";
import path from "node:path";
import { NextRequest, NextResponse } from "next/server";
import {
  extractCookieHeaderValue,
  forwardSetCookieHeaders,
  getBackendBaseUrl,
  isHttpsRequest,
} from "@/lib/proxy";
import type { DocumentListResponse, DocumentResponse, SessionResponse } from "@/lib/api/types";

export const dynamic = "force-dynamic";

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

async function resolveDemoCorpusDir(): Promise<string> {
  const candidates = [
    process.env.DEMO_CORPUS_DIR,
    path.resolve(process.cwd(), "samples"),
    path.resolve(process.cwd(), "../data/samples"),
  ].filter((v): v is string => Boolean(v));

  for (const dir of candidates) {
    try {
      await fs.access(path.join(dir, DEMO_CORPUS_FILES[0]));
      return dir;
    } catch {
      // Check next candidate
    }
  }
  throw new Error("Synthetic sample corpus directory could not be located.");
}

export async function POST(request: NextRequest) {
  const backendBase = getBackendBaseUrl();
  const origin = request.headers.get("origin") ?? request.nextUrl.origin;
  const responseHeaders = new Headers();
  const isHttps = isHttpsRequest(request);

  let cookieHeader = request.headers.get("cookie") ?? "";
  let csrfToken = request.headers.get("x-csrf-token") ?? "";
  let activeSession: SessionResponse | null = null;

  // 1. Validate existing session or initialize a session-isolated one
  if (cookieHeader && csrfToken) {
    const meRes = await fetch(`${backendBase}/api/v1/sessions/current`, {
      method: "GET",
      headers: { cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" },
      cache: "no-store",
    });
    if (meRes.ok) {
      activeSession = (await meRes.json()) as SessionResponse;
      csrfToken = activeSession.csrf_token;
    } else {
      cookieHeader = "";
      csrfToken = "";
    }
  }

  if (!activeSession) {
    const sessRes = await fetch(`${backendBase}/api/v1/sessions`, {
      method: "POST",
      headers: { origin, "sec-fetch-site": "same-origin" },
      cache: "no-store",
    });
    if (!sessRes.ok) {
      const errText = await sessRes.text();
      return new NextResponse(errText, {
        status: sessRes.status,
        headers: { "content-type": sessRes.headers.get("content-type") ?? "application/json" },
      });
    }
    forwardSetCookieHeaders(sessRes.headers, responseHeaders, isHttps);
    const setCookies = responseHeaders.getSetCookie?.() ?? [];
    const cookiePairs = setCookies
      .map((entry) => extractCookieHeaderValue(entry))
      .filter((v): v is string => Boolean(v));
    if (cookiePairs.length > 0) {
      cookieHeader = cookiePairs.join("; ");
    }
    activeSession = (await sessRes.json()) as SessionResponse;
    csrfToken = activeSession.csrf_token;
  }

  // 2. Inspect existing documents to ensure idempotency on repeated clicks
  const listRes = await fetch(`${backendBase}/api/v1/documents`, {
    method: "GET",
    headers: { cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" },
    cache: "no-store",
  });
  if (!listRes.ok) {
    return NextResponse.json(
      { error_code: "DEMO_LIST_FAILED", message: "Failed to inspect session documents." },
      { status: listRes.status, headers: responseHeaders },
    );
  }
  const existing = (await listRes.json()) as DocumentListResponse;
  const byName = new Map(existing.items.map((doc) => [doc.filename, doc]));

  const corpusDir = await resolveDemoCorpusDir();
  let uploadedCount = 0;
  let indexedCount = 0;

  for (const filename of DEMO_CORPUS_FILES) {
    let doc = byName.get(filename);
    if (!doc) {
      const pdfBytes = await fs.readFile(path.join(corpusDir, filename));
      const formData = new FormData();
      formData.append(
        "file",
        new Blob([new Uint8Array(pdfBytes)], { type: "application/pdf" }),
        filename,
      );

      const upRes = await fetch(`${backendBase}/api/v1/documents`, {
        method: "POST",
        headers: {
          cookie: cookieHeader,
          "x-csrf-token": csrfToken,
          origin,
          "sec-fetch-site": "same-origin",
        },
        body: formData,
        cache: "no-store",
      });
      if (!upRes.ok) {
        const errBody = await upRes.text();
        return new NextResponse(errBody, {
          status: upRes.status,
          headers: {
            ...Object.fromEntries(responseHeaders.entries()),
            "content-type": upRes.headers.get("content-type") ?? "application/json",
          },
        });
      }
      doc = (await upRes.json()) as DocumentResponse;
      uploadedCount += 1;
    }

    if (doc.status !== "ready") {
      const idxRes = await fetch(`${backendBase}/api/v1/documents/${doc.id}/index`, {
        method: "POST",
        headers: {
          cookie: cookieHeader,
          "x-csrf-token": csrfToken,
          origin,
          "sec-fetch-site": "same-origin",
        },
        cache: "no-store",
      });
      if (!idxRes.ok) {
        const errBody = await idxRes.text();
        return new NextResponse(errBody, {
          status: idxRes.status,
          headers: {
            ...Object.fromEntries(responseHeaders.entries()),
            "content-type": idxRes.headers.get("content-type") ?? "application/json",
          },
        });
      }
      indexedCount += 1;
    }
  }

  const finalListRes = await fetch(`${backendBase}/api/v1/documents`, {
    method: "GET",
    headers: { cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" },
    cache: "no-store",
  });
  const finalList = (await finalListRes.json()) as DocumentListResponse;

  const finalSessRes = await fetch(`${backendBase}/api/v1/sessions/current`, {
    method: "GET",
    headers: { cookie: cookieHeader, origin, "sec-fetch-site": "same-origin" },
    cache: "no-store",
  });
  const refreshedSession = finalSessRes.ok
    ? ((await finalSessRes.json()) as SessionResponse)
    : activeSession;

  return NextResponse.json(
    {
      already_initialized: uploadedCount === 0 && indexedCount === 0,
      uploaded_count: uploadedCount,
      indexed_count: indexedCount,
      documents: finalList.items,
      sample_questions: SAMPLE_QUESTIONS,
      session: refreshedSession,
    },
    { status: 200, headers: responseHeaders },
  );
}
