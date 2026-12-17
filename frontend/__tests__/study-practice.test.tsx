import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { parseStudyCards, StudyPractice } from "@/components/features/study-practice";
import { conversationMarkdown } from "@/lib/chat-export";
import type { ConversationMessageResponse } from "@/lib/api/types";

describe("study practice", () => {
  it("converts labelled answers into interactive cards and self-assessed quiz", () => {
    const cards = parseStudyCards("Q: What is RRF? | A: Rank fusion. [E1]\n\nQ: What is k? | A: 60. [E2]");
    expect(cards).toHaveLength(2);
    render(<StudyPractice cards={cards}/>);
    expect(screen.queryByText("Rank fusion. [E1]")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", {name:"Reveal answer"}));
    expect(screen.getByText("Rank fusion. [E1]")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", {name:"Quiz"}));
    fireEvent.change(screen.getByRole("textbox", {name:"Your answer"}), {target:{value:"rank fusion"}});
    fireEvent.click(screen.getByRole("button", {name:"Check answer"}));
    fireEvent.click(screen.getByRole("button", {name:"Got it"}));
    fireEvent.click(screen.getByRole("button", {name:"Check answer"}));
    fireEvent.click(screen.getByRole("button", {name:"Need practice"}));
    expect(screen.getByText("1 / 2 recalled")).toBeInTheDocument();
  });
  it("does not invent cards from ordinary text and exports only non-deleted sources", () => {
    expect(parseStudyCards("This is a normal answer.")).toEqual([]);
    const data = [{role:"assistant",content:"Example",citations:[
      {evidence_id:"E1",filename:"source.pdf",page_number:2,source_deleted:false},
      {evidence_id:"E2",filename:"deleted.pdf",page_number:3,source_deleted:true}
    ]}] as unknown as ConversationMessageResponse[];
    const result = conversationMarkdown(data);
    expect(result).toContain("source.pdf, page 2");
    expect(result).not.toContain("deleted.pdf");
  });
});
