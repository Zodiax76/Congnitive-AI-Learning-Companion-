"use client";

import Link from "next/link";

import { useLesson } from "@/components/LessonProvider";
import { plural } from "@/lib/format";
import { Inline } from "@/lib/markdown";

// The chapters found where the material changes topic, each with its span, points, concepts and practice.
export default function ChaptersPage() {
  const { lesson, seek } = useLesson();
  if (!lesson) return null;
  return (
    <section>
      <p className="muted mb-3 text-sm">Chapters follow where the material changes topic{lesson.structure?.segmentation === "heading" && " (its own headings)"}.
        Each links to its part of the {lesson.source_type === "pdf" ? "document" : "lecture"}, its concepts, and the practice that tests it.</p>
      <ol className="space-y-3">
        {lesson.analysis.sections.map((c, i) => (
          <li key={c.id ?? i} className="card">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <b>{i + 1}. {c.title}</b>
              <span className="text-sm"><Inline text={c.loc ?? ""} onLocator={seek} />{c.end_loc && c.end_loc !== c.loc && <> – <Inline text={c.end_loc} onLocator={seek} /></>}</span>
            </div>
            {c.summary && <p className="my-1 text-sm"><Inline text={c.summary} onLocator={seek} /></p>}
            <ul className="list-disc pl-5 text-sm">{c.points.map((p, j) => <li key={j}><Inline text={p} onLocator={seek} /></li>)}</ul>
            {!!c.concepts?.length && <div className="mt-2 flex flex-wrap gap-1">{c.concepts.map((t) => <span key={t} className="chip">{t}</span>)}</div>}
            {c.id && (!!c.question_count || !!c.card_count) && (
              <div className="mt-2 flex gap-2">
                {!!c.question_count && <Link className="btn" href={`/lesson/${lesson.id}/quiz?chapter=${encodeURIComponent(c.id)}`}>✍️ {plural(c.question_count, "question")}</Link>}
                {!!c.card_count && <Link className="btn" href={`/lesson/${lesson.id}/cards?chapter=${encodeURIComponent(c.id)}`}>🃏 {plural(c.card_count, "flashcard")}</Link>}
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}
