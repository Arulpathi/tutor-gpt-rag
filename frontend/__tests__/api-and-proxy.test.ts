import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient, ApiClientError, getInMemoryCsrfToken, mapFriendlyErrorMessage, setInMemoryCsrfToken } from "@/lib/api/client";
import {
  isAllowedApiPath,
  isLocalInsecureCookieAllowed,
  MAX_RESPONSE_PROXY_BYTES,
  normalizeSetCookieForProxy,
  resolveRequestBodyLimit,
  resolveUpstreamTimeoutMs,
} from "@/lib/proxy";
import { sanitizeMarkdownUrl } from "@/components/features/safe-markdown";

describe("Proxy allowlist and API error mapping", () => {
  it("allows only documented FastAPI route patterns and rejects traversal", () => {
    expect(isAllowedApiPath(["sessions"])).toBe(true);
    expect(isAllowedApiPath(["sessions", "current"])).toBe(true);
    expect(isAllowedApiPath(["sessions", "capabilities"])).toBe(true);
    expect(isAllowedApiPath(["documents"])).toBe(true);
    expect(isAllowedApiPath(["documents", "11111111-1111-4111-8111-111111111111", "index"])).toBe(true);
    expect(isAllowedApiPath(["retrieval", "search"])).toBe(true);
    expect(isAllowedApiPath(["conversations", "11111111-1111-4111-8111-111111111111"])).toBe(true);
    expect(isAllowedApiPath(["chat"])).toBe(true);

    expect(isAllowedApiPath(["..", "admin"])).toBe(false);
    expect(isAllowedApiPath(["documents", "not-a-uuid"])).toBe(false);
    expect(isAllowedApiPath(["unknown"])).toBe(false);
    expect(isAllowedApiPath([])).toBe(false);
  });

  it("maps structured backend error codes to user-safe messages and classifies expiry/rate-limit", () => {
    const ocrErr = new ApiClientError("OCR needed", { status: 422, errorCode: "OCR_REQUIRED" });
    expect(mapFriendlyErrorMessage(ocrErr)).toContain("scanned or image-only");

    const rlErr = new ApiClientError("Slow down", {
      status: 429,
      errorCode: "RATE_LIMIT_EXCEEDED",
      retryAfterSeconds: 12,
    });
    expect(rlErr.isRateLimited).toBe(true);
    expect(mapFriendlyErrorMessage(rlErr)).toContain("12s");

    const expErr = new ApiClientError("Expired", { status: 401, errorCode: "UNAUTHORIZED" });
    expect(expErr.isSessionExpired).toBe(true);
    expect(mapFriendlyErrorMessage(expErr)).toContain("expired");
  });

  it("keeps CSRF token in memory only and never writes it to localStorage or sessionStorage", () => {
    localStorage.clear();
    sessionStorage.clear();
    setInMemoryCsrfToken("csrf_secret_test_value");
    expect(getInMemoryCsrfToken()).toBe("csrf_secret_test_value");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    setInMemoryCsrfToken(null);
  });

  it("blocks javascript: and data: URLs while allowing https links", () => {
    expect(sanitizeMarkdownUrl("javascript:alert(1)")).toBe("");
    expect(sanitizeMarkdownUrl("data:text/html,<script>alert(1)</script>")).toBe("");
    expect(sanitizeMarkdownUrl("vbscript:msgbox(1)")).toBe("");
    expect(sanitizeMarkdownUrl("https://example.org/paper")).toBe("https://example.org/paper");
  });

  it("never strips Secure in production without explicit local opt-in and localhost hostname", () => {
    const originalEnv = process.env.NODE_ENV;
    const originalAllow = process.env.ALLOW_INSECURE_LOCAL_COOKIES;
    try {
      (process.env as Record<string, string | undefined>).NODE_ENV = "production";
      delete process.env.ALLOW_INSECURE_LOCAL_COOKIES;

      expect(isLocalInsecureCookieAllowed("tutorgpt.vercel.app")).toBe(false);
      expect(isLocalInsecureCookieAllowed("localhost")).toBe(false);

      const raw = "tutorgpt_session=abc123; HttpOnly; Path=/; SameSite=Lax; Secure";
      expect(normalizeSetCookieForProxy(raw, isLocalInsecureCookieAllowed("tutorgpt.vercel.app"))).toBe(
        raw,
      );

      process.env.ALLOW_INSECURE_LOCAL_COOKIES = "true";
      // Still forbidden on non-loopback domains even if flag were set
      expect(isLocalInsecureCookieAllowed("tutorgpt.vercel.app")).toBe(false);
      // Allowed exclusively for loopback HTTP hosts in local Compose/CI testing
      expect(isLocalInsecureCookieAllowed("127.0.0.1")).toBe(true);
      expect(normalizeSetCookieForProxy(raw, true)).not.toMatch(/;\s*Secure\b/i);
      expect(normalizeSetCookieForProxy(raw, true)).toContain("HttpOnly");
    } finally {
      (process.env as Record<string, string | undefined>).NODE_ENV = originalEnv;
      if (originalAllow === undefined) {
        delete process.env.ALLOW_INSECURE_LOCAL_COOKIES;
      } else {
        process.env.ALLOW_INSECURE_LOCAL_COOKIES = originalAllow;
      }
    }
  });

  it("assigns strict body caps and cold-start-safe timeouts per endpoint and method", () => {
    expect(resolveRequestBodyLimit("GET", ["documents"])).toBe(0);
    expect(resolveRequestBodyLimit("POST", ["chat"])).toBe(65_536);
    expect(resolveRequestBodyLimit("POST", ["sessions"])).toBe(4_096);
    expect(resolveRequestBodyLimit("POST", ["documents"])).toBeGreaterThan(10 * 1024 * 1024);
    expect(MAX_RESPONSE_PROXY_BYTES).toBe(4 * 1024 * 1024);

    expect(
      resolveUpstreamTimeoutMs("POST", ["documents", "11111111-1111-4111-8111-111111111111", "index"]),
    ).toBe(135_000);
    expect(resolveUpstreamTimeoutMs("POST", ["documents"])).toBe(115_000);
    expect(resolveUpstreamTimeoutMs("POST", ["chat"])).toBe(115_000);
    expect(resolveUpstreamTimeoutMs("POST", ["sessions"])).toBe(95_000);
  });

  describe("progressive demo client orchestration", () => {
    const originalFetch = globalThis.fetch;

    afterEach(() => {
      globalThis.fetch = originalFetch;
      setInMemoryCsrfToken(null);
      vi.restoreAllMocks();
    });

    it("bootstraps session CSRF before running bounded steps and retries transient 503 busy responses", async () => {
      let stepAttempt = 0;
      const seenPhases: string[] = [];
      const seenCsrfHeaders: Array<string | null> = [];

      globalThis.fetch = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as { phase?: string };
        const hdrs = new Headers(init?.headers);
        seenPhases.push(parsed.phase ?? "none");
        seenCsrfHeaders.push(hdrs.get("x-csrf-token"));

        if (parsed.phase === "bootstrap") {
          return new Response(
            JSON.stringify({
              completed: false,
              phase: "session_ready",
              ready_count: 0,
              total_count: 4,
              already_initialized: false,
              uploaded_count: 0,
              indexed_count: 0,
              documents: [],
              sample_questions: [],
              session: { session_id: "s-prog", csrf_token: "csrf-boot" },
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }

        stepAttempt += 1;
        if (stepAttempt === 1) {
          return new Response(
            JSON.stringify({ error_code: "INGESTION_BUSY", message: "Busy" }),
            { status: 503, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            completed: true,
            phase: "complete",
            ready_count: 4,
            total_count: 4,
            already_initialized: false,
            uploaded_count: 1,
            indexed_count: 1,
            documents: [],
            sample_questions: ["Q1"],
            session: { session_id: "s-prog", csrf_token: "csrf-boot" },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }) as unknown as typeof fetch;

      const observedCounts: number[] = [];
      const result = await apiClient.initDemo(
        (state) => observedCounts.push(state.ready_count ?? -1),
        { retryDelayBaseMs: 5, pollDelayMs: 5 },
      );

      expect(result.completed).toBe(true);
      expect(seenPhases).toEqual(["bootstrap", "step", "step"]);
      expect(seenCsrfHeaders).toEqual([null, "csrf-boot", "csrf-boot"]);
      expect(observedCounts).toEqual([0, 4]);
    });
  });
});
