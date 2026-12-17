"use client";

import React from "react";
import { BookOpenCheck, Database, FileUp, MessageSquareQuote, Sparkles } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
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

const WORKFLOW_STEPS = [
  {
    icon: FileUp,
    title: "1. Add Study PDFs",
    detail: "Explore the sample documents or add your own digital study PDFs within your workspace limits.",
  },
  {
    icon: Database,
    title: "2. Index & Search",
    detail: "Build semantic and keyword search indexes strictly scoped to your temporary workspace.",
  },
  {
    icon: MessageSquareQuote,
    title: "3. Ask Grounded Questions",
    detail: "Ask questions with explicit consent or inspect retrieved excerpts without AI synthesis.",
  },
  {
    icon: BookOpenCheck,
    title: "4. Verify Citations",
    detail: "Click any [E#] badge to inspect the exact filename, page number, and verified source quote.",
  },
] as const;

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
              Study &amp; Citation Workspace
            </span>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone="indigo">Temporary Study Workspace</Badge>
          <ThemeToggle />
        </div>
      </header>

      <main id="main-workspace" tabIndex={-1} className="flex-1 mx-auto w-full max-w-5xl px-4 sm:px-6 py-8 sm:py-12">
        <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 sm:p-10 shadow-xs">
          <div className="max-w-3xl">
            <Badge tone="neutral">Citation-Grounded PDF Study Assistant</Badge>
            <h1 className="mt-3 text-2xl sm:text-3xl font-semibold tracking-tight">
              Grounded PDF Q&amp;A with Inspectable Source Citations
            </h1>
            <p className="mt-3 text-sm sm:text-base text-[var(--text-secondary)] leading-relaxed">
              Study with AI answers linked to source pages. Choose our pre-loaded 4-PDF
              sample demo or open a temporary personal workspace for your own digital study PDFs.
            </p>

            {onStartGeneral && <div className="mt-5 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4 flex flex-wrap items-center justify-between gap-3"><div><h2 className="font-semibold text-sm">General AI Chat</h2><p className="mt-1 text-xs text-[var(--text-secondary)]">Ask a question or practice a topic without uploading PDFs.</p></div><Button variant="primary" disabled={demoLoading || personalLoading} onClick={onStartGeneral}>Start General Chat</Button></div>}
            <div className="mt-6 grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4 flex flex-col justify-between gap-3">
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                      Explore Demo
                    </h2>
                    <Badge tone="indigo">4 Sample PDFs</Badge>
                  </div>
                  <p className="mt-1.5 text-xs text-[var(--text-secondary)] leading-relaxed">
                    Load curated CS204 lecture notes, syllabus, benchmark guide, and adversarial sample
                    to test citation grounding immediately.
                  </p>
                </div>
                <Button
                  variant="primary"
                  size="lg"
                  onClick={onStartDemo}
                  disabled={demoLoading || personalLoading}
                  className="w-full"
                >
                  <Sparkles className="h-4 w-4" aria-hidden="true" />
                  {demoLoading
                    ? "Preparing Demo..."
                    : canResumeDemo
                      ? "Resume Demo Setup"
                      : "Explore Demo"}
                </Button>
              </div>

              <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-4 flex flex-col justify-between gap-3">
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                      Study My Documents
                    </h2>
                    <Badge tone={personalWorkspaceEnabled ? "success" : "neutral"}>
                      {personalWorkspaceEnabled ? "Personal PDFs" : "Demo-Only Mode"}
                    </Badge>
                  </div>
                  <p className="mt-1.5 text-xs text-[var(--text-secondary)] leading-relaxed">
                    {personalWorkspaceEnabled
                      ? personalSummaryText ||
                        "Upload digital PDFs and ask grounded questions in an isolated temporary workspace."
                      : "Personal PDF uploads are disabled in this demo-only deployment. Use Explore Demo to try the complete workflow."}
                  </p>
                </div>
                <Button
                  variant="outline"
                  size="lg"
                  onClick={onStartPersonal}
                  disabled={!personalWorkspaceEnabled || demoLoading || personalLoading}
                  className="w-full"
                >
                  <FileUp className="h-4 w-4" aria-hidden="true" />
                  {personalLoading
                    ? "Creating Personal Workspace..."
                    : personalWorkspaceEnabled
                      ? "Study My Documents"
                      : "Personal Uploads Disabled"}
                </Button>
              </div>
            </div>

            <div className="mt-4 space-y-1.5 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)] px-3.5 py-2.5 text-xs text-[var(--text-secondary)] leading-relaxed">
              <p>
                <strong className="text-[var(--text-primary)]">Temporary workspace:</strong>{" "}
                Uploaded PDFs are processed into stored text chunks for your isolated session.
                Personal sessions expire at the displayed time; expired data is cleaned up when the server is
                running. Reset Session deletes your active workspace. Excerpts go to Groq only with
                your consent. Do not upload confidential or private files.
              </p>
              <p>
                <strong className="text-[var(--text-primary)]">Wake-up note:</strong> After 15
                minutes of inactivity on this free host, starting a session or first indexing step may
                take 45–90 seconds while the server wakes cleanly.
              </p>
            </div>

            {demoLoading && demoProgressMessage && (
              <div
                role="status"
                aria-live="polite"
                className="mt-4 rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2.5 text-sm text-indigo-900 dark:border-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-200"
              >
                {demoProgressMessage}
              </div>
            )}

            {noticeMessage && !errorMessage && (
              <div
                role="status"
                className="mt-4 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)] px-3.5 py-2.5 text-sm text-[var(--text-primary)]"
              >
                {noticeMessage}
              </div>
            )}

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
