"use client";

import { useState, type FormEvent } from "react";

import { api } from "@/lib/api";
import { fmtTime } from "@/lib/format";
import type { YouTubePreview } from "@/lib/types";

// Adding study material: a YouTube link (checked first: its details and which captions will be used), an uploaded
// recording, PDF or text, or the sample lecture. The library refreshes once processing has started.

const MODES = [["youtube", "▶️ YouTube URL"], ["upload", "📁 Upload file"], ["sample", "✨ Try a sample lecture"]] as const;
const ACCEPT = ".mp3,.wav,.m4a,.aac,.ogg,.flac,.opus,.wma,.mp4,.mkv,.webm,.mov,.avi,.m4v,.wmv,.wrf,.arf,.pdf,.txt,.md,.srt,.vtt";
// The same advice as ingest.CONVERT_FIRST, given before a recording of hundreds of MB is sent only to be refused.
const CONVERT: Record<string, string> = {
  ".wrf": "This is a Webex Recorder recording (.wrf), which only Webex's own player can read. Open it in Webex Recorder and Player, choose File > Save As > Windows Video File (*.wmv), then upload the .wmv file.",
  ".arf": "This is a Webex network recording (.arf), which only Webex's own player can read. Open it in Webex Network Recording Player, choose File > Convert Format > MP4, then upload the .mp4 file.",
};
// YouTube names auto-generated tracks "English (auto-generated)"; the sentence around it says so already
const langName = (l: string) => l.replace(/\s*\(auto-generated\)$/i, "");

function captionPlan(p: YouTubePreview) {
  const c = p.captions;
  if (c?.chosen) {
    return `✅ ${c.chosen.generated ? "auto-generated" : "human-made"} ${langName(c.chosen.language)} captions${c.chosen.translated_to ? " (translated to English)" : ""} will be used`
      + (c.tracks.length > 1 ? ` · ${c.tracks.length} caption tracks` : "");
  }
  if (c?.checked) return "🎙️ No captions: the audio will be transcribed locally with Whisper";
  return "⚠️ Couldn't reach YouTube to check captions. You can still add the video; the worker will check again";
}

