"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { AddMaterial } from "@/components/AddMaterial";
import { api } from "@/lib/api";
import { ENGINE_LABEL, engineClass, sourceLength } from "@/lib/format";
import { useLive } from "@/lib/live";
import { SOURCE_ICON, type LessonSummary } from "@/lib/types";

const STATUS_STYLE: Record<string, string> = {
  ready: "bg-good-bg text-good", failed: "bg-bad-bg text-bad",
};

export default function LibraryPage() {
  const [lessons, setLessons] = useState<LessonSummary[] | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => { api<LessonSummary[]>("/api/lessons").then(setLessons).catch((e) => setError(e.message)); }, []);
  useEffect(load, [load]);
  useLive((e) => e.type === "lesson" && load());
  const working = lessons?.some((l) => !["ready", "failed"].includes(l.status));
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(load, 15_000);       // a fallback if live updates drop
    return () => clearInterval(timer);
  }, [working, load]);

  return (
    <section aria-labelledby="library-title">
      <AddMaterial onAdded={load} />
      <div className="mb-4">
        <h1 id="library-title" className="text-2xl font-semibold">Your library</h1>
        <p className="muted text-sm">Lessons you added or that were shared with you.</p>
      </div>
      {error && <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {lessons === null && !error && <p className="muted">Loading…</p>}
      {lessons?.length === 0 && (
        <div className="card text-center muted">No lessons yet. Add a YouTube link, a file or the sample lecture above.</div>
      )}
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {lessons?.map((l) => (
          <li key={l.id}>
            <Link href={`/lesson/${l.id}`} className="card block h-full text-text no-underline transition hover:-translate-y-0.5 hover:no-underline">
              {/* eslint-disable-next-line @next/next/no-img-element -- a remote YouTube thumbnail: next/image would need its domain configured and an image optimiser */}
              {l.source?.thumbnail && <img src={l.source.thumbnail} alt="" loading="lazy" onError={(e) => { e.currentTarget.style.display = "none"; }}
                                           className="-mx-5 -mt-5 mb-3 block aspect-video w-[calc(100%+2.5rem)] max-w-none rounded-t-xl bg-surface-2 object-cover" />}
              <div className="mb-2 flex items-start justify-between gap-2">
                <span className="text-xl"><span aria-hidden>{SOURCE_ICON[l.source_type] ?? "📄"}</span>
                  {sourceLength(l) && <span className="muted ml-1.5 text-sm">{sourceLength(l)}</span>}</span>
                <span className={`rounded-md px-2 py-0.5 text-xs font-semibold uppercase ${STATUS_STYLE[l.status] ?? "bg-warn-bg text-warn"}`}>{l.status}</span>
              </div>
              <h2 className="mb-1 font-semibold leading-snug">{l.title}</h2>
              {l.status !== "ready" && l.status_detail && <p className="muted text-sm">{l.status_detail}</p>}
              <p className="muted text-sm">
                {[l.difficulty, l.study_minutes ? `~${l.study_minutes} min` : null, l.mine ? null : `shared by ${l.owner}`].filter(Boolean).join(" · ")}
                {l.status === "ready" && l.engine && <> <span className={engineClass(l.engine)}>{ENGINE_LABEL[l.engine] ?? l.engine}</span></>}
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
