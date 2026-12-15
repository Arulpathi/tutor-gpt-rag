import { describe, expect, it } from "vitest";
import { ApiClientError, getInMemoryCsrfToken, mapFriendlyErrorMessage, setInMemoryCsrfToken } from "@/lib/api/client";
import { isAllowedApiPath } from "@/lib/proxy";
import { sanitizeMarkdownUrl } from "@/components/features/safe-markdown";

describe("Proxy allowlist and API error mapping", () => {
  it("allows only documented FastAPI route patterns and rejects traversal", () => {
    expect(isAllowedApiPath(["sessions"])).toBe(true);
    expect(isAllowedApiPath(["sessions", "current"])).toBe(true);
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
});
