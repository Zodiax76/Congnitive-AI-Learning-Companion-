"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { ClassicLink } from "@/components/ClassicLink";
import { api, ApiError } from "@/lib/api";
import type { Me } from "@/lib/types";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);

// Pages that have moved to this interface link inside it; the others open in the classic one (at /, outside the
// /app base path), so every feature stays reachable while the migration goes on.
const NAV: { label: string; href: string; classic?: boolean }[] = [
  { label: "Library", href: "/library" },
  { label: "Community", href: "/#/community", classic: true },
  { label: "Messages", href: "/#/messages", classic: true },
  { label: "Review", href: "/#/review", classic: true },
  { label: "Graph", href: "/#/graph", classic: true },
  { label: "Dashboard", href: "/#/dashboard", classic: true },
];

export function AppShell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [engine, setEngine] = useState<{ engine: string; model: string } | null>(null);
  const router = useRouter();
  const path = usePathname();

  useEffect(() => {
    api<Me>("/api/me").then(setMe).catch((e) => {
      if (e instanceof ApiError && e.status === 401) router.replace(`/login?next=${encodeURIComponent(path)}`);
    });
    api<{ engine: string; model: string }>("/api/system/engine").then(setEngine).catch(() => {});
  }, [router, path]);

  const signOut = async () => {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    router.replace("/login");
  };

  return (
    <MeContext.Provider value={me}>
      <header className="sticky top-0 z-10 border-b border-border bg-surface">
        <nav aria-label="Main" className="mx-auto flex max-w-6xl flex-wrap items-center gap-1 px-4 py-2">
          <Link href="/library" className="mr-3 flex items-center gap-2 font-semibold text-text no-underline">
            <span aria-hidden className="grid h-7 w-7 place-items-center rounded-lg bg-accent text-accent-text">🧠</span>
            Cognitive Companion
          </Link>
          {NAV.map((item) => item.classic
            ? <ClassicLink key={item.label} href={item.href} className="rounded-lg px-3 py-1.5 text-sm text-muted hover:bg-surface-2 hover:no-underline">{item.label}</ClassicLink>
            : <Link key={item.label} href={item.href}
                    className={`rounded-lg px-3 py-1.5 text-sm hover:bg-surface-2 hover:no-underline ${path.startsWith(item.href) ? "bg-accent-2 text-accent" : "text-muted"}`}>{item.label}</Link>)}
          <span className="ml-auto flex items-center gap-3 text-sm">
            {engine && <span className={`rounded-md px-2 py-0.5 text-xs font-semibold uppercase ${engine.engine === "ollama" ? "bg-good-bg text-good" : "bg-warn-bg text-warn"}`}>
              {engine.engine === "ollama" ? `Local AI · ${engine.model}` : "Offline engine"}</span>}
            <ClassicLink href="/" className="text-muted" title="The previous interface, with every page">Classic view</ClassicLink>
            {me && <span className="text-text">{me.display_name}</span>}
            {me && <button onClick={signOut} className="btn px-2.5 py-1">Sign out</button>}
          </span>
        </nav>
      </header>
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6">{children}</main>
    </MeContext.Provider>
  );
}
