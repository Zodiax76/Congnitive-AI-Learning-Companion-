"use client";

import { useState } from "react";

import { useLesson } from "@/components/LessonProvider";
import { Inline } from "@/lib/markdown";

// Every term the material explains, A–Z under letter headings, with a filter.
export default function GlossaryPage() {
  const { lesson, seek } = useLesson();
  const [q, setQ] = useState("");
  if (!lesson) return null;
  const terms = lesson.analysis.glossary ?? [];
  const hits = terms.filter((g) => `${g.term} ${g.definition}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <span className="muted text-sm">{terms.length} terms explained in this material, A–Z.</span>
        <input className="input max-w-56" placeholder="Filter terms…" aria-label="Filter terms" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {!hits.length && <div className="card muted text-center">No matching terms.</div>}
      <dl className="space-y-2">
        {hits.map((g, i) => {
          const letter = g.term[0].toUpperCase();
          return (
            <div key={g.term}>
              {letter !== hits[i - 1]?.term[0].toUpperCase() && <h2 className="mb-1 mt-4 font-semibold">{letter}</h2>}
              <div className="rounded-lg border border-border bg-surface px-3 py-2">
                <dt className="font-semibold capitalize">{g.term}</dt>
                <dd className="text-sm"><Inline text={`${g.definition} ${g.loc ?? ""}`} onLocator={seek} /></dd>
                {(g.first_mention || !!g.related?.length) && (
                  <dd className="muted mt-1 text-sm">
                    {g.first_mention && <>first mentioned <Inline text={g.first_mention} onLocator={seek} /></>}
                    {g.first_mention && !!g.related?.length && " · "}
                    {!!g.related?.length && <>related: {g.related.map((r) => <span key={r} className="chip mr-1">{r}</span>)}</>}
                  </dd>
                )}
              </div>
            </div>
          );
        })}
      </dl>
    </section>
  );
}
