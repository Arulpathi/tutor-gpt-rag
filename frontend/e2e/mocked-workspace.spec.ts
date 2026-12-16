import { expect, test } from "@playwright/test";
import type { ConversationMessageResponse } from "../lib/api/types";

const SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DOC_1_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const DOC_2_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const CONV_1_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";

test.describe("Mocked UI Workflows & Responsive Accessibility", () => {
  test("covers session init, demo, upload, indexing, consent, chat, citation drawer, deletions, reset, and mobile nav", async ({
    page,
  }) => {
    let activeSession = false;
    let docDeleted = false;
    let uploadedAdded = false;
    let convCreated = false;
    let turnCount = 0;

    const baseSession = {
      session_id: SESSION_ID,
      mode: "personal",
      expires_at: "2026-12-16T10:00:00Z",
      csrf_token: "csrf-mock-token",
      document_count: 1,
      storage_used_bytes: 4096,
      max_documents: 2,
      max_storage_bytes: 4194304,
      max_upload_bytes: 2097152,
      max_pdf_pages: 20,
      max_chunks_per_doc: 40,
      ai_questions_used: 0,
      max_ai_questions: 5,
      public_demo_only: false,
      personal_workspace_enabled: true,
    };

    const doc1 = {
      id: DOC_1_ID,
      filename: "cs204_lecture_notes.pdf",
      content_type: "application/pdf",
      content_sha256: "1".repeat(64),
      file_size_bytes: 4096,
      page_count: 4,
      extracted_char_count: 2400,
      chunk_count: 3,
      indexed_chunk_count: 3,
      embedding_model: "BAAI/bge-small-en-v1.5",
      embedding_version: "aa8f8b06",
      indexed_at: "2026-12-15T07:00:00Z",
      status: "ready",
      failure_stage: null,
      error_code: null,
      error_message: null,
      created_at: "2026-12-15T07:00:00Z",
      updated_at: "2026-12-15T07:00:00Z",
    };

    const doc2 = {
      ...doc1,
      id: DOC_2_ID,
      filename: "custom_upload.pdf",
      status: "parsed",
      indexed_chunk_count: 0,
    };

    await page.route("**/api/v1/sessions/capabilities", async (route) => {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          personal_workspace_enabled: true,
          public_demo_only: false,
          demo_limits: {
            max_documents: 5,
            max_upload_bytes: 4194304,
            max_storage_bytes: 26214400,
            max_pdf_pages: 100,
            max_chunks_per_doc: 600,
            ttl_seconds: 86400,
            max_ai_questions: 20,
          },
          personal_limits: {
            max_documents: 2,
            max_upload_bytes: 2097152,
            max_storage_bytes: 4194304,
            max_pdf_pages: 20,
            max_chunks_per_doc: 40,
            ttl_seconds: 7200,
            max_ai_questions: 5,
          },
        }),
      });
    });

    await page.route("**/api/v1/sessions", async (route) => {
      activeSession = true;
      docDeleted = true;
      uploadedAdded = false;
      return route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({ ...baseSession, document_count: 0, storage_used_bytes: 0 }),
      });
    });

    await page.route("**/api/v1/sessions/current", async (route) => {
      if (route.request().method() === "DELETE") {
        activeSession = false;
        convCreated = false;
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ status: "deleted", session_id: SESSION_ID }),
        });
      }
      if (!activeSession) {
        return route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ error_code: "UNAUTHORIZED", message: "No active session." }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...baseSession,
          document_count: (docDeleted ? 0 : 1) + (uploadedAdded ? 1 : 0),
        }),
      });
    });

    await page.route("**/api/demo", async (route) => {
      activeSession = true;
      docDeleted = false;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          already_initialized: false,
          uploaded_count: 1,
          indexed_count: 1,
          documents: [doc1],
          sample_questions: ["What smoothing constant k is used in Reciprocal Rank Fusion?"],
          session: baseSession,
        }),
      });
    });

    await page.route("**/api/v1/documents", async (route) => {
      if (route.request().method() === "POST") {
        uploadedAdded = true;
        return route.fulfill({
          status: 201,
          contentType: "application/json",
          body: JSON.stringify(doc2),
        });
      }
      const items = [];
      if (!docDeleted) items.push(doc1);
      if (uploadedAdded) items.push({ ...doc2, status: "ready", indexed_chunk_count: 3 });
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items, total: items.length }),
      });
    });

    await page.route(`**/api/v1/documents/${DOC_2_ID}/index`, async (route) => {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...doc2, status: "ready", indexed_chunk_count: 3 }),
      });
    });

    await page.route(`**/api/v1/documents/${DOC_1_ID}`, async (route) => {
      if (route.request().method() === "DELETE") {
        docDeleted = true;
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ status: "deleted", document_id: DOC_1_ID }),
        });
      }
      return route.continue();
    });

    await page.route("**/api/v1/conversations", async (route) => {
      if (route.request().method() === "POST") {
        convCreated = true;
        return route.fulfill({
          status: 201,
          contentType: "application/json",
          body: JSON.stringify({
            id: CONV_1_ID,
            title: "RRF Study",
            selected_document_ids: [DOC_1_ID],
            message_count: turnCount * 2,
            created_at: "2026-12-15T07:00:00Z",
            updated_at: "2026-12-15T07:01:00Z",
          }),
        });
      }
      const items = convCreated
        ? [
            {
              id: CONV_1_ID,
              title: "What smoothing constant k is used?",
              selected_document_ids: [DOC_1_ID],
              message_count: turnCount * 2,
              created_at: "2026-12-15T07:00:00Z",
              updated_at: "2026-12-15T07:01:00Z",
            },
          ]
        : [];
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items, total: items.length, limit: 30, offset: 0 }),
      });
    });

    await page.route(`**/api/v1/conversations/${CONV_1_ID}*`, async (route) => {
      if (route.request().method() === "DELETE") {
        convCreated = false;
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ status: "deleted", conversation_id: CONV_1_ID }),
        });
      }

      const cit1 = {
        evidence_id: "E1",
        chunk_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        chunk_uid: "p4_c0",
        document_id: DOC_1_ID,
        filename: "cs204_lecture_notes.pdf",
        page_number: 4,
        chunk_index: 0,
        char_start: 0,
        char_end: 85,
        excerpt: docDeleted
          ? "[Source document deleted]"
          : "Reciprocal Rank Fusion uses smoothing constant k = 60 for robust rank aggregation.",
        source_deleted: docDeleted,
      };

      const messages: ConversationMessageResponse[] =
        turnCount === 0
          ? []
          : [
              {
                id: "m-user-1",
                conversation_id: CONV_1_ID,
                sequence_number: 1,
                role: "user",
                content: "What smoothing constant k is used in Reciprocal Rank Fusion?",
                selected_document_ids: [DOC_1_ID],
                answer_status: "user_prompt",
                citations: [],
                outbound_attempts: 0,
                created_at: "2026-12-15T07:01:00Z",
              },
              {
                id: "m-asst-1",
                conversation_id: CONV_1_ID,
                sequence_number: 2,
                role: "assistant",
                content: docDeleted
                  ? "[Response redacted because a cited source document was deleted.]"
                  : "Reciprocal Rank Fusion uses smoothing constant **k = 60** [E1].",
                selected_document_ids: [DOC_1_ID],
                answer_status: "answered",
                citations: [cit1],
                retrieval_mode: "hybrid",
                provider: "groq",
                model: "openai/gpt-oss-20b",
                outbound_attempts: 1,
                retrieval_latency_ms: 14.2,
                generation_latency_ms: 210.5,
                total_tokens: 180,
                error_code: docDeleted ? "SOURCE_DELETED_REDACTED" : null,
                created_at: "2026-12-15T07:01:01Z",
              },
            ];

      if (turnCount >= 2) {
        messages.push(
          {
            id: "m-user-2",
            conversation_id: CONV_1_ID,
            sequence_number: 3,
            role: "user",
            content: "Give retrieval fallback state",
            selected_document_ids: [],
            answer_status: "user_prompt",
            citations: [],
            outbound_attempts: 0,
            created_at: "2026-12-15T07:02:00Z",
          },
          {
            id: "m-asst-2",
            conversation_id: CONV_1_ID,
            sequence_number: 4,
            role: "assistant",
            content:
              "Answer synthesis is temporarily unavailable; displaying verified source excerpts retrieved directly from your indexed documents.",
            selected_document_ids: [],
            answer_status: "retrieval_only_fallback",
            citations: [cit1],
            retrieval_mode: "hybrid",
            provider: "groq",
            model: "openai/gpt-oss-20b",
            outbound_attempts: 2,
            retrieval_latency_ms: 11.4,
            generation_latency_ms: 500.0,
            total_tokens: null,
            error_code: "LLM_PROVIDER_UNAVAILABLE",
            created_at: "2026-12-15T07:02:01Z",
          },
        );
      }

      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          conversation: {
            id: CONV_1_ID,
            title: "What smoothing constant k is used?",
            selected_document_ids: [DOC_1_ID],
            message_count: messages.length,
            created_at: "2026-12-15T07:00:00Z",
            updated_at: "2026-12-15T07:01:00Z",
          },
          messages,
          total_messages: messages.length,
          limit: 50,
          offset: 0,
        }),
      });
    });

    await page.route("**/api/v1/chat", async (route) => {
      const payload = route.request().postDataJSON() as {
        query: string;
        external_processing_consented?: boolean;
      };
      if (!payload.external_processing_consented) {
        return route.fulfill({
          status: 422,
          contentType: "application/json",
          body: JSON.stringify({
            error_code: "EXTERNAL_PROCESSING_CONSENT_REQUIRED",
            message: "Consent required.",
          }),
        });
      }
      convCreated = true;
      turnCount += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          conversation_id: CONV_1_ID,
          user_message_id: "m-user-1",
          message_id: "m-asst-1",
          answer_status: turnCount === 1 ? "answered" : "retrieval_only_fallback",
          answer_text:
            turnCount === 1
              ? "Reciprocal Rank Fusion uses smoothing constant **k = 60** [E1]."
              : "Answer synthesis is temporarily unavailable.",
          segments: [],
          citations: [
            {
              evidence_id: "E1",
              chunk_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
              chunk_uid: "p4_c0",
              document_id: DOC_1_ID,
              filename: "cs204_lecture_notes.pdf",
              page_number: 4,
              chunk_index: 0,
              char_start: 0,
              char_end: 85,
              excerpt:
                "Reciprocal Rank Fusion uses smoothing constant k = 60 for robust rank aggregation.",
              source_deleted: false,
            },
          ],
          retrieval_mode: "hybrid",
          retrieval_latency_ms: 14.2,
          generation_latency_ms: 210.5,
          provider: "groq",
          model: "openai/gpt-oss-20b",
          outbound_attempts: 1,
          prompt_tokens: 120,
          completion_tokens: 60,
          total_tokens: 180,
          fallback_used: turnCount > 1,
          error_code: turnCount > 1 ? "LLM_PROVIDER_UNAVAILABLE" : null,
        }),
      });
    });

    // 1. Desktop 1440px viewport: Landing -> Explore Demo, then Study My Documents
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /Grounded PDF Q&A/i })).toBeVisible();
    await page.getByRole("button", { name: /Explore Demo/i }).click();
    await expect(page.getByText("cs204_lecture_notes.pdf")).toBeVisible();

    // 2. Upload second PDF via file input & verify indexing triggers
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles({
      name: "custom_upload.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from("%PDF-1.4\n%Mock test PDF\n"),
    });
    await expect(page.getByText("custom_upload.pdf")).toBeVisible();

    // 3. Select document checkbox, submit chat, explicitly accept ConsentModal
    await page.getByRole("checkbox", { name: /Include cs204_lecture_notes.pdf/i }).check();
    await page
      .getByLabel(/Ask a question about your indexed documents/i)
      .fill("What smoothing constant k is used in Reciprocal Rank Fusion?");
    await page.getByRole("button", { name: "Ask", exact: true }).click();

    await expect(
      page.getByRole("heading", { name: /External LLM Processing Disclosure/i }),
    ).toBeVisible();
    await page.getByRole("checkbox", { name: /I acknowledge that selected document excerpts/i }).check();
    await page.getByRole("button", { name: /Accept & Enable AI Chat/i }).click();

    await expect(page.getByText(/Grounded Answer/i)).toBeVisible();

    // 4. Click citation badge -> open Evidence Drawer & verify canonical excerpt
    await page.getByRole("button", { name: /\[E1\] cs204_lecture_notes.pdf/i }).click();
    await expect(page.getByRole("heading", { name: "Source Evidence" })).toBeVisible();
    await expect(page.getByText("Page 4")).toBeVisible();
    await page.getByText("Technical metadata").click();
    await expect(page.getByText("Chunk UID: p4_c0")).toBeVisible();

    // 5. Turn 2 triggers Retrieval-Only Fallback badge
    await page
      .getByLabel(/Ask a question about your indexed documents/i)
      .fill("Give retrieval fallback state");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByText("Retrieval-Only Fallback")).toBeVisible();

    // 6. Delete document -> confirms modal -> history redacted
    await page.getByRole("button", { name: "Delete cs204_lecture_notes.pdf" }).click();
    await page.getByRole("button", { name: "Delete Document" }).click();
    await expect(page.getByText("Redacted (Source Deleted)")).toBeVisible();

    // 7. Tablet (768px) & Mobile (390px) responsive check with zero horizontal overflow
    for (const width of [768, 390]) {
      await page.setViewportSize({ width, height: 844 });
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth + 1,
      );
      expect(overflow).toBe(false);
    }

    // Close evidence overlay on mobile, then open mobile sidebar drawer and reset session
    await page.getByRole("button", { name: "Close evidence drawer" }).click();
    await page.getByRole("button", { name: /Toggle documents and conversations menu/i }).click();
    await page.getByRole("button", { name: /Reset Session & Clear Data/i }).click();
    await page.getByRole("button", { name: "Reset & Clear All" }).click();
    await expect(page.getByRole("heading", { name: /Grounded PDF Q&A/i })).toBeVisible();
  });
});
