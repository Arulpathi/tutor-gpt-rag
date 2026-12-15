import { NextRequest, NextResponse } from "next/server";
import { forwardSetCookieHeaders, getBackendBaseUrl, isAllowedApiPath, isHttpsRequest } from "@/lib/proxy";

export const dynamic = "force-dynamic";

async function proxyRequest(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const { path } = await context.params;
  if (!isAllowedApiPath(path)) {
    return NextResponse.json(
      { error_code: "NOT_FOUND", message: "Unsupported API endpoint." },
      { status: 404 },
    );
  }

  const backendBase = getBackendBaseUrl();
  const targetUrl = new URL(`/api/v1/${path.join("/")}`, backendBase);
  targetUrl.search = request.nextUrl.search;

  const headers = new Headers();
  const cookieHeader = request.headers.get("cookie");
  if (cookieHeader) headers.set("cookie", cookieHeader);

  const csrfToken = request.headers.get("x-csrf-token");
  if (csrfToken) headers.set("x-csrf-token", csrfToken);

  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);

  // Align Origin with the configured backend/frontend origin without accepting arbitrary targets
  const origin = request.headers.get("origin") ?? request.nextUrl.origin;
  if (origin) headers.set("origin", origin);
  headers.set("sec-fetch-site", "same-origin");

  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  const bodyBuffer = hasBody ? await request.arrayBuffer() : undefined;

  try {
    const upstream = await fetch(targetUrl, {
      method: request.method,
      headers,
      body: bodyBuffer,
      redirect: "manual",
      cache: "no-store",
    });

    const payload = await upstream.arrayBuffer();
    const resHeaders = new Headers();
    const upstreamContentType = upstream.headers.get("content-type");
    if (upstreamContentType) resHeaders.set("content-type", upstreamContentType);
    const requestId = upstream.headers.get("x-request-id");
    if (requestId) resHeaders.set("x-request-id", requestId);
    const retryAfter = upstream.headers.get("retry-after");
    if (retryAfter) resHeaders.set("retry-after", retryAfter);

    forwardSetCookieHeaders(upstream.headers, resHeaders, isHttpsRequest(request));

    return new NextResponse(payload, {
      status: upstream.status,
      headers: resHeaders,
    });
  } catch {
    return NextResponse.json(
      {
        error_code: "UPSTREAM_UNAVAILABLE",
        message: "Unable to reach the TutorGPT API service.",
      },
      { status: 502 },
    );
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
