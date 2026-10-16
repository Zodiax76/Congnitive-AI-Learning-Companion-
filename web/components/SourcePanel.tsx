"use client";

import { Fragment, useEffect, useImperativeHandle, useRef, useState, type ReactNode, type Ref } from "react";

import { bytes, fmtTime, plural, safeUrl, timeRange } from "@/lib/format";
import type { Lesson, Segment, SourceMeta } from "@/lib/types";

// The lesson's source beside its tabs: the player (YouTube, audio, video or the PDF) and the transcript, as in the
// classic interface. A locator anywhere on the page ([12:30], [p. 4]) seeks here through LessonProvider.
//
// The YouTube embed reports over postMessage once told someone is listening (YouTube's script isn't loaded: the
// CSP allows scripts from this origin only). That is how the page learns the player failed, or never started, and
// swaps in a card that opens the video on YouTube instead of leaving YouTube's error screen.

export type Seeker = { seek: (loc: string) => void };

const YT_ERRORS: Record<number, string> = {
  2: "the video link is invalid", 5: "this browser can't play it", 100: "it has been removed or made private",
  101: "YouTube won't play it on other sites: its owner doesn't allow it, or it's no longer available",
  150: "YouTube won't play it on other sites: its owner doesn't allow it, or it's no longer available",
  152: "YouTube refused to play it here", 153: "YouTube refused to play it here",
};
const toSeconds = (t: string) => t.split(":").map(Number).reduce((a, b) => a * 60 + b, 0);

function YouTubeCard({ id, reason, at }: { id: string; reason: string; at: number | null }) {
  const watch = `https://www.youtube.com/watch?v=${encodeURIComponent(id)}${at != null ? `&t=${Math.floor(at)}s` : ""}`;
  return (
    <div className="flex flex-wrap gap-3 rounded-lg bg-surface-2 p-3">
      <div className="grid flex-1 gap-1.5">
        <b>The video can&apos;t play inside the app</b>
        <p className="muted text-sm">Because {reason}.</p>
        <div><a className="btn btn-primary" href={watch} target="_blank" rel="noopener noreferrer">
          ▶ Watch on YouTube{at != null && ` from ${fmtTime(at)}`}</a></div>
        <p className="muted text-sm">The transcript, timestamps and study kit work without it; a timestamp sets this button to that moment.</p>
      </div>
    </div>
  );
}

