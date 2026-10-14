import type { Metadata } from "next";
import { connection } from "next/server";
import "./globals.css";

export const metadata: Metadata = {
  title: "Cognitive Companion",
  description: "A privacy-preserving, locally deployed cognitive learning platform",
};

// Every page renders per request: the CSP nonce from proxy.ts is new each time (Next.js CSP guide, "Forcing
// dynamic rendering"). The fonts are the system's own, so nothing is fetched from outside, as everywhere else.
export default async function RootLayout({ children }: LayoutProps<"/">) {
  await connection();
  return (
    <html lang="en" className="h-full antialiased">
      <body className="flex min-h-full flex-col">{children}</body>
    </html>
  );
}
