import type { ConversationMessageResponse } from "@/lib/api/types";

export function conversationMarkdown(messages: ConversationMessageResponse[]): string {
  return ["# TutorGPT conversation", "Exported chat content may contain private study information. Store this file securely.", ...messages.map(m => {
    const citations = m.citations.filter(c => !c.source_deleted).map(c => "- [" + c.evidence_id + "] " + c.filename + ", page " + c.page_number);
    return "## " + (m.role === "user" ? "You" : "TutorGPT") + "\n\n" + m.content + (citations.length ? "\n\nSources:\n" + citations.join("\n") : "");
  })].join("\n\n");
}

export function downloadMarkdown(filename: string, content: string): void {
  const url = URL.createObjectURL(new Blob([content], {type: "text/markdown;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url; link.download = filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