export function SourcePanel({ lesson, ref }: { lesson: Lesson; ref: Ref<Seeker> }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const media = useRef<HTMLMediaElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState<number | null>(null);
  const [active, setActive] = useState<number | null>(null);
  const [ytFailed, setYtFailed] = useState(lesson.source_type === "youtube" && lesson.source_meta?.embeddable === false
    ? "its owner doesn't allow it to be played on other sites" : "");
  const yt = lesson.source_type === "youtube" && lesson.source_ref && !ytFailed;

  useEffect(() => {
    if (!yt) return;
    let heard = false;
    const ping = () => frame.current?.contentWindow?.postMessage(JSON.stringify({ event: "listening", id: "yt-player", channel: "widget" }), "https://www.youtube.com");
    const onMessage = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow) return;
      heard = true;
      try {
        const d = typeof e.data === "string" ? JSON.parse(e.data) : e.data;
        if (d?.event === "onError") setYtFailed(YT_ERRORS[d.info] ?? `YouTube reported error ${d.info}`);
      } catch { /* not YouTube's JSON */ }
    };
    window.addEventListener("message", onMessage);
    const tries = setInterval(() => (heard ? clearInterval(tries) : ping()), 1000);
    const giveUp = setTimeout(() => !heard && setYtFailed(navigator.onLine === false ? "you're offline"
      : "YouTube's player didn't start: YouTube may be blocked on this network or by a browser extension, or the video may no longer be available"), 15000);
    return () => { window.removeEventListener("message", onMessage); clearInterval(tries); clearTimeout(giveUp); };
  }, [yt]);

  const seek = (loc: string) => {
    const p = loc.match(/p\. ?(\d+)/);
    if (p) { setPage(+p[1]); return; }
    const t = loc.match(/\d{1,2}:\d{2}(?::\d{2})?/);
    if (!t) return;
    const s = toSeconds(t[0]);
    if (frame.current && yt) {
      const post = (func: string, args: unknown[] = []) => frame.current?.contentWindow?.postMessage(JSON.stringify({ event: "command", func, args }), "*");
      post("seekTo", [s, true]);
      post("playVideo");
    } else if (media.current) {
      media.current.currentTime = s;
      media.current.play().catch(() => {});
    }
    setActive(s);
  };
  useImperativeHandle(ref, () => ({ seek }));

  // the transcript follows: the last line that starts at or before the moment
  useEffect(() => {
    if (active == null || !box.current) return;
    const lines = [...box.current.querySelectorAll<HTMLElement>("[data-t]")];
    const hit = lines.filter((l) => +l.dataset.t! <= active + 0.5).pop();
    hit?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [active]);

  if (!lesson.items.includes("lecture") && lesson.access !== "owner") {
    return <div className="card muted text-center">The {lesson.source_type === "pdf" ? "document" : "lecture"} itself isn&apos;t shared with you.</div>;
  }
  const src = `/api/lessons/${lesson.id}/media`;
  const segs = lesson.segments;
  const current = active == null ? -1 : segs.reduce((best, s, i) => (s.start != null && s.start <= active + 0.5 ? i : best), -1);
  const at = (s: number, label = fmtTime(s)) => (
    <button type="button" className="mr-2 shrink-0 rounded bg-accent-2 px-1 text-xs text-accent hover:underline"
            onClick={() => seek(fmtTime(s))}>{label}</button>
  );
  const pages = lesson.source_type === "pdf" ? byPage(segs) : [];

  return (
    <div className="card lg:sticky lg:top-16">
      {lesson.source_type === "youtube" && lesson.source_ref && (ytFailed
        ? <YouTubeCard id={lesson.source_ref} reason={ytFailed} at={active} />
        : <>
            {/* YouTube refuses to play without a referrer naming the embedding site (error 153) */}
            <iframe ref={frame} className="aspect-video w-full rounded-lg" referrerPolicy="strict-origin-when-cross-origin" title="Lecture video"
                    src={`https://www.youtube.com/embed/${encodeURIComponent(lesson.source_ref)}?enablejsapi=1&rel=0&origin=${encodeURIComponent(location.origin)}`}
                    allow="autoplay; encrypted-media; picture-in-picture" allowFullScreen />
            <p className="muted mt-1 text-sm"><a href={`https://www.youtube.com/watch?v=${encodeURIComponent(lesson.source_ref)}`} target="_blank" rel="noopener noreferrer">Open on YouTube ↗</a>
              {" "}· the transcript below works even where YouTube is blocked</p>
          </>)}
      {lesson.source_type === "video" && <video ref={media as Ref<HTMLVideoElement>} className="w-full rounded-lg" controls preload="metadata" src={src} />}
      {lesson.source_type === "audio" && <audio ref={media as Ref<HTMLAudioElement>} className="w-full" controls preload="metadata" src={src} />}
      {lesson.source_type === "pdf" && <iframe key={page} className="aspect-[3/4] w-full rounded-lg bg-white" title="PDF" src={page ? `${src}#page=${page}` : src} />}
      <SourceDetails lesson={lesson} onSeek={(s) => seek(fmtTime(s))} />
      <h2 className="mb-1 mt-3 font-semibold">{lesson.source_type === "pdf" ? "Text" : "Transcript"}</h2>
      <p className="muted mb-2 text-sm">
        {lesson.source_type === "pdf" ? `${plural(segs.length, "block")} from ${plural(pages.length, "page")}. A page number opens that page.`
          : "A timestamp anywhere jumps to that point."}
      </p>
      <div ref={box} className="max-h-[50vh] space-y-1 overflow-y-auto pr-1 text-sm">
        {lesson.source_type === "pdf"
          ? pages.map(([p, blocks]) => {
              const ocr = blocks.filter((s) => s.method === "ocr");
              const conf = ocr.length ? Math.round((ocr.reduce((a, s) => a + (s.confidence ?? 0), 0) / ocr.length) * 100) : 0;
              const label = blocks.find((s) => s.page_label)?.page_label;
              return (
                <div key={p ?? "none"} className="border-t border-border px-1.5 pb-0.5 pt-1.5">
                  <div className="mb-1 flex flex-wrap items-center gap-2">
                    {p != null && <button type="button" className="rounded bg-accent-2 px-1 text-xs text-accent hover:underline" onClick={() => setPage(p)}>p. {p}</button>}
                    {label && label !== String(p) && <span className="muted text-xs">printed page {label}</span>}
                    {ocr.length > 0 && <span className="rounded-md bg-warn-bg px-1.5 py-0.5 text-xs font-semibold text-warn"
                                             title="This page is a scanned image; its text was read with OCR">OCR {conf}%</span>}
                  </div>
                  {blocks.map((s, i) => <Block key={i} s={s} />)}
                </div>
              );
            })
          : lectureLines(lesson, current, at)}
      </div>
    </div>
  );
}

