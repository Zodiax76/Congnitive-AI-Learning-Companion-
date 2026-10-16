"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { DeckTiles, Reviewer } from "@/components/Flashcards";
import { useLesson } from "@/components/LessonProvider";
import { api } from "@/lib/api";
import type { Card, DeckStats } from "@/lib/types";

// The lesson's flashcards: the cards due now (GET /api/lessons/{id}/cards), filtered by level or chapter, and the
// deck's numbers, which follow each grade. A new filter clears the cards first, so the reviewer starts afresh on
// the filtered ones (and never shows the last filter's cards under an error).

const LEVELS = ["remember", "understand", "apply", "analyze", "evaluate"];
type Due = { due: Card[]; total: number; next_due_at: number | null };

export default function CardsPage() {
  const { lesson, seek } = useLesson();
  const [f, setF] = useState({ bloom: "", chapter: useSearchParams().get("chapter") ?? "" });
  const [due, setDue] = useState<Due | null>(null);
  const [deck, setDeck] = useState<DeckStats | null>(null);
  const [error, setError] = useState("");
  const id = lesson?.id;

  const loadDeck = useCallback(() => {
    if (id) api<DeckStats>(`/api/lessons/${id}/cards/stats`).then(setDeck).catch(() => {});
  }, [id]);
  useEffect(() => {
    if (!id) return;
    let live = true;
    const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
    api<Due>(`/api/lessons/${id}/cards${qs ? `?${qs}` : ""}`)
      .then((r) => { if (live) setDue(r); }).catch((e) => { if (live) setError(e.message); });
    loadDeck();
    return () => { live = false; };
  }, [id, f, loadDeck]);
  const filter = (next: typeof f) => { setF(next); setDue(null); setError(""); };

  if (!lesson) return null;
  const chapters = lesson.analysis.sections.filter((c) => c.id);
  return (
    <section>
      {deck && <DeckTiles d={deck} />}
      <div className="mb-3 flex flex-wrap gap-2">
        <select className="input w-auto" aria-label="Cognitive level" value={f.bloom} onChange={(e) => filter({ ...f, bloom: e.target.value })}>
          <option value="">All levels</option>
          {LEVELS.map((b) => <option key={b} value={b}>{b[0].toUpperCase() + b.slice(1)}</option>)}
        </select>
        {chapters.length > 1 && (
          <select className="input w-auto" aria-label="Chapter" value={f.chapter} onChange={(e) => filter({ ...f, chapter: e.target.value })}>
            <option value="">All chapters</option>
            {chapters.map((c, i) => <option key={c.id} value={c.id}>{i + 1}. {c.title}</option>)}
          </select>
        )}
      </div>
      {error && <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {due && (
        <Reviewer cards={due.due} onGraded={loadDeck} onLocator={seek}
          status={(_, n) => `${n} due · press the card to flip it`}
          chips={(c) => [c.bloom || "remember", c.concept]}
          done={<div className="card text-center">
            <div className="text-3xl" aria-hidden>🎉</div>
            <b>All caught up{f.bloom || f.chapter ? " with these cards" : ""}.</b>
            <p>{due.total} cards in this deck.{due.next_due_at && ` Next review: ${new Date(due.next_due_at * 1000).toLocaleString()}.`}</p>
            <p className="muted text-sm">Spaced repetition (SM-2) schedules each card just before you&apos;d forget it.</p>
          </div>} />
      )}
    </section>
  );
}
