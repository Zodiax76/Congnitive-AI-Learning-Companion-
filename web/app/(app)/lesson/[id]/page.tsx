"use client";

import { useLesson } from "@/components/LessonProvider";
import { Meter } from "@/components/People";
import { has } from "@/lib/format";
import { Inline, Markdown } from "@/lib/markdown";

// The lesson at a glance, as the classic tabOverview: the numbers, the summaries, topics and prerequisites, each key
// concept with its importance, where it's explained and the learner's mastery, and the key points.

export default function OverviewPage() {
  const { lesson, seek } = useLesson();
  if (!lesson) return null;
  if (lesson.status !== "ready") {
    return <div className="card"><b>{lesson.status}…</b> <span className="muted">{lesson.status_detail}</span></div>;
  }
  const a = lesson.analysis;
  const mastery = new Map(lesson.concept_mastery.map((m) => [m.term.toLowerCase(), m.mastery]));
  const tiles: [string, string][] = [
    ["Difficulty", a.difficulty ?? lesson.difficulty ?? "–"], ["Study time", lesson.study_minutes ? `~${lesson.study_minutes} min` : "–"],
    ["Key concepts", String(a.concepts.length)], ["Your mastery", lesson.mastery != null ? `${lesson.mastery}%` : "–"],
  ];
  return (
    <div className="space-y-5">
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {tiles.map(([label, value]) => (
          <div key={label} className="rounded-lg bg-surface-2 px-3 py-2"><dt className="muted text-xs">{label}</dt><dd className="text-lg font-semibold">{value}</dd></div>
        ))}
      </dl>
      <div className="grid gap-5 2xl:grid-cols-[2fr_1fr]">
        <div className="space-y-5">
          {a.executive_summary && <div className="card bg-accent-2"><p className="muted mb-1 text-xs uppercase">In brief</p><Markdown text={a.executive_summary} onLocator={seek} /></div>}
          {has(lesson, "summary") ? (
            <section className="card space-y-3">
              {a.summary && <div><h2 className="mb-2 font-semibold">Summary</h2><Markdown text={a.summary} onLocator={seek} /></div>}
              {a.detailed_summary?.length ? (
                <details><summary className="cursor-pointer"><b>Detailed summary</b> <span className="muted text-sm">· {a.detailed_summary.length} concepts explained</span></summary>
                  <div className="mt-2 space-y-2">{a.detailed_summary.map((d) => <p key={d.concept}><b>{d.concept}.</b> <Inline text={d.text} onLocator={seek} /></p>)}</div>
                </details>
              ) : null}
              {a.difficulty_reason && <p className="muted text-sm">{a.difficulty_reason}</p>}
            </section>
          ) : <p className="muted">The summaries aren&apos;t shared with you; see the tabs for what is.</p>}
          {a.topics?.length ? (
            <section className="card"><h2 className="mb-2 font-semibold">Topics</h2>
              <div className="flex flex-wrap gap-1">{a.topics.map((t) => <span key={t} className="chip">{t}</span>)}</div></section>
          ) : null}
          {a.prerequisites?.length ? (
            <section className="card"><h2 className="mb-2 font-semibold">Before you start</h2>
              <ul className="list-disc space-y-1 pl-5">{a.prerequisites.map((p) => <li key={p}>{p}</li>)}</ul></section>
          ) : null}
          {a.key_takeaways?.length ? (
            <section className="card"><h2 className="mb-2 font-semibold">Key takeaways</h2>
              <Markdown text={a.key_takeaways.map((t) => `- ${t}`).join("\n")} onLocator={seek} /></section>
          ) : null}
        </div>
        <section className="card h-fit" aria-labelledby="concepts">
          <h2 id="concepts" className="mb-3 font-semibold">Key concepts</h2>
          <ul className="space-y-3">
            {a.concepts.map((c) => {
              const m = mastery.get(c.term.toLowerCase());
              const importance = Math.max(0, Math.min(5, c.importance ?? 0));
              return (
                <li key={c.term}>
                  <div className="flex items-baseline justify-between gap-2">
                    <b>{c.term}</b>
                    {c.importance != null && <span className="text-xs text-accent" title={`Importance ${importance}/5`}>
                      <span aria-hidden>{"●".repeat(importance)}{"○".repeat(5 - importance)}</span><span className="sr-only">Importance {importance} of 5</span></span>}
                  </div>
                  <p className="muted text-sm"><Inline text={`${c.definition} ${c.loc ?? ""}`} onLocator={seek} /></p>
                  <div className="mt-1.5"><Meter value={m == null ? null : Math.round(m)} /></div>
                </li>
              );
            })}
          </ul>
        </section>
      </div>
      <p className="muted text-sm">{a.sections.length} chapters · {(a.glossary ?? []).length} glossary terms · {(a.relations ?? []).length} concept links —
        see the Chapters, Glossary and Knowledge graph tabs.</p>
    </div>
  );
}
