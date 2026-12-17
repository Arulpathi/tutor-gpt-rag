"use client";

import React from "react";
import { BookOpen, FileUp, MessageCircle, Sparkles, ShieldCheck, ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/primitives";
import { LocalLibrary } from "./local-library";
import { ThemeToggle } from "@/components/theme-toggle";

export interface LandingOnboardingProps {
  onStartDemo: () => void;
  onStartPersonal: () => void;
  onStartGeneral?: () => void;
  demoLoading: boolean;
  demoProgressMessage?: string | null;
  canResumeDemo?: boolean;
  personalLoading: boolean;
  personalWorkspaceEnabled: boolean;
  personalSummaryText?: string | null;
  errorMessage: string | null;
  noticeMessage?: string | null;
}

export function LandingOnboarding({
  onStartDemo,
  onStartPersonal,
  onStartGeneral,
  demoLoading,
  demoProgressMessage = null,
  canResumeDemo = false,
  personalLoading,
  personalWorkspaceEnabled,
  personalSummaryText = null,
  errorMessage,
  noticeMessage,
}: LandingOnboardingProps) {
  const unavailable = demoLoading || personalLoading;
  return (
    <div className="min-h-dvh flex flex-col bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <header className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-5 sm:px-10 py-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 rounded-xl bg-[var(--accent-primary)] text-white grid place-items-center"><BookOpen className="h-5 w-5"/></div>
          <span className="font-semibold text-lg tracking-tight">TutorGPT</span>
        </div>
        <div className="flex gap-2"><LocalLibrary/><ThemeToggle/></div>
      </header>
      <main id="main-workspace" tabIndex={-1} className="flex-1 mx-auto w-full max-w-5xl px-5 sm:px-8 py-12 sm:py-20">
        <section className="max-w-3xl mx-auto text-center">
          <div className="mx-auto mb-5 h-14 w-14 rounded-2xl grid place-items-center bg-[var(--accent-soft)] text-[var(--accent-soft-text)]"><Sparkles className="h-7 w-7"/></div>
          <h1 className="text-4xl sm:text-5xl font-semibold tracking-tight leading-tight">Learn with your own AI study partner.</h1>
          <p className="mt-5 text-base sm:text-lg leading-relaxed text-[var(--text-secondary)]">Ask about any topic, turn your PDFs into study notes, and practice what you learn.</p>
        </section>
        <div className="mt-10 grid gap-4 sm:grid-cols-2">
          {onStartGeneral && <section className="flex flex-col rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 gap-4">
            <div className="h-12 w-12 grid place-items-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-soft-text)]"><MessageCircle className="h-6 w-6"/></div>
            <div className="flex-1"><h2 className="text-xl font-semibold">General AI Chat</h2><p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">Get explanations, coding help, interview practice and multilingual answers. No documents needed.</p></div>
            <Button variant="primary" size="lg" disabled={unavailable} onClick={onStartGeneral} className="w-full justify-between">Start General Chat <ArrowRight className="h-4 w-4"/></Button>
          </section>}
          <section className="flex flex-col rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 gap-4">
            <div className="h-12 w-12 grid place-items-center rounded-xl bg-[var(--accent-soft)] text-[var(--accent-soft-text)]"><FileUp className="h-6 w-6"/></div>
            <div className="flex-1"><h2 className="text-xl font-semibold">Grounded PDF Q&amp;A</h2><p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">{personalWorkspaceEnabled ? "Ask questions about your study materials. Inspect the exact source pages and practice with quizzes and flashcards." : "Personal uploads are disabled. Try the sample library below."}</p></div>
            <Button variant="outline" size="lg" disabled={!personalWorkspaceEnabled || unavailable} className="w-full justify-between" onClick={onStartPersonal}>{personalWorkspaceEnabled ? "Study My Documents" : "Personal Uploads Disabled"} <ArrowRight className="h-4 w-4"/></Button>
            {personalWorkspaceEnabled && personalSummaryText && <p className="text-xs text-[var(--text-secondary)]">{personalSummaryText}</p>}
          </section>
        </div>
        <section className="mt-4 flex flex-wrap items-center gap-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-5">
          <div className="h-10 w-10 rounded-xl grid place-items-center bg-[var(--bg-muted)]"><BookOpen className="h-5 w-5"/></div>
          <div className="flex-1 min-w-40"><h2 className="font-semibold">Try the sample library</h2><p className="text-sm mt-1 text-[var(--text-secondary)]">Explore citation-backed chat using four curated sample PDFs.</p></div>
          <Button variant="outline" disabled={unavailable} onClick={onStartDemo}>{demoLoading ? "Preparing Demo..." : canResumeDemo ? "Resume Demo Setup" : "Explore Demo"}</Button>
        </section>
        {demoLoading && demoProgressMessage && <p role="status" aria-live="polite" className="mt-5 p-4 rounded-xl bg-[var(--accent-soft)] text-sm">{demoProgressMessage}</p>}
        {noticeMessage && !errorMessage && <p role="status" className="mt-5 p-4 rounded-xl bg-[var(--bg-muted)] text-sm">{noticeMessage}</p>}
        {errorMessage && <p role="alert" className="mt-5 p-4 rounded-xl border border-red-300 text-red-700 dark:text-red-200 text-sm">{errorMessage}</p>}
        <div className="mt-7 rounded-xl p-4 flex gap-3 text-xs leading-relaxed text-[var(--text-secondary)]">
          <ShieldCheck className="h-5 w-5 shrink-0 text-[var(--accent-primary)]"/>
          <p>Guest workspaces are temporary. AI processing requires your consent; never upload confidential files. The free backend may take up to 90 seconds to wake after inactivity. Export your chats before your session expires.</p>
        </div>
      </main>
    </div>
  );
}
