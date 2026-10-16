"use client";

import { useEffect, useState } from "react";

import { useLesson } from "@/components/LessonProvider";
import { api } from "@/lib/api";
import { can, has } from "@/lib/format";

// Report & export (GET /api/lessons/{id}/report): every download the share allows, the learner's numbers, and how
// the study kit was generated, so it can be reproduced.

type Report = {
  meta: { length: string };
  learner: { mastery: number | null; quiz_accuracy: number | null; cards_reviewed: number };
  provenance: { engine?: string; model?: string; model_digest?: string; options?: unknown; prompt_version?: string; embedding_model?: string;
                indexed_chunks?: number; generated_at?: number; seconds?: number; input_sha256?: string };
};
const pct = (v: number | null) => (v == null ? "–" : `${v}%`);

export default function ReportPage() {
  const { lesson } = useLesson();
  const [r, setR] = useState<Report | null>(null);
  const [error, setError] = useState("");
  const id = lesson?.id;
  useEffect(() => { if (id) api<Report>(`/api/lessons/${id}/report`).then(setR).catch((e) => setError(e.message)); }, [id]);
  if (!lesson) return null;
  if (error) return <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>;
  if (!r) return <p className="muted">Loading…</p>;

  const L = lesson, p = r.provenance ?? {}, base = `/api/lessons/${L.id}`;
  const timed = L.segments.some((s) => s.start != null);
  const sha = (L as { source_sha256?: string }).source_sha256;
  const rows: [string, string][] = [
    ["Engine", `${p.engine ?? ""} ${p.model ?? ""}`],
    ...(p.model_digest ? [["Model version", p.model_digest.slice(0, 19)] as [string, string]] : []),
    ["Settings", `${JSON.stringify(p.options ?? {})} · prompt ${p.prompt_version ?? ""}`],
    ["Search index", p.embedding_model ? `${p.embedding_model} · ${p.indexed_chunks} passages` : "keyword search (no embedding model)"],
    ["Generated", `${p.generated_at ? new Date(p.generated_at * 1000).toLocaleString() : ""}${p.seconds ? ` in ${p.seconds}s` : ""}`],
    ["Input fingerprint", `${(p.input_sha256 ?? "").slice(0, 16)}…${sha ? ` · file ${sha.slice(0, 16)}…` : ""}`],
  ];
  return (
    <section>
      <div className="mb-4 flex flex-wrap gap-2">
        {!can(L, "download") ? <span className="muted text-sm">Downloads aren&apos;t part of what&apos;s shared with you.</span> : <>
          {has(L, "summary") && <a className="btn btn-primary" href={`${base}/study-guide.pdf`} title="Title, summary, chapters, key concepts, glossary, questions and references">⬇ Study guide (PDF)</a>}
          <a className="btn" href={`${base}/report.pdf`}>⬇ Lecture report (PDF)</a>
          {has(L, "flashcards") && <>
            <a className="btn" href={`${base}/flashcards.apkg`} title="Import into Anki: File → Import">⬇ Anki deck ({L.flashcard_count} cards)</a>
            <a className="btn" href={`${base}/flashcards.txt`} title="The same cards as a tab-separated file">⬇ Cards (.txt)</a></>}
          {has(L, "notes") && <a className="btn" href={`${base}/notes.md`}>⬇ Notes (.md)</a>}
          {timed && has(L, "lecture") && <a className="btn" href={`${base}/transcript.srt`}>⬇ Subtitles (.srt)</a>}
          {has(L, "lecture") && <a className="btn" href={`${base}/transcript.txt`}>⬇ Transcript (.txt)</a>}
        </>}
      </div>
      <dl className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {([["Length", r.meta.length], ["Your mastery", pct(r.learner.mastery)], ["Quiz accuracy", pct(r.learner.quiz_accuracy)],
           ["Cards reviewed", r.learner.cards_reviewed]] as const).map(([k, v]) => (
          <div key={k} className="rounded-lg bg-surface-2 px-3 py-2"><dt className="muted text-xs">{k}</dt><dd className="font-semibold">{v}</dd></div>
        ))}
      </dl>
      <h2 className="mb-2 font-semibold">How this was generated</h2>
      <table className="text-sm"><tbody>
        {rows.map(([k, v]) => <tr key={k}><td className="muted pr-4 align-top">{k}</td><td className="break-all font-mono text-xs">{v}</td></tr>)}
      </tbody></table>
      <p className="muted mt-2 text-sm">Same material + same model version + same settings reproduce the same study kit. Every bracketed reference
        points to where a statement comes from.</p>
    </section>
  );
}