export function AddMaterial({ onAdded }: { onAdded: () => void }) {
  const [mode, setMode] = useState<(typeof MODES)[number][0]>("youtube");
  const [url, setUrl] = useState("");
  const [preview, setPreview] = useState<YouTubePreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");

  const run = async (send: () => Promise<unknown>, after?: () => void) => {
    setBusy(true);
    setNote("");
    try { await send(); setNote("Added — processing has started."); after?.(); onAdded(); }
    catch (e) { setNote((e as Error).message); }
    finally { setBusy(false); }
  };
  const check = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setNote("");
    try { setPreview(await api<YouTubePreview>("/api/lessons/youtube/preview", { json: { url } })); }
    catch (err) { setNote((err as Error).message); }
    finally { setBusy(false); }
  };
  const upload = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget, data = new FormData(form);
    const ext = ((data.get("file") as File | null)?.name.match(/\.[^.]+$/)?.[0] ?? "").toLowerCase();
    if (CONVERT[ext]) { setNote(CONVERT[ext]); return; }
    run(() => api("/api/lessons/upload", { method: "POST", body: data }), () => form.reset());
  };
  const facts = preview && [preview.channel, preview.duration && fmtTime(preview.duration), preview.upload_date,
                            preview.chapters?.length && `${preview.chapters.length} chapters`].filter(Boolean).join(" · ");

  return (
    <div className="card mb-6">
      <h2 className="font-semibold">Add study material</h2>
      <p className="muted mb-3 text-sm">Paste a YouTube lecture, upload a recording or PDF, and the companion extracts the content, analyses it and builds your study kit.</p>
      <div role="tablist" className="mb-3 flex flex-wrap gap-2">
        {MODES.map(([k, l]) => <button key={k} role="tab" aria-selected={mode === k} className={`btn ${mode === k ? "btn-primary" : ""}`}
                                       onClick={() => { setMode(k); setNote(""); }}>{l}</button>)}
      </div>
      {mode === "youtube" && <>
        <form onSubmit={check} className="flex flex-wrap gap-2">
          <input className="input min-w-60 flex-1" placeholder="https://www.youtube.com/watch?v=…" required aria-label="YouTube URL"
                 value={url} onChange={(e) => { setUrl(e.target.value); setPreview(null); }} />
          <button className="btn btn-primary" disabled={busy}>{busy && !preview ? "Checking…" : "Check video"}</button>
        </form>
        <p className="muted mt-2 text-sm">Checks the video and its captions first. Captions are used when they exist; otherwise the audio is downloaded and transcribed locally with Whisper.</p>
        {preview && (
          <div className="mt-3 flex flex-wrap gap-3 rounded-lg bg-surface-2 p-3">
            {/* eslint-disable-next-line @next/next/no-img-element -- a remote YouTube thumbnail: next/image would need its domain configured and an image optimiser */}
            {preview.thumbnail && <img src={preview.thumbnail} alt="" className="w-48 rounded-lg" onError={(e) => e.currentTarget.remove()} />}
            <div className="grid min-w-56 flex-1 gap-1.5 text-sm">
              <b className="text-base">{preview.title}</b>
              <span className="muted">{facts || "Details unavailable: YouTube couldn't be reached"}</span>
              <span>{captionPlan(preview)}</span>
              {(preview.duration ?? 0) > 7200 && <span>⏳ A long video ({Math.floor(preview.duration! / 3600)} h {Math.round((preview.duration! % 3600) / 60)} min): the study kit is
                built part by part, which with the local AI on a CPU can take an hour or more. The lesson shows its progress, and you can keep using the app meanwhile</span>}
              {preview.embeddable === false && <span>ℹ️ Its owner doesn&apos;t allow it to play on other sites, so the lesson links to YouTube to watch it; everything else works as usual</span>}
              <div className="flex gap-2">
                <button className="btn btn-primary" disabled={busy} onClick={() => run(() => api("/api/lessons/youtube", { json: { url } }), () => { setUrl(""); setPreview(null); })}>
                  {busy ? "Working…" : "Add this lecture"}</button>
                <button className="btn" onClick={() => setPreview(null)}>Cancel</button>
              </div>
            </div>
          </div>
        )}
      </>}
      {mode === "upload" && (
        <form onSubmit={upload} className="grid gap-2">
          <div className="flex flex-wrap gap-2">
            <input type="file" name="file" required accept={ACCEPT} aria-label="File" className="input min-w-60 flex-[2]" onChange={() => setNote("")} />
            <input name="title" className="input min-w-44 flex-1" placeholder="Title (optional)" aria-label="Title" />
            <button className="btn btn-primary" disabled={busy}>{busy ? "Working…" : "Upload"}</button>
          </div>
          <p className="muted text-sm">Audio &amp; video (mp3, wav, m4a, mp4, mkv, webm, wmv…) are transcribed locally. PDFs, text and subtitle files (.srt/.vtt) are read directly.
            Max 500 MB. Webex recordings (.wrf/.arf) need converting in Webex&apos;s player first.</p>
        </form>
      )}
      {mode === "sample" && (
        <div className="flex flex-wrap items-center gap-3">
          <p className="flex-1">A 7-minute <b>Introduction to Machine Learning</b> lecture transcript with timestamps. Works fully offline, which makes it a good way to try every feature.</p>
          <button className="btn btn-primary" disabled={busy} onClick={() => run(() => api("/api/lessons/sample", { method: "POST" }))}>{busy ? "Working…" : "Add sample lecture"}</button>
        </div>
      )}
      {note && <p role="status" className="mt-2 text-sm">{note}</p>}
    </div>
  );
}
