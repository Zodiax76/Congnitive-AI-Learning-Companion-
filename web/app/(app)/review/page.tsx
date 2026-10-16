"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { DeckTiles, Forecast, Reviewer } from "@/components/Flashcards";
import { api } from "@/lib/api";
import { plural } from "@/lib/format";
import type { Card, DeckStats } from "@/lib/types";

// Today's review across every lesson (GET /api/reviews/today): the deck's numbers, the week's forecast and the due
// cards. The numbers follow each grade.

type Today = DeckStats & { cards: number; reviews: number; success_rate: number | null; lessons: number; forecast: number[];
                           queue: (Card & { lesson_id: number; lesson_title: string; state: string })[] };

export default function ReviewPage() {
  const [d, setD] = useState<Today | null>(null);
  const [stats, setStats] = useState<Today | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Today>("/api/reviews/today").then((t) => { setD(t); setStats(t); }).catch((e) => setError(e.message));
  }, []);
  const refresh = useCallback(() => { api<Today>("/api/reviews/today?limit=1").then(setStats).catch(() => {}); }, []);

  return (
    <section>
      <h1 className="mb-4 text-2xl font-semibold">Today&apos;s review</h1>
      {error && <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {!d && !error && <p className="muted">Loading…</p>}
      {d && !d.cards && <div className="card muted text-center">No flashcards yet. Add a lesson and its cards appear here.</div>}
      {d && !!d.cards && stats && (
        <>
          <div className="card mb-4">
            <DeckTiles d={stats} />
            <p className="muted mb-3 text-sm">
              {stats.reviews} reviews in the last {stats.window_days} days · {stats.success_rate ?? "–"}% remembered overall ·
              across {plural(stats.lessons, "lesson")}. Scheduling is SM-2: each card comes back just before you&apos;d forget it.
            </p>
            <h2 className="mb-2 font-semibold">Next 7 days</h2>
            <Forecast days={stats.forecast} />
          </div>
          <div className="card">
            <Reviewer cards={d.queue} onGraded={refresh}
              status={(c, n) => {
                const card = c as Today["queue"][number];
                return <>{n} to go · <Link href={`/lesson/${card.lesson_id}/cards`}>{card.lesson_title}</Link></>;
              }}
              chips={(c) => [c.bloom || "remember", (c as Today["queue"][number]).state]}
              done={<div className="text-center"><div className="text-3xl" aria-hidden>🎉</div><b>All caught up for today.</b></div>} />
          </div>
        </>
      )}
    </section>
  );
}
