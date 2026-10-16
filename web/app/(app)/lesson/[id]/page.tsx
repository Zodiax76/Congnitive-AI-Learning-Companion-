"use client";

import { useLesson } from "@/components/LessonProvider";
import { Markdown } from "@/lib/markdown";

export default function OverviewPage() {
  const { lesson, seek } = useLesson();
  if (!lesson) return null;
  if (lesson.status !== "ready") {
    return <div className="card"><b>{lesson.status}…</b> <span className="muted">{lesson.status_detail}</span></div>;
  }
  const a = lesson.analysis;
  const mastery = new Map(lesson.concept_mastery.map((m) => [m.term.toLowerCase(), m.mastery]));
  return (
    <div className="grid gap-5 2xl:grid-cols-[2fr_1fr]">
      <div className="space-y-5">
        {a.executive_summary && <div className="card bg-accent-2"><p className="muted mb-1 text-xs uppercase">In brief</p><Markdown text={a.executive_summary} onLocator={seek} /></div>}
        {a.summary && <section className="card"><h2 className="mb-2 font-semibold">Summary</h2><Markdown text={a.summary} onLocator={seek} /></section>}
        {a.key_takeaways?.length ? (
          <section className="card"><h2 className="mb-2 font-semibold">Key takeaways</h2>
            <Markdown text={a.key_takeaways.map((t) => `- ${t}`).join("\n")} /></section>
        ) : null}
      </div>
      <section className="card h-fit" aria-labelledby="concepts">
        <h2 id="concepts" className="mb-3 font-semibold">Key concepts</h2>
        <ul className="space-y-3">
          {a.concepts.map((c) => {
            const m = mastery.get(c.term.toLowerCase());
            return (
              <li key={c.term}>
                <div className="flex items-baseline justify-between gap-2">
                  <b>{c.term}</b>
                  <span className="muted text-xs">{m == null ? "not practised" : `${Math.round(m)}%`}</span>
                </div>
                <p className="muted text-sm">{c.definition}</p>
              </li>
            );
          })}
        </ul>
      </section>
    </div>
  );
}
