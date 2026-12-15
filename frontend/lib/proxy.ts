import type { NextRequest } from "next/server";

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function getBackendBaseUrl(): string {
  const configured = process.env.BACKEND_INTERNAL_URL?.trim() || "http://127.0.0.1:8000";
  const parsed = new URL(configured);
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("BACKEND_INTERNAL_URL must use http or https.");
  }
  return parsed.origin;
}

export function isAllowedApiPath(segments: string[]): boolean {
  if (!Array.isArray(segments) || segments.length === 0 || segments.length > 3) {
    return false;
  }
  for (const seg of segments) {
    if (!seg || seg === "." || seg === ".." || seg.includes("/") || seg.includes("\\")) {
      return false;
    }
  }

  const [first, second, third] = segments;
  if (segments.length === 1) {
    return first === "sessions" || first === "documents" || first === "conversations" || first === "chat";
  }
  if (segments.length === 2) {
    if (first === "sessions" && second === "current") return true;
    if (first === "retrieval" && second === "search") return true;
    if ((first === "documents" || first === "conversations") && UUID_REGEX.test(second)) {
      return true;
    }
    return false;
  }
  if (segments.length === 3) {
    return (
      first === "documents" &&
      UUID_REGEX.test(second) &&
      (third === "index" || third === "chunks")
    );
  }
  return false;
}

export function isHttpsRequest(request: NextRequest): boolean {
  const forwardedProto = request.headers.get("x-forwarded-proto");
  if (forwardedProto) {
    return forwardedProto.split(",")[0].trim().toLowerCase() === "https";
  }
  return request.nextUrl.protocol === "https:";
}

export function forwardSetCookieHeaders(
  upstreamHeaders: Headers,
  downstreamHeaders: Headers,
  isHttps: boolean,
): void {
  const rawList =
    typeof upstreamHeaders.getSetCookie === "function"
      ? upstreamHeaders.getSetCookie()
      : [];

  const fallbackSingle = upstreamHeaders.get("set-cookie");
  const cookies = rawList.length > 0 ? rawList : fallbackSingle ? [fallbackSingle] : [];

  for (const rawCookie of cookies) {
    // Preserve HttpOnly & SameSite=Lax; drop Secure only when served over plain HTTP locally
    const normalized = isHttps
      ? rawCookie
      : rawCookie.replace(/;\s*Secure\b/gi, "");
    downstreamHeaders.append("set-cookie", normalized);
  }
}

export function extractCookieHeaderValue(setCookieLine: string): string | null {
  const firstSegment = setCookieLine.split(";")[0]?.trim();
  if (!firstSegment || !firstSegment.includes("=")) return null;
  return firstSegment;
}