// The document's blocks grouped by page, in reading order.
function byPage(segs: Segment[]): [number | undefined, Segment[]][] {
  const pages = new Map<number | undefined, Segment[]>();
  for (const s of segs) pages.set(s.page, [...(pages.get(s.page) ?? []), s]);
  return [...pages];
}

// One PDF block as what it is: a heading, list, table, figure or reference, not just a paragraph.
function Block({ s }: { s: Segment }) {
  switch (s.kind) {
    case "heading": {
      const lvl = Math.min(s.level || 1, 3);
      return <p className={`mb-1 mt-2 font-bold ${lvl === 1 ? "text-base" : lvl === 2 ? "text-[0.97rem]" : "text-muted"}`}>{s.text}</p>;
    }
    case "list": {
      const List = s.ordered ? "ol" : "ul";
      return <List className={`mb-2 pl-5 ${s.ordered ? "list-decimal" : "list-disc"}`}>{(s.items ?? [s.text]).map((it, i) => <li key={i}>{it}</li>)}</List>;
    }
    case "table": {
      const cell = "border border-border px-2 py-1 text-left align-top";
      return (
        <div className="mb-2.5 mt-1 overflow-x-auto">
          <table className="w-full border-collapse text-xs">
            <tbody>{(s.rows ?? []).map((r, i) => (
              <tr key={i}>{r.map((c, j) => (i ? <td key={j} className={cell}>{c ?? ""}</td> : <th key={j} className={`${cell} bg-surface-2`}>{c ?? ""}</th>))}</tr>
            ))}</tbody>
          </table>
          {s.caption && <p className="muted text-xs">{s.caption}</p>}
        </div>
      );
    }
    case "figure":
      return <p className="mb-2.5 mt-1 rounded-lg border border-dashed border-border px-2.5 py-2"><span aria-hidden>🖼</span> {s.caption || <span className="muted">Figure without a caption</span>}</p>;
    case "reference": return <p className="muted mb-1.5 pl-[1.2em] -indent-[1.2em] text-xs">{s.text}</p>;
    default: return <p className="mb-2">{s.text}</p>;
  }
}

// A lecture's lines: the topics found in the content head their part of the transcript, and a speaker change shows
// the speaker's name, or "another speaker" where the captions mark a change without naming anyone.
function lectureLines(lesson: Lesson, current: number, at: (s: number, label?: string) => ReactNode): ReactNode[] {
  const segs = lesson.segments;
  const topics = (lesson.structure?.segmentation === "topic" ? lesson.structure.sections ?? [] : []).filter((t) => t.start != null);
  const out: ReactNode[] = [];
  let t = 0, speaker: string | null = null, turn = 0;
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    while (t < topics.length && s.start != null && s.start >= topics[t].start! - 0.01) {
      const topic = topics[t++];
      out.push(<p key={`topic${t}`} className="mt-3 rounded-r-md border-l-[3px] border-accent bg-accent-2 px-1.5 py-1 font-semibold">
        {at(topic.start!, timeRange(topic.start!, topic.end))}{topic.title}</p>);
    }
    if (s.speaker && s.speaker !== speaker) out.push(<p key={`speaker${i}`} className="mt-2 text-xs font-semibold">{s.speaker}</p>);
    else if (!s.speaker && (s.turn ?? 0) !== turn) out.push(<p key={`speaker${i}`} className="muted mt-2 text-xs">— another speaker —</p>);
    speaker = s.speaker || null;
    turn = s.turn ?? 0;
    out.push(
      <p key={i} data-t={s.start ?? undefined} className={`flex rounded px-1 ${i === current ? "bg-accent-2" : ""}`}>
        {s.start != null && at(s.start)}<span>{s.text}</span>
      </p>,
    );
  }
  return out;
}

const langName = (l: string) => l.replace(/\s*\(auto-generated\)$/i, "");

function transcriptSource(m: SourceMeta): string {
  if (m.transcript_source === "captions" && m.captions?.chosen) {
    const c = m.captions.chosen;
    return `${c.generated ? "Auto-generated" : "Human-made"} ${langName(c.language)} captions${c.translated_to ? ", translated to English" : ""}`;
  }
  if (m.transcript_source === "whisper") {
    const t = m.transcription ?? {};
    return `Transcribed locally with Whisper (${t.model || t.engine || ""})`
      + (t.language ? ` · language ${t.language}${t.language_probability ? ` (${Math.round(t.language_probability * 100)}%)` : ""}` : "");
  }
  return m.transcript_source ?? "";
}

