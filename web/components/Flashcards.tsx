"use client";

import { useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";

import { api } from "@/lib/api";
import { plural } from "@/lib/format";
import { Inline } from "@/lib/markdown";
import type { Card, DeckStats } from "@/lib/types";

// Flashcard review, shared by a lesson's Flashcards tab and Today's review. The card flips to show the answer (it
// acts as a button, so Space and Enter flip it too; a locator on a face seeks instead), then the learner grades how
// well they remembered it. The server schedules the card with SM-2 (POST /api/cards/{id}/review); "Again" also
// brings it back later in this session. After a grade the focus goes back to the card.

const GRADES = [
  { grade: "again", label: "Again", className: "btn-danger" },
  { grade: "hard", label: "Hard", className: "" },
  { grade: "good", label: "Good", className: "btn-primary" },
  { grade: "easy", label: "Easy", className: "" },
] as const;

export function Reviewer({ cards, status, chips, onGraded, done, onLocator }: {
  cards: Card[];
  status: (card: Card, remaining: number) => ReactNode;
  chips: (card: Card) => string[];
  onGraded?: () => void;
  done: ReactNode;
  onLocator?: (loc: string) => void;
}) {
  const [queue, setQueue] = useState(cards);
  const [flipped, setFlipped] = useState(false);
  const [seen, setSeen] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const flash = useRef<HTMLDivElement>(null);
  const card = queue[0];

  const grade = async (g: (typeof GRADES)[number]["grade"]) => {
    setBusy(true);
    try {
      const r = await api<{ interval_days: number }>(`/api/cards/${card.id}/review`, { json: { grade: g } });
      const next = g === "again" ? [...queue.slice(1), card] : queue.slice(1);
      setQueue(next);
      setFlipped(false);
      setSeen(false);
      (next.length ? flash : root).current?.focus();
      setNote(r.interval_days < 1 ? "See it again soon." : `Next review in ${plural(Math.round(r.interval_days), "day")}.`);
      onGraded?.();
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const flip = () => { setFlipped((f) => !f); setSeen(true); };
  // a locator on a face seeks without turning the card
  const click = (e: MouseEvent) => { if (!(e.target as HTMLElement).closest("button")) flip(); };
  const key = (e: KeyboardEvent) => { if (e.target === e.currentTarget && (e.key === " " || e.key === "Enter")) { e.preventDefault(); flip(); } };

  return (
    <div ref={root} tabIndex={-1} className="outline-none">
      {!card ? done : <>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-sm">
          <span className="muted">{status(card, queue.length)}</span>
          <span className="flex gap-1">{chips(card).map((c) => <span key={c} className="chip">{c}</span>)}</span>
        </div>
        {/* the card reads as its visible face; the hidden face is inert, so its locators can't be tabbed to */}
        <div ref={flash} role="button" tabIndex={0} className={`flash ${flipped ? "flipped" : ""}`} onClick={click} onKeyDown={key}>
          <span className="inner">
            <span className="face front" aria-hidden={flipped} inert={flipped}>
              <span><span className="sr-only">Question: </span><Inline text={card.front} onLocator={onLocator} />
                <span className="sr-only"> Press to see the answer.</span></span></span>
            <span className="face back" aria-hidden={!flipped} inert={!flipped}>
              <span><span className="sr-only">Answer: </span><Inline text={card.back} onLocator={onLocator} />
                <span className="sr-only"> Press to see the question again.</span></span></span>
          </span>
        </div>
        {seen && (
          <div className="mt-3 grid grid-cols-4 gap-2" role="group" aria-label="How well did you remember it?">
            {GRADES.map((g) => (
              <button key={g.grade} className={`btn justify-center ${g.className}`} disabled={busy} onClick={() => grade(g.grade)}>{g.label}</button>
            ))}
          </div>
        )}
      </>}
      <p className="muted mt-2 text-sm" role="status">{note}</p>
    </div>
  );
}

/** The deck's numbers, as tiles: due, new, learning, young, mastered, retention. */
export function DeckTiles({ d }: { d: DeckStats }) {
  const tiles: [string, ReactNode, string][] = [
    ["Due", d.due_reviews, "reviews due now"], ["New", d.new, "never reviewed"],
    ["Learning", d.learning, "in their first steps"], ["Young", d.young, "interval under 21 days"],
    ["Mastered", d.mastered, "interval of 21 days or more"],
    ["Retention", d.retention != null ? `${d.retention}%` : "–", `scheduled reviews remembered, last ${d.window_days} days`],
  ];
  return (
    <dl className="mb-3 grid grid-cols-3 gap-2 sm:grid-cols-6">
      {tiles.map(([label, value, hint]) => (
        <div key={label} title={hint} className="rounded-lg bg-surface-2 px-3 py-2">
          <dt className="muted text-xs">{label}</dt><dd className="text-lg font-semibold">{value ?? "–"}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Reviews due on each of the next seven days, as bars. */
export function Forecast({ days }: { days: number[] }) {
  const max = Math.max(1, ...days);
  const [now] = useState(Date.now);
  const label = (i: number) => (i === 0 ? "Today" : new Date(now + i * 864e5).toLocaleDateString(undefined, { weekday: "short" }));
  return (
    <ol className="flex items-end gap-2 overflow-x-auto" aria-label="Reviews due in the next 7 days">
      {days.map((n, i) => (
        <li key={i} className="flex min-w-9 flex-col items-center gap-0.5 text-xs">
          <span className="w-5 rounded-t bg-accent" style={{ height: `${Math.max(2, Math.round((60 * n) / max))}px` }} title={`${n} due`} />
          <span>{n}</span><span className="muted">{label(i)}</span>
        </li>
      ))}
    </ol>
  );
}
