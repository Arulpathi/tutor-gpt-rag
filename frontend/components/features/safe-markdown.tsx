"use client";

import React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

const ALLOWED_URL_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);

export function sanitizeMarkdownUrl(rawUrl: string): string {
  const trimmed = rawUrl.trim();
  if (!trimmed) return "";
  if (trimmed.startsWith("#") || trimmed.startsWith("/")) {
    return trimmed;
  }
  try {
    const parsed = new URL(trimmed);
    return ALLOWED_URL_PROTOCOLS.has(parsed.protocol) ? trimmed : "";
  } catch {
    return "";
  }
}

export function SafeMarkdown({ content }: { content: string }) {
  return (
    <div className="space-y-3 text-[14px] sm:text-[15px] leading-[1.75] text-[var(--text-primary)] break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        urlTransform={(url) => sanitizeMarkdownUrl(url)}
        components={{
          h1: ({ children }) => <h2 className="text-xl font-semibold mt-4">{children}</h2>,
          h2: ({ children }) => <h3 className="text-lg font-semibold mt-3">{children}</h3>,
          h3: ({ children }) => <h4 className="text-base font-semibold mt-3">{children}</h4>,
          table: ({ children }) => <div className="overflow-x-auto"><table className="w-full text-left border-collapse text-sm">{children}</table></div>,
          th: ({ children }) => <th className="border border-[var(--border-subtle)] p-2 bg-[var(--bg-muted)]">{children}</th>,
          td: ({ children }) => <td className="border border-[var(--border-subtle)] p-2">{children}</td>,
          p: ({ children }) => <p className="whitespace-pre-wrap">{children}</p>,
          ul: ({ children }) => <ul className="list-disc pl-5 space-y-1">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal pl-5 space-y-1">{children}</ol>,
          li: ({ children }) => <li>{children}</li>,
          // Never auto-load externally hosted images or tracking pixels from untrusted Markdown
          img: ({ alt }) => (
            <span className="inline-block rounded border border-[var(--border-subtle)] bg-[var(--bg-muted)] px-1.5 py-0.5 text-xs text-[var(--text-secondary)]">
              [External image blocked{alt ? `: ${alt}` : ""}]
            </span>
          ),
          code: ({ children }) => (
            <code className="rounded bg-[var(--bg-muted)] px-1.5 py-0.5 font-mono text-xs">
              {children}
            </code>
          ),
          pre: ({ children }) => (
            <pre className="overflow-x-auto rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)] p-3 font-mono text-xs">
              {children}
            </pre>
          ),
          a: ({ href, children }) => {
            const safeHref = href ? sanitizeMarkdownUrl(href) : "";
            if (!safeHref) {
              return <span className="underline decoration-dotted">{children}</span>;
            }
            return (
              <a
                href={safeHref}
                target="_blank"
                rel="noopener noreferrer"
                className="text-[var(--accent-primary)] underline underline-offset-2 hover:opacity-80"
              >
                {children}
              </a>
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
