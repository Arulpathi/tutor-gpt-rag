export interface DemoInitOutcome {
  status: number;
  body: Record<string, unknown>;
}

export const MAX_INFLIGHT_DEMO_SESSIONS = 500;
const NEW_DEMO_SESSION_WINDOW_MS = 60_000;
const MAX_NEW_DEMO_SESSIONS_PER_WINDOW = Number.parseInt(
  process.env.DEMO_NEW_SESSIONS_PER_MINUTE || "30",
  10,
);

// Process-local concurrency coalescing per session ID and bounded rate tracking for new demo sessions.
// Multi-instance deployments rely on backend per-session and global quotas.
export const inFlightDemoBySession = new Map<string, Promise<DemoInitOutcome>>();
const newDemoSessionTimestamps: number[] = [];

export function resetDemoStateForTests(): void {
  inFlightDemoBySession.clear();
  newDemoSessionTimestamps.length = 0;
}

export function isNewDemoSessionRateLimited(nowMs: number = Date.now()): boolean {
  while (
    newDemoSessionTimestamps.length > 0 &&
    nowMs - newDemoSessionTimestamps[0] >= NEW_DEMO_SESSION_WINDOW_MS
  ) {
    newDemoSessionTimestamps.shift();
  }
  if (newDemoSessionTimestamps.length >= MAX_NEW_DEMO_SESSIONS_PER_WINDOW) {
    return true;
  }
  newDemoSessionTimestamps.push(nowMs);
  return false;
}
