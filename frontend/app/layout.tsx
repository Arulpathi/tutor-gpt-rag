import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { Providers } from "@/components/providers";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "TutorGPT — Grounded Document Intelligence Workspace",
  description:
    "Citation-grounded RAG document intelligence workspace backed by FastAPI, Qdrant, FastEmbed, and PostgreSQL.",
};

const THEME_INIT_SCRIPT = `
try {
  var saved = localStorage.getItem("tutorgpt-theme");
  var meta = document.querySelector('meta[name="color-scheme"]');
  if (meta && (saved === "light" || saved === "dark")) {
    meta.setAttribute("content", saved);
  }
} catch (e) {}
`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <head>
        <meta name="color-scheme" content="light dark" />
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body className={`${geistSans.variable} ${geistMono.variable} antialiased min-h-screen`}>
        <a href="#main-workspace" className="skip-link">
          Skip to workspace
        </a>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
