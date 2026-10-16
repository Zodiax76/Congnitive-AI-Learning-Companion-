"use client";

import { useRef, useState, type FormEvent, type ReactNode } from "react";

import { api } from "@/lib/api";
import { QTYPE_LABEL } from "@/lib/format";
import { Inline } from "@/lib/markdown";
import type { AttemptResult, Question } from "@/lib/types";

// One question with instant feedback (POST /api/quiz/{id}/attempt), for the Quiz and Adaptive tabs. Typed answers
// (fill in the blank, short answer) are graded on the server. The result takes the focus, since the option that had
// it is disabled once answered, and a screen reader reads it out.

export function QuestionCard({ q, title, onAnswered, after, onLocator }: {
  q: Question; title: ReactNode; onAnswered: (correct: boolean) => void; after?: ReactNode; onLocator?: (loc: string) => void;
}) {
  const [chosen, setChosen] = useState<number | null>(null);
  const [r, setR] = useState<AttemptResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const result = useRef<HTMLDivElement>(null);
  const typed = !q.options.length;

  const attempt = async (body: { chosen: number } | { answer: string }) => {
    setBusy(true);
    setError("");
    try {
      const res = await api<AttemptResult>(`/api/quiz/${q.id}/attempt`, { json: body });
      setR(res);
      onAnswered(res.correct);
      result.current?.focus();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    attempt({ answer: String(new FormData(e.currentTarget).get("a") ?? "") });
  };
  const optClass = (j: number) => !r ? "" : j === r.answer_index ? "border-good bg-good-bg" : j === chosen ? "border-bad bg-bad-bg" : "";

  return (
    <li className="card">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <b>{title}</b>
        <span className="flex flex-wrap gap-1">{[QTYPE_LABEL[q.qtype] ?? q.qtype, q.bloom, q.difficulty].map((c) => <span key={c} className="chip">{c}</span>)}</span>
      </div>
      <p className="mb-3"><Inline text={q.question} onLocator={onLocator} /></p>
      {!typed ? (
        <div className="grid gap-2">
          {q.options.map((o, j) => (
            <button key={j} className={`btn justify-start text-left ${optClass(j)}`} disabled={!!r || busy}
                    onClick={() => { setChosen(j); attempt({ chosen: j }); }}>
              {q.qtype !== "true_false" && `${String.fromCharCode(65 + j)}. `}<Inline text={o} />
              {r && j === r.answer_index && <span className="ml-auto pl-2 text-xs font-semibold">✓ correct answer</span>}
              {r && j === chosen && j !== r.answer_index && <span className="ml-auto pl-2 text-xs font-semibold">✗ your answer</span>}
            </button>
          ))}
        </div>
      ) : (
        <form onSubmit={submit} className={q.qtype === "fill_blank" ? "flex gap-2" : "grid gap-2"}>
          {q.qtype === "fill_blank"
            ? <input name="a" className={`input ${r ? (r.correct ? "border-good" : "border-bad") : ""}`} placeholder="Type the missing term" autoComplete="off" required disabled={!!r} aria-label="Your answer" />
            : <textarea name="a" rows={3} className={`input ${r ? (r.correct ? "border-good" : "border-bad") : ""}`} placeholder="Answer in one or two sentences" required disabled={!!r} aria-label="Your answer" />}
          {!r && <div><button className="btn btn-primary" disabled={busy}>{busy ? "Grading…" : q.qtype === "fill_blank" ? "Check" : "Submit for grading"}</button></div>}
        </form>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-bad">{error}</p>}
      {/* always mounted, so the result is announced as it arrives */}
      <div ref={result} tabIndex={-1} role="status" className={r ? "mt-3 space-y-1 rounded-lg bg-surface-2 p-3 text-sm outline-none" : ""}>
        {r && <>
          <p><b>{r.correct ? "✅ Correct." : "❌ Not quite."}</b>{q.qtype === "short_answer" && ` ${r.score}/100`}</p>
          {r.feedback && <p>{r.feedback}</p>}
          {typed && <p><b>{q.qtype === "fill_blank" ? "Answer" : "Model answer"}:</b> <Inline text={r.answer_text} onLocator={onLocator} /></p>}
          <p className="muted"><Inline text={r.explanation} onLocator={onLocator} /></p>
        </>}
      </div>
      {r && after}
    </li>
  );
}
