"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { ClassicLink } from "@/components/ClassicLink";
import { api, ApiError, refreshSession } from "@/lib/api";
import { disconnect, useLive, useLiveConnected } from "@/lib/live";
import type { Me } from "@/lib/types";

const MeContext = createContext<Me | null>(null);
export const useMe = () => useContext(MeContext);
const SetMeContext = createContext<(me: Me) => void>(() => {});
/** Replaces the signed-in account's details everywhere (the profile page after saving). */
export const useSetMe = () => useContext(SetMeContext);
const RefreshBadgesContext = createContext<() => void>(() => {});
/** Re-polls the header's unread-messages and connection-request badges (after reading a thread, answering a request). */
export const useRefreshBadges = () => useContext(RefreshBadgesContext);

type Engine = { engine: string; model: string; ollama_host?: string; embedding_model?: string; embedding_available?: boolean };

const NAV: { label: string; href: string; badge?: "requests" | "messages" }[] = [
  { label: "Library", href: "/library" },
  { label: "Community", href: "/community", badge: "requests" },
  { label: "Messages", href: "/messages", badge: "messages" },
  { label: "Review", href: "/review" },
  { label: "Graph", href: "/graph" },
  { label: "Dashboard", href: "/dashboard" },
];

// Study time (brief section 11): while a lesson or Today's review is open, visible and in use (some input in the
// last two minutes, or its media playing), report 30 s at a time. The server never credits more than elapsed.
const STUDY_BEAT = 30;
function useStudyTime(signedIn: boolean, path: string) {
  const where = useRef(path);
  useEffect(() => { where.current = path; }, [path]);
  useEffect(() => {
    if (!signedIn) return;
    let lastInput = Date.now();
    const touch = () => { lastInput = Date.now(); };
    const events = ["pointerdown", "keydown", "scroll", "pointermove"];
    events.forEach((e) => addEventListener(e, touch, { passive: true, capture: true }));
    const timer = setInterval(() => {
      const [, view, id] = where.current.split("/");
      if (document.visibilityState !== "visible" || !(view === "lesson" || view === "review")) return;
      const playing = [...document.querySelectorAll<HTMLMediaElement>("video, audio")].some((m) => !m.paused);
      if (!playing && Date.now() - lastInput > 120000) return;
      api("/api/study-time", { json: { lesson_id: view === "lesson" ? +id : null, seconds: STUDY_BEAT } }).catch(() => {});
    }, STUDY_BEAT * 1000);
    const warm = setInterval(refreshSession, 12 * 60 * 1000);   // keep the session warm
    return () => { events.forEach((e) => removeEventListener(e, touch, { capture: true })); clearInterval(timer); clearInterval(warm); };
  }, [signedIn]);
}

export function AppShell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [meError, setMeError] = useState("");
  const [engine, setEngine] = useState<Engine | null>(null);
  const [badges, setBadges] = useState({ messages: 0, requests: 0 });
  const router = useRouter();
  const path = usePathname();
  const first = useRef(path);
  const live = useLiveConnected();

  const loadMe = useCallback(() => {
    api<Me>("/api/me").then((m) => { setMe(m); setMeError(""); }).catch((e) => {
      if (e instanceof ApiError && e.status === 401) router.replace(`/login?next=${encodeURIComponent(first.current)}`);
      else setMeError((e as Error).message);
    });
  }, [router]);
  useEffect(() => {
    loadMe();
    api<Engine>("/api/system/engine").then(setEngine).catch(() => {});
  }, [loadMe]);

  // only the latest poll's answer counts, so one sent before a thread was marked read can't overwrite a newer count
  const pollSeq = useRef(0);
  const pollBadges = useCallback(() => {
    const n = ++pollSeq.current;
    Promise.all([api<{ messages: number }>("/api/messages/unread"), api<{ requests: number }>("/api/requests/count")])
      .then(([m, r]) => n === pollSeq.current && setBadges({ messages: m.messages, requests: r.requests })).catch(() => {});
  }, []);
  useEffect(() => {
    if (!me) return;
    pollBadges();
    const timer = setInterval(pollBadges, 60000);   // live events do the fast path
    return () => clearInterval(timer);
  }, [me, pollBadges, path]);
  useLive((e) => ["dm", "connection"].includes(e.type) && pollBadges());
  useStudyTime(!!me, path);

  const signOut = async () => {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    disconnect();
    router.replace("/login");
  };
  const tab = (href: string, label: string, badge = 0, title?: string) => (
    <Link key={href} href={href} title={title} aria-current={path.startsWith(href) ? "page" : undefined}
          className={`rounded-lg px-3 py-1.5 text-sm hover:bg-surface-2 hover:no-underline ${path.startsWith(href) ? "bg-accent-2 text-accent" : "text-muted"}`}>
      {label}{!!badge && <span className="ml-1 rounded-full bg-accent px-1.5 text-xs text-accent-text" aria-label={`${badge} new`}>{badge}</span>}
    </Link>
  );

  return (
    <MeContext.Provider value={me}><SetMeContext.Provider value={setMe}><RefreshBadgesContext.Provider value={pollBadges}>
      <header className="sticky top-0 z-10 border-b border-border bg-surface">
        <nav aria-label="Main" className="mx-auto flex max-w-6xl flex-wrap items-center gap-1 px-4 py-2">
          <Link href="/library" className="mr-3 flex items-center gap-2 font-semibold text-text no-underline">
            <span aria-hidden className="grid h-7 w-7 place-items-center rounded-lg bg-accent text-accent-text">🧠</span>
            Cognitive Companion
          </Link>
          {NAV.map((item) => tab(item.href, item.label, item.badge ? badges[item.badge] : 0))}
          <span className="ml-auto flex flex-wrap items-center gap-2 text-sm">
            {me?.permissions.includes("admin:system") && tab("/admin", "Admin")}
            <span role="img" aria-label={live ? "Live updates connected" : "Live updates disconnected"} title={live ? "Live updates connected" : "Live updates disconnected"}
                  className={`inline-block h-2 w-2 rounded-full ${live ? "bg-good ring-3 ring-good-bg" : "bg-border"}`} />
            {engine && <span className={`rounded-md px-2 py-0.5 text-xs font-semibold uppercase ${engine.engine === "ollama" ? "bg-good-bg text-good" : "bg-warn-bg text-warn"}`}
                             title={engine.engine === "ollama" ? `Runs on this computer via Ollama (${engine.ollama_host}). Search: ${engine.embedding_available ? engine.embedding_model : "keywords only"}. Nothing leaves your machine.`
                               : "The local model isn't available, so the built-in offline engine is in use. Nothing leaves your machine."}>
              {engine.engine === "ollama" ? `Local AI · ${engine.model}` : "Offline engine"}</span>}
            {tab("/privacy", "Privacy", 0, "What is stored and where it's processed")}
            <ClassicLink href="/" className="text-muted" title="The previous interface">Classic view</ClassicLink>
            {me && tab("/profile", me.display_name)}
            {me && <button onClick={signOut} className="btn px-2.5 py-1">Sign out</button>}
          </span>
        </nav>
      </header>
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6">
        {meError && <p role="alert" className="mb-4 flex flex-wrap items-center gap-2 rounded-lg bg-bad-bg px-3 py-2 text-sm text-bad">
          Couldn&apos;t load your account: {meError}
          <button className="btn px-2 py-1" onClick={() => { setMeError(""); loadMe(); }}>Retry</button></p>}
        {children}
      </main>
    </RefreshBadgesContext.Provider></SetMeContext.Provider></MeContext.Provider>
  );
}
