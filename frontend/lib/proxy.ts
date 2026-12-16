import { timingSafeEqual } from "node:crypto";
import type { NextRequest } from "next/server";

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const MAX_UPLOAD_PROXY_BYTES =
  Number.parseInt(process.env.PROXY_MAX_UPLOAD_BYTES || "", 10) ||
  10 * 1024 * 1024 + 262_144; // 10 MB PDF + 256 KB multipart overhead
export const MAX_JSON_PROXY_BYTES = 64 * 1024; // 64 KB JSON body ceiling
export const MAX_SESSION_PROXY_BYTES = 4 * 1024;
// Vercel Hobby enforces a strict 4.5 MB request/response payload cap -> default 4 MB
export const MAX_RESPONSE_PROXY_BYTES =
  Number.parseInt(process.env.PROXY_MAX_RESPONSE_BYTES || "", 10) || 4 * 1024 * 1024;

export function buildBackendAuthHeaders(extra?: Record<string, string>): Headers {
  const headers = new Headers(extra);
  const proxySecret = process.env.BACKEND_PROXY_SECRET?.trim();
  if (proxySecret) {
    headers.set("x-tutorgpt-proxy-secret", proxySecret);
  }
  const hfSpaceToken = process.env.HF_SPACE_TOKEN?.trim();
  if (hfSpaceToken) {
    headers.set("authorization", `Bearer ${hfSpaceToken}`);
  }
  return headers;
}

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
    if (first === "sessions" && (second === "current" || second === "capabilities")) return true;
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

export function resolveRequestBodyLimit(method: string, segments: string[]): number {
  const upper = method.toUpperCase();
  if (upper === "GET" || upper === "HEAD" || upper === "DELETE") {
    return 0;
  }
  if (segments.length === 1 && segments[0] === "documents" && upper === "POST") {
    return MAX_UPLOAD_PROXY_BYTES;
  }
  if (segments.length === 1 && segments[0] === "sessions" && upper === "POST") {
    return MAX_SESSION_PROXY_BYTES;
  }
  return MAX_JSON_PROXY_BYTES;
}

export function resolveUpstreamTimeoutMs(method: string, segments: string[]): number {
  const upper = method.toUpperCase();
  if (upper === "POST" && segments[0] === "documents" && segments[2] === "index") {
    return 135_000; // Accommodates Render Free wake + INDEXING_TIMEOUT_SECONDS=60 + ONNX load
  }
  if (
    upper === "POST" &&
    ((segments[0] === "documents" && segments.length === 1) || segments[0] === "chat")
  ) {
    return 115_000; // Accommodates Render Free wake + PARSER_TIMEOUT_SECONDS=30 / Groq retry chain
  }
  return 95_000; // Accommodates Render Free cold start (~50-90s) / Neon wake-up latency
}

export function createUpstreamSignal(
  requestSignal: AbortSignal | undefined,
  timeoutMs: number,
): AbortSignal {
  const timeoutSignal = AbortSignal.timeout(timeoutMs);
  if (!requestSignal) {
    return timeoutSignal;
  }
  try {
    return AbortSignal.any([requestSignal, timeoutSignal]);
  } catch {
    return timeoutSignal;
  }
}

/**
 * Determine whether insecure HTTP cookies may be stripped for explicit local development only.
 * Never trusts client-supplied X-Forwarded-Proto headers, and never strips Secure in production
 * unless ALLOW_INSECURE_LOCAL_COOKIES="true" is explicitly set for local Docker HTTP testing.
 */
export function isLocalInsecureCookieAllowed(requestHostname?: string): boolean {
  if (process.env.NODE_ENV !== "production") {
    return true;
  }
  if (process.env.ALLOW_INSECURE_LOCAL_COOKIES === "true") {
    const host = (requestHostname || "").toLowerCase();
    return host === "127.0.0.1" || host === "localhost" || host === "::1";
  }
  return false;
}

export function normalizeSetCookieForProxy(
  rawCookie: string,
  allowInsecureLocal: boolean,
): string {
  if (!allowInsecureLocal) {
    return rawCookie;
  }
  return rawCookie.replace(/;\s*Secure\b/gi, "");
}

export function forwardSetCookieHeaders(
  upstreamHeaders: Headers,
  downstreamHeaders: Headers,
  allowInsecureLocal: boolean,
): void {
  const rawList =
    typeof upstreamHeaders.getSetCookie === "function"
      ? upstreamHeaders.getSetCookie()
      : [];

  const fallbackSingle = upstreamHeaders.get("set-cookie");
  const cookies = rawList.length > 0 ? rawList : fallbackSingle ? [fallbackSingle] : [];

  for (const rawCookie of cookies) {
    downstreamHeaders.append(
      "set-cookie",
      normalizeSetCookieForProxy(rawCookie, allowInsecureLocal),
    );
  }
}

export function extractCookieHeaderValue(setCookieLine: string): string | null {
  const firstSegment = setCookieLine.split(";")[0]?.trim();
  if (!firstSegment || !firstSegment.includes("=")) return null;
  return firstSegment;
}

export function constantTimeEquals(a: string, b: string): boolean {
  const bufA = Buffer.from(a, "utf8");
  const bufB = Buffer.from(b, "utf8");
  if (bufA.length !== bufB.length) {
    return false;
  }
  return timingSafeEqual(bufA, bufB);
}

export async function readBoundedStream(
  stream: ReadableStream<Uint8Array> | null,
  maxBytes: number,
  label = "Payload",
): Promise<Uint8Array | undefined> {
  if (!stream) {
    return undefined;
  }
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value) {
        total += value.byteLength;
        if (total > maxBytes) {
          await reader.cancel().catch(() => undefined);
          throw new BodyTooLargeError(maxBytes, label);
        }
        chunks.push(value);
      }
    }
  } finally {
    reader.releaseLock();
  }

  if (total === 0) {
    return undefined;
  }
  const combined = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return combined;
}

export class BodyTooLargeError extends Error {
  readonly limitBytes: number;
  constructor(limitBytes: number, label = "Request body") {
    super(`${label} exceeds ${limitBytes} bytes.`);
    this.name = "BodyTooLargeError";
    this.limitBytes = limitBytes;
  }
}

export async function readBoundedRequestBody(
  request: NextRequest,
  maxBytes: number,
): Promise<Uint8Array | undefined> {
  if (maxBytes <= 0) {
    const contentLengthHeader = request.headers.get("content-length");
    if (contentLengthHeader) {
      const declared = Number.parseInt(contentLengthHeader, 10);
      if (Number.isFinite(declared) && declared > 0) {
        throw new BodyTooLargeError(0);
      }
    }
    return undefined;
  }

  const contentLengthHeader = request.headers.get("content-length");
  if (contentLengthHeader) {
    const declared = Number.parseInt(contentLengthHeader, 10);
    if (Number.isFinite(declared) && declared > maxBytes) {
      throw new BodyTooLargeError(maxBytes);
    }
  }

  return readBoundedStream(request.body, maxBytes, "Request body");
}
