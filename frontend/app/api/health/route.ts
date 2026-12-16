import { NextResponse } from "next/server";
import { buildBackendAuthHeaders, getBackendBaseUrl } from "@/lib/proxy";

export const dynamic = "force-dynamic";
export const maxDuration = 150;

export async function GET() {
  const baseUrl = getBackendBaseUrl();
  try {
    const upstream = await fetch(`${baseUrl}/ready`, {
      method: "GET",
      headers: buildBackendAuthHeaders(),
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout(130_000),
    });
    const text = await upstream.text();
    return new NextResponse(text, {
      status: upstream.status,
      headers: {
        "Content-Type": upstream.headers.get("content-type") ?? "application/json",
        "Cache-Control": "no-store",
      },
    });
  } catch {
    return NextResponse.json(
      {
        status: "not_ready",
        error_code: "BACKEND_UNREACHABLE",
        message: "FastAPI backend is unreachable from the frontend proxy.",
      },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
}
