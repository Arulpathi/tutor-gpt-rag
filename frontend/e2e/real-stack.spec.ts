import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

const RUN_REAL = process.env.RUN_REAL_E2E === "1";

function buildMinimalSelectablePdf(text: string): Buffer {
  const safeText = text.replace(/[()\\]/g, "");
  const streamContent = `BT\n/F1 12 Tf\n72 720 Td\n(${safeText}) Tj\nET\n`;
  const obj1 = "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n";
  const obj2 = "2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n";
  const obj3 =
    "3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 612 792] /Contents 5 0 R >>\nendobj\n";
  const obj4 = "4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n";
  const obj5 = `5 0 obj\n<< /Length ${Buffer.byteLength(streamContent, "utf8")} >>\nstream\n${streamContent}endstream\nendobj\n`;

  const header = "%PDF-1.4\n";
  const objects = [obj1, obj2, obj3, obj4, obj5];
  const offsets: number[] = [];
  let body = header;
  for (const obj of objects) {
    offsets.push(Buffer.byteLength(body, "utf8"));
    body += obj;
  }
  const xrefPos = Buffer.byteLength(body, "utf8");
  let xref = `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const offset of offsets) {
    xref += `${String(offset).padStart(10, "0")} 00000 n \n`;
  }
  const trailer = `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefPos}\n%%EOF\n`;
  return Buffer.from(body + xref + trailer, "utf8");
}

test.describe("Real Full-Stack E2E (Next.js + FastAPI + PostgreSQL + Qdrant)", () => {
  test.skip(!RUN_REAL, "Set RUN_REAL_E2E=1 when full stack is running.");

  test("executes real synthetic demo, idempotent re-init, upload/indexing, consent, multi-turn Q&A, citation invalidation, proxy bounds, responsive viewports, and session deletion recovery", async ({
    page,
  }) => {
    test.setTimeout(180_000);
    const screenshotDir = path.resolve(process.cwd(), "../docs/screenshots");
    fs.mkdirSync(screenshotDir, { recursive: true });

    // 1. Desktop 1440px Landing Screenshot
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Grounded PDF Q&A/i })).toBeVisible();
    await page.screenshot({ path: path.join(screenshotDir, "landing-desktop.png") });

    // 2. Real /api/demo seeding 4 synthetic PDFs into PostgreSQL + Qdrant
    await page.getByRole("button", { name: /Explore Demo/i }).click();
    await expect(
      page.getByLabel(/Ask a question about your indexed documents/i),
    ).toBeVisible({ timeout: 90_000 });
    await expect(page.getByText("cs204_lecture_notes.pdf")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("cs204_syllabus.pdf")).toBeVisible({ timeout: 30_000 });

    // Demo session must block arbitrary PDF uploads on the backend if forced directly
    const demoUploadBlock = await page.evaluate(async () => {
      const sessRes = await fetch("/api/v1/sessions/current");
      const sess = (await sessRes.json()) as { csrf_token: string };
      const form = new FormData();
      form.append("file", new Blob(["%PDF-1.4\nCustom"], { type: "application/pdf" }), "hack.pdf");
      const res = await fetch("/api/v1/documents", {
        method: "POST",
        headers: { "x-csrf-token": sess.csrf_token },
        body: form,
      });
      return { status: res.status, body: await res.json() };
    });
    expect(demoUploadBlock.status).toBe(403);
    expect(demoUploadBlock.body.error_code).toBe("PUBLIC_SYNTHETIC_DEMO_ONLY");

    // 3. Repeated /api/demo invocation on existing session must remain idempotent (0 uploads)
    const secondDemoResult = await page.evaluate(async () => {
      const sessRes = await fetch("/api/v1/sessions/current");
      const sess = (await sessRes.json()) as { csrf_token: string };
      const res = await fetch("/api/demo", {
        method: "POST",
        headers: { "x-csrf-token": sess.csrf_token },
      });
      return { status: res.status, data: await res.json() };
    });
    expect(secondDemoResult.status).toBe(200);
    expect(secondDemoResult.data.already_initialized).toBe(true);
    expect(secondDemoResult.data.uploaded_count).toBe(0);

    // 4. Verify oversized proxy request (>64 KB JSON) is rejected cleanly with 413 + no-store
    const oversizedProxyRes = await page.evaluate(async () => {
      const sessRes = await fetch("/api/v1/sessions/current");
      const sess = (await sessRes.json()) as { csrf_token: string };
      const bigBody = JSON.stringify({ query: "x".repeat(75_000) });
      const res = await fetch("/api/v1/chat", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-csrf-token": sess.csrf_token,
        },
        body: bigBody,
      });
      return {
        status: res.status,
        cacheControl: res.headers.get("cache-control"),
        body: await res.json(),
      };
    });
    expect(oversizedProxyRes.status).toBe(413);
    expect(oversizedProxyRes.body.error_code).toBe("PAYLOAD_TOO_LARGE");
    expect(oversizedProxyRes.cacheControl).toContain("no-store");

    // 5. Verify explicit consent dialog starts unchecked, declining preserves opt-out, and Retrieval-Only Excerpts work
    const composer = page.getByLabel(/Ask a question about your indexed documents/i);
    await composer.fill("What smoothing constant k does Reciprocal Rank Fusion use?");
    await page.getByRole("button", { name: /Consent Required for External LLM/i }).click();
    await expect(
      page.getByRole("heading", { name: /External LLM Processing Disclosure/i }),
    ).toBeVisible();
    const consentCheckbox = page.getByRole("checkbox", {
      name: /I acknowledge that selected document excerpts/i,
    });
    expect(await consentCheckbox.isChecked()).toBe(false);
    await page.getByRole("button", { name: /Decline — Use Retrieval-Only Search/i }).click();
    await expect(
      page.getByRole("button", { name: /Consent Required for External LLM/i }),
    ).toBeVisible();

    await page.getByRole("button", { name: /Excerpts Only/i }).click();
    await expect(page.getByText(/Retrieval-Only Excerpts/i)).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: "Close evidence drawer" }).click();

    // 6. Now explicitly accept consent and execute Multi-Turn Q&A (Turn 1 + Turn 2 follow-up)
    await page.getByRole("button", { name: /Consent Required for External LLM/i }).click();
    await page.getByRole("checkbox", { name: /I acknowledge that selected document excerpts/i }).check();
    await page.getByRole("button", { name: /Accept & Enable AI Chat/i }).click();
    await expect(page.getByRole("button", { name: /AI Synthesis Consented/i })).toBeVisible();

    await composer.fill("What smoothing constant k does Reciprocal Rank Fusion use?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByText(/Grounded Answer/i)).toBeVisible({ timeout: 25_000 });
    await expect(page.getByText("Simulated Fake Provider")).toBeVisible();

    // Actual follow-up Turn 2 in the same conversation
    await composer.fill("How does BM25 handle exact course identifiers in CS204-FICT?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByText("How does BM25 handle exact course identifiers")).toBeVisible({
      timeout: 25_000,
    });

    // 7. Open canonical Citation Evidence Drawer & verify external images are never emitted + capture Desktop screenshot
    await page.locator('button:has-text("[E1]")').first().click();
    await expect(page.getByRole("heading", { name: "Source Evidence" })).toBeVisible();
    const domImgs = await page.locator("article img").count();
    expect(domImgs).toBe(0);
    await page.screenshot({ path: path.join(screenshotDir, "workspace-desktop.png") });

    // 8. On Desktop with EvidenceDrawer still open, delete cited document -> open drawer + history immediately reflect deleted source
    await page.getByRole("button", { name: "Delete cs204_lecture_notes.pdf", exact: true }).click();
    await page.getByRole("button", { name: "Delete Document", exact: true }).click();
    await expect(page.getByText("Redacted (Source Deleted)").first()).toBeVisible({ timeout: 15_000 });
    await expect(
      page.getByText(/This source document was deleted from the session/i),
    ).toBeVisible();

    // 9. Create & delete a conversation via sidebar dialog (deleting active conversation closes its evidence drawer)
    await page.getByRole("button", { name: "New Chat", exact: true }).click();
    await page.getByRole("button", { name: /Delete conversation New Conversation/i }).first().click();
    await page.getByRole("button", { name: "Delete Conversation", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Source Evidence" })).toBeHidden({ timeout: 10_000 });

    // 10. Verify tablet (768px) & mobile (390px) viewports have zero horizontal overflow + Escape drawer close
    for (const vp of [
      { width: 768, height: 1024 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(vp);
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth + 1,
      );
      expect(overflow).toBe(false);
    }
    await page.screenshot({ path: path.join(screenshotDir, "workspace-mobile.png") });

    // Keyboard Escape closes mobile drawer
    await page.getByRole("button", { name: /Toggle evidence drawer/i }).click();
    await expect(page.getByRole("heading", { name: "Source Evidence" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("heading", { name: "Source Evidence" })).toBeHidden();

    // 11. Failed session reset stays in workspace with alert, then confirmed reset clears cleanly
    await page.getByRole("button", { name: /Toggle documents and conversations menu/i }).click();
    await page.route("**/api/v1/sessions/current", async (route) => {
      if (route.request().method() === "DELETE") {
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ error_code: "INTERNAL_ERROR", message: "Simulated server failure" }),
        });
        return;
      }
      await route.continue();
    });

    await page.getByRole("button", { name: /Reset Session & Clear Data/i }).click();
    await page.getByRole("button", { name: "Reset & Clear All", exact: true }).click();
    await expect(page.getByText(/Failed to delete server session data/i)).toBeVisible({ timeout: 10_000 });

    // Remove simulated 500 intercept and retry real DELETE -> returns to landing with confirmation notice
    await page.unroute("**/api/v1/sessions/current");
    await page.getByRole("button", { name: "Reset & Clear All", exact: true }).click();
    await expect(page.getByRole("heading", { name: /Grounded PDF Q&A/i })).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByText(/permanently deleted/i)).toBeVisible();

    // 12. Start Study My Documents (Personal PDFs mode): empty state -> upload PDF -> index -> grounded Q&A -> reset
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole("button", { name: /Study My Documents/i }).click();
    await expect(page.getByText(/Upload and index a PDF to start studying/i)).toBeVisible({
      timeout: 15_000,
    });
    await expect(page.getByText("AI Questions: 0/5")).toBeVisible();

    const personalPdf = buildMinimalSelectablePdf(
      "Quantum Fourier Transform uses Hadamard and controlled phase gates for period finding.",
    );
    await page.locator('input[type="file"]').setInputFiles({
      name: "personal_study_notes.pdf",
      mimeType: "application/pdf",
      buffer: personalPdf,
    });
    await expect(page.getByText("personal_study_notes.pdf")).toBeVisible({ timeout: 25_000 });
    await expect(page.getByText("ready").first()).toBeVisible({ timeout: 25_000 });

    await page.getByRole("button", { name: /Consent Required for External LLM/i }).click();
    await expect(page.getByRole("heading", { name: /External LLM Processing Disclosure/i })).toBeVisible();
    await page.getByRole("checkbox", { name: /I acknowledge that selected document excerpts/i }).check();
    await page.getByRole("button", { name: /Accept & Enable AI Chat/i }).click();
    await expect(page.getByRole("button", { name: /AI Synthesis Consented/i })).toBeVisible();

    const personalComposer = page.getByLabel(/Ask a question about your indexed documents/i);
    await personalComposer.fill("Which gates does Quantum Fourier Transform use?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByText(/Grounded Answer/i)).toBeVisible({ timeout: 25_000 });
    await expect(page.getByText("AI Questions: 1/5")).toBeVisible({ timeout: 15_000 });
    await page.screenshot({ path: path.join(screenshotDir, "personal-workspace-desktop.png") });
  });
});
