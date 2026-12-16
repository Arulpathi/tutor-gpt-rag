// @vitest-environment node
import { createHash } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { POST as demoPost, maxDuration as demoMaxDuration } from "@/app/api/demo/route";
import { GET as healthGet, maxDuration as healthMaxDuration } from "@/app/api/health/route";
import { POST as proxyPost, maxDuration as proxyMaxDuration } from "@/app/api/v1/[...path]/route";
import { resetDemoStateForTests } from "@/lib/demo-state";

describe("Proxy and Demo Route Security Hardening", () => {
  const originalFetch = globalThis.fetch;
  const originalEnv = { ...process.env };

  beforeEach(() => {
    resetDemoStateForTests();
    process.env.DEMO_CORPUS_DIR = path.resolve(process.cwd(), "../data/samples");
    process.env.BACKEND_INTERNAL_URL = "http://127.0.0.1:8000";
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
    process.env = { ...originalEnv };
    vi.restoreAllMocks();
  });

  it("preserves Secure cookies in production even if X-Forwarded-Proto: http is spoofed and sets no-store", async () => {
    (process.env as Record<string, string | undefined>).NODE_ENV = "production";
    delete process.env.ALLOW_INSECURE_LOCAL_COOKIES;

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ session_id: "s1", csrf_token: "tok" }), {
        status: 201,
        headers: {
          "content-type": "application/json",
          "set-cookie": "tutorgpt_session=secret; HttpOnly; Path=/; SameSite=Lax; Secure",
        },
      }),
    ) as unknown as typeof fetch;

    const req = new NextRequest("https://tutorgpt.example.com/api/v1/sessions", {
      method: "POST",
      headers: { "x-forwarded-proto": "http" },
    });

    const res = await proxyPost(req, { params: Promise.resolve({ path: ["sessions"] }) });
    expect(res.status).toBe(201);
    expect(res.headers.get("cache-control")).toContain("no-store");
    expect(res.headers.get("set-cookie")).toContain("Secure");
    expect(res.headers.get("set-cookie")).toContain("HttpOnly");
  });

  it("rejects oversized streamed JSON bodies with 413 without calling upstream", async () => {
    const fetchSpy = vi.fn();
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    const chunk = new Uint8Array(40 * 1024).fill(97);
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(chunk);
        controller.enqueue(chunk);
        controller.close();
      },
    });

    const req = new NextRequest("http://127.0.0.1:3000/api/v1/chat", {
      method: "POST",
      body: stream,
      duplex: "half",
    } as never);

    const res = await proxyPost(req, { params: Promise.resolve({ path: ["chat"] }) });
    expect(res.status).toBe(413);
    const body = await res.json();
    expect(body.error_code).toBe("PAYLOAD_TOO_LARGE");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("returns 504 UPSTREAM_TIMEOUT when upstream request times out", async () => {
    const timeoutErr = new Error("Timed out");
    timeoutErr.name = "TimeoutError";
    globalThis.fetch = vi.fn().mockRejectedValue(timeoutErr) as unknown as typeof fetch;

    const req = new NextRequest("http://127.0.0.1:3000/api/v1/chat", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ query: "hello" }),
    });

    const res = await proxyPost(req, { params: Promise.resolve({ path: ["chat"] }) });
    expect(res.status).toBe(504);
    const body = await res.json();
    expect(body.error_code).toBe("UPSTREAM_TIMEOUT");
  });

  it("enforces CSRF on /api/demo when a session cookie exists instead of minting a duplicate session", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({ session_id: "sess-existing", csrf_token: "real-csrf-token" }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const req = new NextRequest("http://127.0.0.1:3000/api/demo", {
      method: "POST",
      headers: {
        cookie: "tutorgpt_session=existing-cookie-value",
        "x-csrf-token": "wrong-csrf",
      },
    });

    const res = await demoPost(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.error_code).toBe("CSRF_VALIDATION_FAILED");
    expect(fetchMock).toHaveBeenCalledTimes(1); // Only sessions/current check, zero session creation
  });

  it("coalesces concurrent /api/demo clicks and matches existing corpus files by SHA-256 hash", async () => {
    const corpusDir = process.env.DEMO_CORPUS_DIR!;
    const files = [
      "cs204_lecture_notes.pdf",
      "cs204_syllabus.pdf",
      "cs204_benchmark_guide.pdf",
      "untrusted_injection_sample.pdf",
    ];
    const hashes = await Promise.all(
      files.map(async (f, idx) => ({
        id: `doc-${idx}`,
        filename: idx === 0 ? "renamed_copy.pdf" : f,
        content_sha256: createHash("sha256")
          .update(await fs.readFile(path.join(corpusDir, f)))
          .digest("hex"),
        status: idx === 0 ? "ready" : "parsed",
      })),
    );

    let indexCallCount = 0;
    let uploadCallCount = 0;

    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/sessions/current")) {
        return new Response(
          JSON.stringify({
            session_id: "sess-coalesce",
            csrf_token: "csrf-ok",
            expires_at: "2026-12-16T10:00:00Z",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/documents") && init?.method === "GET") {
        // Artificial delay to force concurrent callers into inFlightDemoBySession coalescing
        await new Promise((r) => setTimeout(r, 25));
        return new Response(JSON.stringify({ items: hashes, total: hashes.length }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.endsWith("/api/v1/documents") && init?.method === "POST") {
        uploadCallCount += 1;
        return new Response(JSON.stringify({ id: "unexpected" }), { status: 201 });
      }
      if (url.endsWith("/index")) {
        indexCallCount += 1;
        return new Response(JSON.stringify({ status: "ready" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    }) as unknown as typeof fetch;

    const makeReq = () =>
      new NextRequest("http://127.0.0.1:3000/api/demo", {
        method: "POST",
        headers: {
          cookie: "tutorgpt_session=existing-cookie-value",
          "x-csrf-token": "csrf-ok",
        },
      });

    const [r1, r2] = await Promise.all([demoPost(makeReq()), demoPost(makeReq())]);
    expect(r1.status).toBe(200);
    expect(r2.status).toBe(200);

    const b1 = await r1.json();
    // Renamed doc-0 matched by SHA-256 (0 uploads!), only the 3 parsed docs got indexed once across both parallel requests
    expect(uploadCallCount).toBe(0);
    expect(indexCallCount).toBe(3);
    expect(b1.uploaded_count).toBe(0);
    expect(b1.indexed_count).toBe(3);
  });

  it("forwards BACKEND_PROXY_SECRET header cleanly to FastAPI without exposing it to callers", async () => {
    process.env.BACKEND_PROXY_SECRET = "service-secret-xyz-123";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ session_id: "s1", csrf_token: "tok" }), {
        status: 201,
        headers: { "content-type": "application/json" },
      }),
    );
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const req = new NextRequest("http://127.0.0.1:3000/api/v1/sessions", {
      method: "POST",
    });
    const res = await proxyPost(req, { params: Promise.resolve({ path: ["sessions"] }) });
    expect(res.status).toBe(201);
    const forwardedHeaders = fetchMock.mock.calls[0]?.[1]?.headers as Headers;
    expect(forwardedHeaders.get("x-tutorgpt-proxy-secret")).toBe("service-secret-xyz-123");
    expect(res.headers.get("x-tutorgpt-proxy-secret")).toBeNull();
  });

  it("rejects streamed upstream responses exceeding MAX_RESPONSE_PROXY_BYTES with 502", async () => {
    const bigChunk = new Uint8Array(2.5 * 1024 * 1024).fill(65);
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bigChunk);
        controller.enqueue(bigChunk);
        controller.close();
      },
    });
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(stream, {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    ) as unknown as typeof fetch;

    const req = new NextRequest("http://127.0.0.1:3000/api/v1/chat", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ query: "large response test" }),
    });
    const res = await proxyPost(req, { params: Promise.resolve({ path: ["chat"] }) });
    expect(res.status).toBe(502);
    const body = await res.json();
    expect(body.error_code).toBe("UPSTREAM_RESPONSE_TOO_LARGE");
  });

  it("forwards HF_SPACE_TOKEN Authorization header across proxy and health routes when set and aligns Vercel maxDuration", async () => {
    expect(proxyMaxDuration).toBeGreaterThanOrEqual(180);
    expect(demoMaxDuration).toBeGreaterThanOrEqual(240);
    expect(healthMaxDuration).toBeGreaterThanOrEqual(150);

    process.env.BACKEND_PROXY_SECRET = "service-secret-xyz-123";
    process.env.HF_SPACE_TOKEN = "hf_test_read_token_123";

    const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
      async (input) => {
      const url = String(input);
      if (url.endsWith("/ready")) {
        return new Response(JSON.stringify({ status: "ready" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ session_id: "s1", csrf_token: "tok" }), {
        status: 201,
        headers: { "content-type": "application/json" },
      });
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const proxyRes = await proxyPost(
      new NextRequest("https://tutorgpt.example.com/api/v1/sessions", { method: "POST" }),
      { params: Promise.resolve({ path: ["sessions"] }) },
    );
    expect(proxyRes.status).toBe(201);
    const proxyHeaders = fetchMock.mock.calls[0]?.[1]?.headers as Headers;
    expect(proxyHeaders.get("authorization")).toBe("Bearer hf_test_read_token_123");
    expect(proxyHeaders.get("x-tutorgpt-proxy-secret")).toBe("service-secret-xyz-123");
    expect(proxyRes.headers.get("authorization")).toBeNull();

    const healthRes = await healthGet();
    expect(healthRes.status).toBe(200);
    const healthHeaders = fetchMock.mock.calls[1]?.[1]?.headers as Headers;
    expect(healthHeaders.get("authorization")).toBe("Bearer hf_test_read_token_123");
    // Ensure redirect blocking is active on authenticated proxy and health fetches
    expect(fetchMock.mock.calls[0]?.[1]?.redirect).toBe("manual");
    expect(fetchMock.mock.calls[1]?.[1]?.redirect).toBe("manual");

    delete process.env.HF_SPACE_TOKEN;
    await healthGet();
    const openHeaders = fetchMock.mock.calls[2]?.[1]?.headers as Headers;
    expect(openHeaders.get("authorization")).toBeNull();
  });
});
