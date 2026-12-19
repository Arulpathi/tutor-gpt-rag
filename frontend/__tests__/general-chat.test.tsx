import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ChatWorkspace } from "@/components/features/chat-workspace";
import { ConsentDialog } from "@/components/features/consent-dialog";

describe("General chat", () => {
  it("accepts questions with no PDFs and shows a separate quota", () => {
    const send = vi.fn().mockResolvedValue(undefined);
    render(<ChatWorkspace
      chatMode="general" onChangeChatMode={vi.fn()}
      messages={[]} totalMessages={0} loadingConversation={false} sending={false}
      readyDocuments={[]} selectedDocIds={[]} retrievalMode="hybrid"
      onChangeRetrievalMode={vi.fn()} externalConsentGranted={false}
      onRequestConsent={vi.fn()} sampleQuestions={[]} chatError={null}
      lastFailedQuery={null} onSendQuery={send} onSearchRetrievalOnly={vi.fn()}
      onLoadMoreMessages={vi.fn()} onInspectCitation={vi.fn()} onRecreateSession={vi.fn()}
      retrievalOnlyResults={[]} aiQuestionsUsed={2} maxAiQuestions={30}
    />);
    expect(screen.getByText("General AI: 2/30")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Excerpts Only" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a general question" }), { target: { value: "Explain Python" } });
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(send).toHaveBeenCalledWith("Explain Python");
  });

  it("discloses both providers separately from document consent", () => {
    const toggle = vi.fn();
    render(<ConsentDialog open generalMode allowFallback onChangeFallback={toggle}
      onAccept={vi.fn()} onClose={vi.fn()} onUseRetrievalOnly={vi.fn()} />);
    expect(screen.getByText(/Your general questions and recent general-chat history/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Accept & Enable AI Chat/i })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /Allow a limited Groq fallback/ }));
    expect(toggle).toHaveBeenCalledWith(false);
  });
});