function speakerInfo(sp: SourceMeta["speech"]): ReactNode {
  if (!sp) return null;
  if (sp.speakers?.length) return sp.speakers.join(", ");
  if (sp.speaker_turns) return `${sp.speaker_turns} speaker changes marked in the captions (no names)`;
  return sp.speaker_source ? <span className="muted">{sp.speaker_source}</span> : null;
}

/** What was learnt about the source while ingesting it: the channel, captions or Whisper used, speakers, chapters,
 *  the file's format, the PDF's text layer, OCR and structure. Open while the lesson is still being processed. */
export function SourceDetails({ lesson, open = false, onSeek, className = "mt-3 text-sm" }:
                              { lesson: Lesson; open?: boolean; onSeek?: (s: number) => void; className?: string }) {
  const m = lesson.source_meta ?? {};
  if (!Object.keys(m).length || lesson.source_type === "sample") return null;
  const rows: [string, ReactNode][] = [];
  const add = (label: string, value: ReactNode) => { if (value) rows.push([label, value]); };
  const link = (u: string, text: string) => <a href={u} target="_blank" rel="noopener noreferrer">{text}</a>;
  if (lesson.source_type === "youtube") {
    const ch = safeUrl(m.channel_url), url = safeUrl(m.url);
    add("Channel", m.channel && (ch ? link(ch, m.channel) : m.channel));
    add("Published", m.upload_date);
    add("Length", m.duration && fmtTime(m.duration));
    add("Transcript", transcriptSource(m));
    add("Speakers", speakerInfo(m.speech));
    add("Chapters", !!m.chapters?.length && m.chapters.map((c, i) => (
      <div key={i}>{onSeek
        ? <button type="button" className="rounded bg-accent-2 px-1 text-xs text-accent hover:underline" onClick={() => onSeek(+c.start || 0)}>{fmtTime(+c.start || 0)}</button>
        : fmtTime(+c.start || 0)} {c.title}</div>
    )));
    add("Source", url && link(url, url));
    add("Description", m.description && (
      <details><summary className="cursor-pointer">Show</summary><div className="muted mt-1.5 max-h-56 overflow-y-auto whitespace-pre-wrap">{m.description}</div></details>
    ));
  } else if (lesson.source_type === "audio" || lesson.source_type === "video") {
    add("File", m.filename);
    add("Format", m.container_long);
    add("Length", m.duration && fmtTime(m.duration));
    add("Video", m.video && `${m.video.codec} · ${m.video.width}×${m.video.height}${m.video.fps ? ` · ${m.video.fps} fps` : ""}`);
    add("Audio", m.audio && `${m.audio.codec} · ${m.audio.sample_rate} Hz · ${m.audio.channels === 1 ? "mono" : m.audio.channels === 2 ? "stereo" : `${m.audio.channels} channels`}`);
    add("Size", m.size_bytes && bytes(m.size_bytes));
    add("Transcript", transcriptSource(m));
    add("Speakers", speakerInfo(m.speech));
  } else if (lesson.source_type === "pdf") {
    add("File", m.filename);
    add("Title", m.title);
    add("Author", m.author);
    add("Pages", m.pages);
    const ocr = m.ocr_pages ?? [];
    add("Text", m.text_pages !== undefined && `${plural(m.text_pages, "page")} with a text layer` +
      (ocr.length ? `, ${plural(ocr.length, "scanned page")} read with OCR (${Math.round((m.ocr_confidence || 0) * 100)}% confidence)` : ""));
    const blocks = m.structure?.blocks ?? {};
    add("Structure", ["heading", "paragraph", "list", "table", "figure", "reference"].filter((k) => blocks[k]).map((k) => plural(blocks[k], k)).join(" · "));
    add("Removed", m.structure?.running_headers_removed?.length && `running header “${m.structure.running_headers_removed[0]}” and page numbers`);
    add("Size", m.size_bytes && bytes(m.size_bytes));
  } else {
    add("File", m.filename);
    add("Words", m.words);
  }
  if (!rows.length) return null;
  return (
    <details className={className} open={open}>
      <summary className="muted cursor-pointer font-semibold">Source details</summary>
      <dl className="mt-2.5 grid grid-cols-[max-content_1fr] gap-x-3.5 gap-y-1">
        {rows.map(([k, v]) => <Fragment key={k}><dt className="muted">{k}</dt><dd className="min-w-0 [overflow-wrap:anywhere]">{v}</dd></Fragment>)}
      </dl>
    </details>
  );
}
