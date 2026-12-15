"use client";

import React from "react";
import { BookOpenCheck, Database, FileUp, MessageSquareQuote, Sparkles } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import { ThemeToggle } from "@/components/theme-toggle";

export interface LandingOnboardingProps {
  onStartDemo: () => void;
  onStartBlank: () => void;
  demoLoading: boolean;
  blankLoading: boolean;
  errorMessage: string | null;
}

const WORKFLOW_STEPS = [
  {
    icon: FileUp,
    title: "1. Upload PDFs",
    detail: "Validated, isolated digital PDF parsing with 10 MB and 100-page safety bounds.",
  },
  {
    icon: Database,
    title: "2. Index Evidence",
    detail: "Local 384d FastEmbed ONNX embeddings stored in Qdrant + hybrid BM25 RRF.",
  },
  {
    icon: MessageSquareQuote,
    title: "3. Ask Grounded Questions",
    detail: "Bounded context budgets, prompt delimiter escaping, and insufficient-evidence refusal.",
  },
  {
    icon: BookOpenCheck,
    title: "4. Inspect Source Citations",
    detail: "Every [E#] badge maps 1-to-1 to canonical PostgreSQL quotes, files, and page numbers.",
  },
] as const;

export function LandingOnboarding({
  onStartDemo,
  onStartBlank,
  demoLoading,
  blankLoading,
  errorMessage,
}: LandingOnboardingProps) {
  return (
    <div className="min-h-screen flex flex-col bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <header className="border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 sm:px-6 py-3 flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="h-8 w-8 rounded-lg bg-[var(--accent-primary)] text-white flex items-center justify-center font-bold text-sm">
            TG
          </div>
          <div>
            <span className="font-semibold text-sm tracking-tight">TutorGPT</span>
            <span className="ml-2 text-xs text-[var(--text-secondary)] hidden sm:inline">
              Document Intelligence Workspace
            </span>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone="indigo">Portfolio Demo</Badge>
          <ThemeToggle />
        </div>
      </header>

      <main id="main-workspace" tabIndex={-1} className="flex-1 mx-auto w-full max-w-5xl px-4 sm:px-6 py-10 sm:py-14">
        <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 sm:p-10 shadow-xs">
          <div className="max-w-2xl">
            <Badge tone="neutral">Citation-Verified RAG Architecture</Badge>
            <h1 className="mt-3 text-2xl sm:text-3xl font-semibold tracking-tight">
              Grounded PDF Q&amp;A with Inspectable Source Provenance
            </h1>
            <p className="mt-3 text-sm sm:text-base text-[var(--text-secondary)] leading-relaxed">
              Launch an isolated anonymous session in one click with our synthetic CS204 &amp;
              Information Retrieval corpus, or start a blank workspace to upload your own
              non-confidential digital PDFs.
            </p>

            <div className="mt-6 flex flex-wrap items-center gap-3">
              <Button
                variant="primary"
                size="lg"
                onClick={onStartDemo}
                disabled={demoLoading || blankLoading}
              >
                <Sparkles className="h-4 w-4" aria-hidden="true" />
                {demoLoading ? "Initializing Synthetic Demo..." : "Launch Synthetic Demo"}
              </Button>
              <Button
                variant="outline"
                size="lg"
                onClick={onStartBlank}
                disabled={demoLoading || blankLoading}
              >
                {blankLoading ? "Creating Session..." : "Start Blank Workspace"}
              </Button>
            </div>

            {errorMessage && (
              <div
                role="alert"
                className="mt-4 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/50 dark:text-red-200"
              >
                {errorMessage}
              </div>
            )}
          </div>

          <section aria-labelledby="workflow-heading" className="mt-10 pt-8 border-t border-[var(--border-subtle)]">
            <h2 id="workflow-heading" className="text-xs font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
              End-to-End Pipeline
            </h2>
            <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
              {WORKFLOW_STEPS.map((step) => {
                const Icon = step.icon;
                return (
                  <div
                    key={step.title}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4"
                  >
                    <div className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent-soft-text)]">
                      <Icon className="h-4 w-4" aria-hidden="true" />
                    </div>
                    <h3 className="mt-3 text-sm font-semibold">{step.title}</h3>
                    <p className="mt-1 text-xs text-[var(--text-secondary)] leading-relaxed">
                      {step.detail}
                    </p>
                  </div>
                );
              })}
            </div>
          </section>

          <footer className="mt-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)] px-4 py-3 text-xs text-[var(--text-secondary)] leading-relaxed">
            <strong className="text-[var(--text-primary)]">Independent Portfolio Disclaimer:</strong>{" "}
            This application is an independent engineering project reconstructing an earlier
            collaborative academic concept into a modular FastAPI + Next.js RAG platform. Use
            synthetic or non-sensitive sample PDFs only—never upload private, client, or
            proprietary records.
          </footer>
        </div>
      </main>
    </div>
  );
}
