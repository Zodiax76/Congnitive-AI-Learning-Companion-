"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { useLesson } from "@/components/LessonProvider";
import { QuestionCard } from "@/components/QuestionCard";
import { QTYPE_LABEL } from "@/lib/format";

// The lesson's quiz, with instant feedback (POST /api/quiz/{id}/attempt); every answer feeds the mastery score.
// Typed answers (fill in the blank, short answer) are graded on the server, as in the classic interface.

const DIFF_ORDER = ["easy", "medium", "hard", "expert"];
const cap = (s: string) => s[0].toUpperCase() + s.slice(1);

export default function QuizPage() {
  const { lesson, seek } = useLesson();
  const [f, setF] = useState({ type: "", difficulty: "", chapter: useSearchParams().get("chapter") ?? "" });
  const [round, setRound] = useState(0);
  const [score, setScore] = useState({ right: 0, answered: 0 });
  if (!lesson) return null;
  if (!lesson.quiz.length) return <div className="card muted text-center">No quiz questions could be generated for this material.</div>;

  const qs = lesson.quiz.filter((q) => (!f.type || q.qtype === f.type) && (!f.difficulty || q.difficulty === f.difficulty) && (!f.chapter || q.chapter_id === f.chapter));
  const chapters = lesson.analysis.sections.filter((c) => c.id);
  const restart = (next = f) => { setF(next); setScore({ right: 0, answered: 0 }); setRound((r) => r + 1); };
  const done = score.answered === qs.length && qs.length > 0;

  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <select className="input w-auto" aria-label="Question type" value={f.type} onChange={(e) => restart({ ...f, type: e.target.value })}>
          <option value="">All question types</option>
          {Object.keys(QTYPE_LABEL).filter((t) => lesson.quiz.some((q) => q.qtype === t)).map((t) => <option key={t} value={t}>{QTYPE_LABEL[t]}</option>)}
        </select>
        <select className="input w-auto" aria-label="Difficulty" value={f.difficulty} onChange={(e) => restart({ ...f, difficulty: e.target.value })}>
          <option value="">Any difficulty</option>
          {DIFF_ORDER.filter((d) => lesson.quiz.some((q) => q.difficulty === d)).map((d) => <option key={d} value={d}>{cap(d)}</option>)}
        </select>
        {chapters.length > 1 && (
          <select className="input w-auto" aria-label="Chapter" value={f.chapter} onChange={(e) => restart({ ...f, chapter: e.target.value })}>
            <option value="">All chapters</option>
            {chapters.map((c, i) => <option key={c.id} value={c.id}>{i + 1}. {c.title}</option>)}
          </select>
        )}
        <b className="ml-auto" aria-live="polite">{score.right} / {qs.length}</b>
      </div>
      <p className="muted mb-3 text-sm">Instant feedback; results feed your mastery score.</p>
      {done && <p role="status" className="card mb-3 bg-accent-2">Quiz complete: {score.right}/{qs.length} ({Math.round((100 * score.right) / qs.length)}%)</p>}
      {qs.length ? (
        <ol key={round} className="space-y-3">
          {qs.map((q, i) => <QuestionCard key={q.id} q={q} title={`Q${i + 1}.`} onLocator={seek}
            onAnswered={(ok) => setScore((s) => ({ right: s.right + (ok ? 1 : 0), answered: s.answered + 1 }))} />)}
        </ol>
      ) : <div className="card muted text-center">No questions match these filters.</div>}
      <button className="btn mt-4" onClick={() => restart()}>↺ Retake</button>
    </section>
  );
}
