"use client";

import React, { useState } from "react";
import { BookOpenCheck, Check, ChevronLeft, ChevronRight, RotateCcw, X } from "lucide-react";
import { Button } from "@/components/ui/primitives";
import { SafeMarkdown } from "./safe-markdown";

export interface StudyCard { question: string; answer: string }

/** Only explicitly labelled, bounded Q/A pairs are interactive; no fabricated distractors. */
export function parseStudyCards(content: string): StudyCard[] {
  const plain = content.replace(/\*\*/g, "");
  const pattern = /(?:^|\n)\s*(?:[-*]|\d+[.)])?\s*Q:\s*([^\n|]+?)\s*(?:\|\s*|\n\s*)A:\s*([\s\S]*?)(?=\n\s*(?:[-*]|\d+[.)])?\s*Q:|$)/gi;
  return Array.from(plain.matchAll(pattern)).slice(0, 8).flatMap((match) => {
    const question = match[1].trim();
    const answer = match[2].trim();
    return question && answer && question.length <= 600 && answer.length <= 2500 ? [{question, answer}] : [];
  });
}

export function StudyPractice({cards}: {cards: StudyCard[]}) {
  const [mode, setMode] = useState<"cards"|"quiz">("cards");
  const [index, setIndex] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [response, setResponse] = useState("");
  const [scores, setScores] = useState<Record<number, boolean>>({});
  const [finished, setFinished] = useState(false);
  const card = cards[index];
  if (!card) return null;
  const changeCard = (step: number) => {
    setIndex(i => Math.min(cards.length - 1, Math.max(0, i + step)));
    setRevealed(false);
    setResponse("");
  };
  const restart = (nextMode: "cards"|"quiz" = mode) => {
    setMode(nextMode); setIndex(0); setScores({}); setFinished(false);
    setRevealed(false); setResponse("");
  };
  const grade = (correct: boolean) => {
    setScores(prev => ({...prev, [index]: correct}));
    if (index === cards.length - 1) setFinished(true);
    else changeCard(1);
  };
  return <section aria-label="Interactive study practice" className="study-practice rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4 space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><BookOpenCheck className="h-4 w-4 text-[var(--accent-primary)]"/> Practice</h3>
      <div className="flex gap-1"><Button size="sm" variant={mode === "cards" ? "primary" : "ghost"} onClick={() => restart("cards")}>Flashcards</Button><Button size="sm" variant={mode === "quiz" ? "primary" : "ghost"} onClick={() => restart("quiz")}>Quiz</Button></div>
    </div>
    {finished ? <div className="text-center space-y-3 py-5">
      <p className="font-semibold text-xl">{Object.values(scores).filter(Boolean).length} / {cards.length} recalled</p>
      <p className="text-sm text-[var(--text-secondary)]">Self-assessed result. Practice again to reinforce your recall.</p>
      <Button onClick={() => restart()}><RotateCcw className="h-4 w-4"/> Practice again</Button>
    </div> : <>
      <div className="flex justify-between text-xs text-[var(--text-secondary)]"><span>Question {index+1} of {cards.length}</span><span>{mode === "quiz" ? "Self-assessed quiz" : "Active recall"}</span></div>
      <progress className="w-full h-1.5 accent-[var(--accent-primary)]" value={index+1} max={cards.length}/>
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 min-h-24">
        <p className="font-medium text-sm leading-relaxed">{card.question}</p>
        {mode === "quiz" && !revealed && <textarea aria-label="Your answer" value={response} onChange={e=>setResponse(e.target.value)} maxLength={1500} placeholder="Recall the answer in your own words..." className="w-full mt-3 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-sm" rows={3}/>}
        {revealed && <div className="border-t border-[var(--border-subtle)] mt-4 pt-3 space-y-2">
          {mode === "quiz" && response && <p className="text-xs text-[var(--text-secondary)]">Your answer: {response}</p>}
          <SafeMarkdown content={card.answer}/>
        </div>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        {mode === "cards" && <Button variant="ghost" disabled={index===0} onClick={()=>changeCard(-1)} aria-label="Previous card"><ChevronLeft className="h-4 w-4"/></Button>}
        {!revealed ? <Button variant="primary" onClick={()=>setRevealed(true)}>{mode==="quiz" ? "Check answer" : "Reveal answer"}</Button>
          : mode === "quiz" ? <div className="flex flex-wrap gap-2"><Button variant="outline" onClick={()=>grade(false)}><X className="h-4 w-4"/> Need practice</Button><Button variant="primary" onClick={()=>grade(true)}><Check className="h-4 w-4"/> Got it</Button></div>
          : <Button variant="outline" onClick={()=>setRevealed(false)}>Hide answer</Button>}
        {mode === "cards" && <Button variant="ghost" disabled={index===cards.length-1} onClick={()=>changeCard(1)} aria-label="Next card"><ChevronRight className="h-4 w-4"/></Button>}
      </div>
    </>}
  </section>;
}
