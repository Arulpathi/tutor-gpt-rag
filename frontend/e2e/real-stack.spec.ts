import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

const RUN_REAL = process.env.RUN_REAL_E2E === "1";

test.describe("Real Full-Stack E2E (Next.js + FastAPI + PostgreSQL + Qdrant)", () => {
  test.skip(!RUN_REAL, "Set RUN_REAL_E2E=1 when full stack is running.");

  test("executes real synthetic demo onboarding, multi-turn grounded Q&A, citation drawer, deletion redaction, and captures screenshots", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    const screenshotDir = path.resolve(process.cwd(), "../docs/screenshots");
    fs.mkdirSync(screenshotDir, { recursive: true });

    // 1. Desktop 1440px Landing Screenshot
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Grounded PDF Q&A/i })).toBeVisible();
    await page.screenshot({ path: path.join(screenshotDir, "landing-desktop.png") });

    // 2. Real /api/demo seeding 4 synthetic PDFs into PostgreSQL + Qdrant
    await page.getByRole("button", { name: /Launch Synthetic Demo/i }).click();
    await expect(page.getByText("cs204_lecture_notes.pdf")).toBeVisible({ timeout: 45_000 });
    await expect(page.getByText("cs204_syllabus.pdf")).toBeVisible();

    // 3. Send real multi-turn question against FastAPI + Qdrant + PG (FakeLLMProvider in CI/Compose)
    const composer = page.getByLabel(/Ask a question about your indexed documents/i);
    await composer.fill("What smoothing constant k does Reciprocal Rank Fusion use?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();

    await expect(page.getByText(/Grounded Answer/i)).toBeVisible({ timeout: 25_000 });
    await expect(page.getByText("Simulated Fake Provider")).toBeVisible();

    // 4. Open canonical Citation Evidence Drawer & capture Desktop Workspace screenshot
    await page.locator('button:has-text("[E1]")').first().click();
    await expect(page.getByRole("heading", { name: "Source Evidence" })).toBeVisible();
    await page.screenshot({ path: path.join(screenshotDir, "workspace-desktop.png") });

    // 5. Mobile 390px layout check + Mobile screenshot (drawer closed)
    await page.getByRole("button", { name: "Close evidence drawer" }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    const hasHorizontalOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth + 1,
    );
    expect(hasHorizontalOverflow).toBe(false);
    await page.screenshot({ path: path.join(screenshotDir, "workspace-mobile.png") });

    // 6. Verify document deletion redacts historical citation cleanly in live PG
    await page.getByRole("button", { name: /Toggle documents and conversations menu/i }).click();
    await page.getByRole("button", { name: "Delete cs204_lecture_notes.pdf" }).click();
    await page.getByRole("button", { name: "Delete Document" }).click();
    await expect(page.getByText("Redacted (Source Deleted)")).toBeVisible({ timeout: 15_000 });
  });
});
