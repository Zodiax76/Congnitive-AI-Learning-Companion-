"use client";

import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";

import { fmtTime, plural } from "@/lib/format";
import type { Lesson } from "@/lib/types";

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
  const at = (s: number) => (
    <button type="button" className="mr-2 shrink-0 rounded bg-accent-2 px-1 text-xs text-accent hover:underline"
            onClick={() => seek(fmtTime(s))}>{fmtTime(s)}</button>
  );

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
      <h2 className="mb-1 mt-3 font-semibold">{lesson.source_type === "pdf" ? "Text" : "Transcript"}</h2>
      <p className="muted mb-2 text-sm">
        {lesson.source_type === "pdf" ? `${plural(segs.length, "block")}. A page number opens that page.` : "A timestamp anywhere jumps to that point."}
      </p>
      <div ref={box} className="max-h-[50vh] space-y-1 overflow-y-auto pr-1 text-sm">
        {segs.map((s, i) => {
          const newPage = s.page != null && s.page !== segs[i - 1]?.page;
          const newSpeaker = s.speaker && s.speaker !== segs[i - 1]?.speaker;
          return (
            <div key={i}>
              {newPage && <button type="button" className="mt-2 rounded bg-accent-2 px-1 text-xs text-accent hover:underline"
                                  onClick={() => setPage(s.page!)}>p. {s.page}{s.method === "ocr" && " · OCR"}</button>}
              {newSpeaker && <p className="mt-2 text-xs font-semibold">{s.speaker}</p>}
              <p data-t={s.start ?? undefined} className={`flex rounded px-1 ${i === current ? "bg-accent-2" : ""} ${s.kind === "heading" ? "font-semibold" : ""}`}>
                {s.start != null && at(s.start)}<span>{s.text}</span>
              </p>
            </div>
          );
        })}
      </div>
    </div>
  );
}
