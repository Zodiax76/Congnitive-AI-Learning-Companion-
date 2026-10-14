"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { ClassicLink } from "@/components/ClassicLink";
import { api } from "@/lib/api";
import { SOURCE_ICON, type LessonSummary } from "@/lib/types";

const STATUS_STYLE: Record<string, string> = {
  ready: "bg-good-bg text-good", failed: "bg-bad-bg text-bad",
};

export default function LibraryPage() {
  const [lessons, setLessons] = useState<LessonSummary[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    const load = () => api<LessonSummary[]>("/api/lessons").then((l) => alive && setLessons(l))
      .catch((e) => alive && setError(e.message));
    load();
    const timer = setInterval(load, 10_000);       // lessons being analysed move on by themselves
    return () => { alive = false; clearInterval(timer); };
  }, []);

  return (
    <section aria-labelledby="library-title">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 id="library-title" className="text-2xl font-semibold">Your library</h1>
          <p className="muted text-sm">Lessons you added or that were shared with you.</p>
        </div>
        <ClassicLink href="/#/library" className="btn">＋ Add study material</ClassicLink>
      </div>
      {error && <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {lessons === null && !error && <p className="muted">Loading…</p>}
      {lessons?.length === 0 && (
        <div className="card text-center muted">No lessons yet. <ClassicLink href="/#/library">Add a YouTube link, a file or the sample lecture</ClassicLink>.</div>
      )}
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {lessons?.map((l) => (
          <li key={l.id}>
            <Link href={`/lesson/${l.id}`} className="card block h-full text-text no-underline transition hover:-translate-y-0.5 hover:no-underline">
              <div className="mb-2 flex items-start justify-between gap-2">
                <span aria-hidden className="text-xl">{SOURCE_ICON[l.source_type] ?? "📄"}</span>
                <span className={`rounded-md px-2 py-0.5 text-xs font-semibold uppercase ${STATUS_STYLE[l.status] ?? "bg-warn-bg text-warn"}`}>{l.status}</span>
              </div>
              <h2 className="mb-1 font-semibold leading-snug">{l.title}</h2>
              {l.status !== "ready" && l.status_detail && <p className="muted text-sm">{l.status_detail}</p>}
              <p className="muted text-sm">
                {[l.difficulty, l.study_minutes ? `~${l.study_minutes} min` : null, l.mine ? null : `shared by ${l.owner}`].filter(Boolean).join(" · ")}
              </p>
              {l.mastery !== null && (
                <div className="mt-3" aria-label={`Mastery ${l.mastery}%`}>
                  <div className="h-1.5 rounded-full bg-surface-2"><div className="h-1.5 rounded-full bg-accent" style={{ width: `${l.mastery}%` }} /></div>
                  <span className="muted text-xs">Mastery {l.mastery}%</span>
                </div>
              )}
              {l.topics.length > 0 && <div className="mt-3 flex flex-wrap gap-1">{l.topics.map((t) => <span key={t} className="chip">{t}</span>)}</div>}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
