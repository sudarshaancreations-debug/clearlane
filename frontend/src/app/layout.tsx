import type { Metadata } from "next";
import "./globals.css";
import { AppShell } from "@/components/AppShell";

export const metadata: Metadata = {
  title: "AnythingRouter — Local AI Gateway & RAG Companion",
  description:
    "MIT-licensed local-first OpenAI-compatible multi-lane AI gateway and RAG companion for AnythingLLM.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
