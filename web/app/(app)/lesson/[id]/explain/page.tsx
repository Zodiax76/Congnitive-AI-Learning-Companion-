"use client";

import { useState, type FormEvent } from "react";

import { useLesson } from "@/components/LessonProvider";
import { api } from "@/lib/api";
import { Inline } from "@/lib/markdown";

// Explain it back, the Feynman technique (POST /api/lessons/{id}/explain): the learner explains a concept in their
// own words and the companion grades it, with what was covered, what is missing and a model answer.

type Graded = { score: number; feedback: string; strengths: string[]; gaps: string[]; model_answer: string; engine: string };

export default function ExplainPage() {
  const { lesson, seek } = useLesson();
  const [r, setR] = useState<Graded | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!lesson) return null;
  const seen = new Set(lesson.analysis.concepts.map((c) => c.term.toLowerCase()));
  const concepts = [...lesson.analysis.concepts.map((c) => c.term),
                    ...(lesson.analysis.glossary ?? []).filter((g) => !seen.has(g.term.toLowerCase())).map((g) => g.term)];

  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      setR(await api<Graded>(`/api/lessons/${lesson.id}/explain`, { json: Object.fromEntries(new FormData(e.currentTarget)) }));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <p className="muted mb-3 text-sm">The Feynman technique: explain a concept in your own words, as if teaching a friend. The companion grades
        your explanation and shows what you missed.</p>
      <form onSubmit={submit} className="grid gap-3">
        <label className="grid gap-1 text-sm">Concept
          <select name="concept" className="input">{concepts.map((c) => <option key={c}>{c}</option>)}</select></label>
        <label className="grid gap-1 text-sm">Your explanation
          <textarea name="text" rows={5} required className="input" placeholder="In my own words…" /></label>
        <div><button className="btn btn-primary" disabled={busy}>{busy ? "Evaluating…" : "Check my understanding"}</button></div>
      </form>
      {error && <p role="alert" className="mt-3 rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {r && (
        <div className="card mt-4" role="status">
          <div className="flex items-center gap-4">
            <span className="grid h-14 w-14 shrink-0 place-items-center rounded-full bg-accent-2 text-lg font-semibold text-accent">{r.score}</span>
            <div><b>{r.score >= 75 ? "Great understanding" : r.score >= 45 ? "Getting there" : "Needs more work"}</b><p>{r.feedback}</p></div>
          </div>
          {!!r.strengths.length && <><h3 className="mb-1 mt-3 font-semibold">What you covered</h3>
            <div className="flex flex-wrap gap-1">{r.strengths.map((s) => <span key={s} className="chip bg-good-bg text-good">{s}</span>)}</div></>}
          {!!r.gaps.length && <><h3 className="mb-1 mt-3 font-semibold">What&apos;s missing</h3>
            <div className="flex flex-wrap gap-1">{r.gaps.map((s) => <span key={s} className="chip bg-bad-bg text-bad">{s}</span>)}</div></>}
          <h3 className="mb-1 mt-3 font-semibold">Model answer</h3>
          <p><Inline text={r.model_answer} onLocator={seek} /></p>
        </div>
      )}
    </section>
  );
}
