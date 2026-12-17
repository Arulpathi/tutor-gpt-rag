import { NextRequest, NextResponse } from "next/server";
import {
  BodyTooLargeError,
  buildBackendAuthHeaders,
  createUpstreamSignal,
  forwardSetCookieHeaders,
  getBackendBaseUrl,
  isAllowedApiPath,
  isLocalInsecureCookieAllowed,
  MAX_RESPONSE_PROXY_BYTES,
  readBoundedRequestBody,
  readBoundedStream,
  resolveRequestBodyLimit,
  resolveUpstreamTimeoutMs,
} from "@/lib/proxy";

export const dynamic = "force-dynamic";
// Exceeds maximum indexing upstream timeout (135s) while remaining within Vercel Hobby Fluid Compute (300s).
export const maxDuration = 180;

function jsonError(status: number, errorCode: string, message: string): NextResponse {
  return NextResponse.json(
    { error_code: errorCode, message },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

async function proxyRequest(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const { path } = await context.params;
  if (!isAllowedApiPath(path)) {
    return jsonError(404, "NOT_FOUND", "Unsupported API endpoint.");
  }

  const maxBodyBytes = resolveRequestBodyLimit(request.method, path);
  let bodyBytes: Uint8Array | undefined;
  try {
    bodyBytes = await readBoundedRequestBody(request, maxBodyBytes);
  } catch (err) {
    if (err instanceof BodyTooLargeError) {
      return jsonError(
        413,
        "PAYLOAD_TOO_LARGE",
        `Request exceeds maximum allowed size (${err.limitBytes} bytes).`,
      );
    }
    return jsonError(400, "BAD_REQUEST", "Unable to read request body.");
  }

  const backendBase = getBackendBaseUrl();
  const targetUrl = new URL(`/api/v1/${path.join("/")}`, backendBase);
  targetUrl.search = request.nextUrl.search;

  const headers = buildBackendAuthHeaders();

  const cookieHeader = request.headers.get("cookie");
  if (cookieHeader) headers.set("cookie", cookieHeader);

  const csrfToken = request.headers.get("x-csrf-token");
  if (csrfToken) headers.set("x-csrf-token", csrfToken);

  const wantsStream = request.method === "POST" && path.length === 1 && path[0] === "chat"
    && request.headers.get("accept") === "application/x-ndjson";
  if (wantsStream) headers.set("accept", "application/x-ndjson");
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);

  const origin = request.headers.get("origin") ?? request.nextUrl.origin;
  if (origin) headers.set("origin", origin);
  headers.set("sec-fetch-site", "same-origin");

  const timeoutMs = resolveUpstreamTimeoutMs(request.method, path);
  const combinedSignal = createUpstreamSignal(request.signal, timeoutMs);

  try {
    const upstream = await fetch(targetUrl, {
      method: request.method,
      headers,
      body: bodyBytes ? Buffer.from(bodyBytes) : undefined,
      redirect: "manual",
      cache: "no-store",
      signal: combinedSignal,
    });

    const declaredUpstreamBytes = Number.parseInt(
      upstream.headers.get("content-length") || "",
      10,
    );
    if (
      Number.isFinite(declaredUpstreamBytes) &&
      declaredUpstreamBytes > MAX_RESPONSE_PROXY_BYTES
    ) {
      return jsonError(502, "UPSTREAM_RESPONSE_TOO_LARGE", "Upstream response exceeded size limit.");
    }

    if (wantsStream && upstream.ok && upstream.body &&
        upstream.headers.get("content-type")?.startsWith("application/x-ndjson")) {
      let bytes = 0;
      const bounded = new TransformStream<Uint8Array, Uint8Array>({
        transform(chunk, controller) {
          bytes += chunk.byteLength;
          if (bytes > MAX_RESPONSE_PROXY_BYTES) {
            controller.error(new BodyTooLargeError(MAX_RESPONSE_PROXY_BYTES, "Stream"));
            return;
          }
          controller.enqueue(chunk);
        },
      });
      return new NextResponse(upstream.body.pipeThrough(bounded), {
        headers: {
          "Content-Type": "application/x-ndjson; charset=utf-8",
          "Cache-Control": "no-store",
          "X-Accel-Buffering": "no",
        },
      });
    }

    let payloadBytes: Uint8Array | undefined;
    try {
      payloadBytes = await readBoundedStream(
        upstream.body,
        MAX_RESPONSE_PROXY_BYTES,
        "Upstream response",
      );
    } catch (err) {
      if (err instanceof BodyTooLargeError) {
        return jsonError(
          502,
          "UPSTREAM_RESPONSE_TOO_LARGE",
          "Upstream response exceeded proxy size limit.",
        );
      }
      throw err;
    }

    const resHeaders = new Headers();
    resHeaders.set("cache-control", "no-store");
    const upstreamContentType = upstream.headers.get("content-type");
    if (upstreamContentType) resHeaders.set("content-type", upstreamContentType);
    const requestId = upstream.headers.get("x-request-id");
    if (requestId) resHeaders.set("x-request-id", requestId);
    const retryAfter = upstream.headers.get("retry-after");
    if (retryAfter) resHeaders.set("retry-after", retryAfter);

    forwardSetCookieHeaders(
      upstream.headers,
      resHeaders,
      isLocalInsecureCookieAllowed(request.nextUrl.hostname),
    );

    const responseBody = payloadBytes ? Buffer.from(payloadBytes) : null;
    return new NextResponse(responseBody, {
      status: upstream.status,
      headers: resHeaders,
    });
  } catch (err) {
    if (err instanceof Error && (err.name === "TimeoutError" || err.name === "AbortError")) {
      return jsonError(504, "UPSTREAM_TIMEOUT", "The backend service timed out before responding.");
    }
    return jsonError(502, "UPSTREAM_UNAVAILABLE", "Unable to reach the TutorGPT API service.");
  }
}

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  return proxyRequest(request, context);
}

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  return proxyRequest(request, context);
}

export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  return proxyRequest(request, context);
}
