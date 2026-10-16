"use client";

import { useEffect, useState } from "react";

import { useLesson } from "@/components/LessonProvider";
import { QuestionCard } from "@/components/QuestionCard";
import { api } from "@/lib/api";
import type { Question } from "@/lib/types";

// Adaptive practice (GET /api/lessons/{id}/adaptive): the next question up Bloom's taxonomy for the concept the
// learner most needs, why it was chosen, and the ladder for every concept. Each "Next question" is a new round, so
// a question the server hands back again (the only one left at that level) is fetched and shown fresh.

type Ladder = { concept: string; levels: Record<string, string>; current: string | null; progress: number };
type Next = { question: Question | null; reason: string; levels: string[]; ladder: Ladder[] };

const SHORT: Record<string, string> = { remember: "Rem", understand: "Und", apply: "App", analyze: "Ana", evaluate: "Eva", create: "Cre" };
const MARK: Record<string, string> = { none: "", new: "○", learning: "◐", mastered: "●" };

export default function AdaptivePage() {
  const { lesson, seek } = useLesson();
  const [last, setLast] = useState<number | null>(null);
  const [round, setRound] = useState(0);
  const [d, setD] = useState<Next | null>(null);
  const [answered, setAnswered] = useState(false);
  const [error, setError] = useState("");
  const id = lesson?.id;
  useEffect(() => {
    if (!id) return;
    api<Next>(`/api/lessons/${id}/adaptive${last ? `?last=${last}` : ""}`).then((n) => { setD(n); setAnswered(false); }).catch((e) => setError(e.message));
  }, [id, last, round]);
  if (!lesson) return null;
  if (error) return <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>;
  if (!d) return <p className="muted">Loading…</p>;
  const q = d.question;

  return (
    <section>
      <p className="muted mb-3 text-sm">Adaptive practice picks the next question for you: the concept you most need, at the lowest cognitive
        level you haven&apos;t mastered yet, from recalling it up to creating with it.</p>
      {q ? (
        <>
          <p className="mb-3 rounded-lg bg-accent-2 px-3 py-2 text-sm">💡 {d.reason}</p>
          <ul><QuestionCard key={`${q.id}-${round}`} q={q} title={q.concept} onAnswered={() => setAnswered(true)} onLocator={seek}
                after={answered && <button className="btn btn-primary mt-3" onClick={() => { setLast(q.id); setRound((n) => n + 1); }}>Next question →</button>} /></ul>
        </>
      ) : <div className="card text-center"><div className="text-3xl" aria-hidden>🏔️</div>{d.reason}</div>}
      <h2 className="mb-2 mt-5 font-semibold">Your Bloom ladder</h2>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="border-b border-border"><th className="p-1.5 text-left">Concept</th>
            {d.levels.map((l) => <th key={l} title={l} className="p-1.5">{SHORT[l]}</th>)}<th className="p-1.5 text-left">Progress</th></tr></thead>
          <tbody>
            {d.ladder.map((r) => (
              <tr key={r.concept} className="border-b border-border">
                <td className="p-1.5">{r.concept}</td>
                {d.levels.map((l) => (
                  <td key={l} className={`p-1.5 text-center ${r.current === l ? "bg-accent-2 text-accent" : ""}`}
                      title={`${l}: ${r.levels[l] === "none" ? "no questions" : r.levels[l]}`}>{MARK[r.levels[l]]}</td>
                ))}
                <td className="p-1.5"><div className="h-1.5 w-24 rounded-full bg-surface-2" title={`${r.progress}%`}>
                  <span className="sr-only">{r.progress}%</span>
                  <div className="h-1.5 rounded-full bg-accent" style={{ width: `${r.progress}%` }} /></div></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted mt-2 text-sm">● mastered (two right in a row) · ◐ in progress · ○ not tried · blank: no question at that level. Levels climb from Remember to Create.</p>
    </section>
  );
}
