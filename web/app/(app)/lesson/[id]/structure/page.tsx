"use client";

import { useEffect, useState } from "react";

import { useLesson } from "@/components/LessonProvider";
import { api } from "@/lib/api";
import { fmtTime } from "@/lib/format";

// How the material was divided (GET /api/lessons/{id}/passages): its sections or topics, then the search passages.

type Span = { start?: number | null; end?: number | null; page_start?: number; page_end?: number };
type Section = Span & { title: string; level?: number; words: number; keywords?: string[] };
type Passage = { chunk_id?: string; idx: number; chapter_id?: string; topic?: string; words?: number; text: string;
                 timestamp_start?: number | null; timestamp_end?: number | null; page_number?: number; page_end?: number };
type Passages = { indexed: boolean; passages: Passage[];
                  structure: { segmentation?: string; method?: string; avg_chunk_words?: number; sections?: Section[] } };

const range = (a: number, b?: number | null) => (b != null && b !== a ? `${fmtTime(a)}–${fmtTime(b)}` : fmtTime(a));
const pages = (a: number, b?: number) => (b && b !== a ? `pp. ${a}–${b}` : `p. ${a}`);

export default function StructurePage() {
  const { lesson, seek } = useLesson();
  const [d, setD] = useState<Passages | null>(null);
  const [error, setError] = useState("");
  const id = lesson?.id;
  useEffect(() => { if (id) api<Passages>(`/api/lessons/${id}/passages`).then(setD).catch((e) => setError(e.message)); }, [id]);
  if (!lesson) return null;
  if (error) return <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>;
  if (!d) return <p className="muted">Loading…</p>;

  const st = d.structure ?? {};
  const how = st.segmentation === "heading" ? "by the document's headings" : st.segmentation === "topic"
    ? `into topics where the content changes (${st.method === "embedding" ? "embedding similarity" : "word similarity"})` : "";
  const where = (s: Span) => s.start != null
    ? <button type="button" className="chip" onClick={() => seek(fmtTime(s.start!))}>{range(s.start, s.end)}</button>
    : s.page_start ? <button type="button" className="chip" onClick={() => seek(`p. ${s.page_start}`)}>{pages(s.page_start, s.page_end)}</button> : null;
  return (
    <section>
      <p className="muted mb-3 text-sm">How the material was divided for chapters and search: structural segmentation {how}, then semantic
        segmentation into passages that never cross a section{lesson.source_type === "pdf" && " or a page"}.
        {!d.indexed && <b> Not in the search index yet (no embedding model): this is how it would be divided.</b>}</p>
      <h2 className="mb-2 font-semibold">{st.segmentation === "topic" ? "Topics" : "Sections"}</h2>
      <ul className="mb-5 space-y-2">
        {(st.sections ?? []).map((s, i) => (
          <li key={i} className="rounded-lg border border-border bg-surface px-3 py-2" style={{ marginLeft: Math.max(0, (s.level ?? 1) - 1) * 14 }}>
            <div className="flex flex-wrap items-center justify-between gap-2"><b>{s.title}</b>{where(s)}</div>
            <p className="muted text-sm">{s.words} words{!!s.keywords?.length && ` · ${s.keywords.slice(0, 5).join(", ")}`}</p>
          </li>
        ))}
      </ul>
      <h2 className="mb-2 font-semibold">Search passages <span className="muted text-sm font-normal">{d.passages.length} · about {st.avg_chunk_words ?? "?"} words each</span></h2>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead><tr className="border-b border-border">{["Chunk", "Chapter", "Topic", "Where", "Words", "Text"].map((h) => <th key={h} className="p-1.5">{h}</th>)}</tr></thead>
          <tbody>
            {d.passages.map((p) => (
              <tr key={p.chunk_id ?? p.idx} className="border-b border-border align-top">
                <td className="p-1.5">{p.chunk_id ?? p.idx}</td><td className="p-1.5">{p.chapter_id}</td><td className="p-1.5">{p.topic}</td>
                <td className="whitespace-nowrap p-1.5">{p.timestamp_start != null ? range(p.timestamp_start, p.timestamp_end) : p.page_number ? pages(p.page_number, p.page_end) : ""}</td>
                <td className="p-1.5">{p.words}</td>
                <td className="p-1.5"><details><summary className="cursor-pointer">{p.text.slice(0, 70)}…</summary>{p.text}</details></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
