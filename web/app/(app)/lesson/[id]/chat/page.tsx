"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { useLesson } from "@/components/LessonProvider";
import { api, streamApi } from "@/lib/api";
import { fmtTime } from "@/lib/format";
import { Markdown } from "@/lib/markdown";
import type { ChatReply, ChatTurn, HookRun, Source } from "@/lib/types";

// Chat with a lesson, streamed (POST /api/lessons/{id}/chat/stream): the words arrive as the model writes them,
// Send becomes Stop, and the final event replaces the raw text with the checked answer (citations resolved,
// sources, what the hook pipeline did). Stop closes the connection, which stops the model on the server.

type Shown = ChatTurn & { pending?: string; stopped?: boolean; error?: string; streaming?: boolean };

const MODES = [
  { value: "", label: "Auto" }, { value: "explain", label: "Explain" },
  { value: "socratic", label: "Guide me" }, { value: "quiz", label: "Quiz me" },
];
const INTENT_LABEL: Record<string, string> = { socratic: "Guided", quiz: "Practice questions", review: "Review", refused: "Refused" };

// "Sources: ▶ 12:32–13:40 · ▶ 15:12" for a lecture, "Sources: Page 14 · Page 16" for a document; each seeks the source.
function Sources({ sources, covered, seek }: { sources?: Source[]; covered?: boolean | null; seek: (loc: string) => void }) {
  if (covered === false) return <p className="muted mt-2 text-sm">Not covered by the material: nothing retrieved was close to the question.</p>;
  if (!sources?.length) return null;
  return (
    <p className="mt-2 text-sm"><b>Sources:</b>{" "}
      {sources.map((s, i) => {
        const label = s.timestamp_start != null ? `▶ ${s.span}` : s.span.replace(/^p\. /, "Page ").replace(/^pp\. /, "Pages ");
        const at = s.timestamp_start != null ? fmtTime(s.timestamp_start) : s.page ? `p. ${s.page}` : null;
        return (
          <span key={s.n}>{i > 0 && " · "}
            {at ? <button type="button" className="chip hover:underline" title={s.topic ?? ""} onClick={() => seek(at)}>{label}</button>
                : <span className="chip" title={s.topic ?? ""}>{label}</span>}</span>
        );
      })}
    </p>
  );
}

function Trace({ hooks }: { hooks: HookRun[] }) {
  return (
    <details className="mt-2 text-sm">
      <summary className="muted cursor-pointer">How this answer was made</summary>
      <ol className="mt-1 list-decimal space-y-0.5 pl-6">
        {hooks.map((h, i) => (
          <li key={i}><span className="muted">{h.stage}</span> <b>{h.hook}</b> <span className="muted">{h.ms} ms</span>
            {h.note && <> — {h.note}</>}{h.error && <span className="text-bad"> {h.error}</span>}</li>
        ))}
      </ol>
    </details>
  );
}

function Answer({ turn, lessonId, seek }: { turn: Shown; lessonId: number; seek: (loc: string) => void }) {
  const [confirmed, setConfirmed] = useState<Record<string, string>>({});
  const confirm = async (concept: string) => {
    try {
      const r = await api<{ cards_due: number; concept: string }>(`/api/lessons/${lessonId}/review-concept`, { json: { concept } });
      setConfirmed((c) => ({ ...c, [concept]: `✓ ${r.cards_due} card${r.cards_due === 1 ? "" : "s"} on ${r.concept} due now.` }));
    } catch (e) {
      setConfirmed((c) => ({ ...c, [concept]: (e as Error).message }));
    }
  };
  if (turn.error) return <p role="alert" className="text-bad">{turn.error}</p>;
  if (turn.pending !== undefined && !turn.streaming && !turn.stopped) {
    return <p className="muted" aria-live="polite">{turn.pending}</p>;
  }
  return (
    <>
      <Markdown text={turn.content} className={turn.streaming ? "streaming" : ""} onLocator={seek} />
      {turn.stopped && <p className="muted mt-1 text-sm">⏹ Stopped. This answer wasn&apos;t saved.</p>}
      {!turn.streaming && !turn.stopped && (
        <>
          <Sources sources={turn.sources} covered={turn.covered} seek={seek} />
          {turn.related?.length ? <p className="mt-1 text-sm"><b>Related concepts:</b> {turn.related.map((r) => <span key={r} className="chip mr-1">{r}</span>)}</p> : null}
          {turn.intent && INTENT_LABEL[turn.intent] && <span className="chip mt-2">{INTENT_LABEL[turn.intent]}</span>}
          {turn.flags?.map((f) => <p key={f} className="mt-1 text-sm text-warn">⚠ {f}</p>)}
          {turn.proposed_actions?.filter((a) => a.tool === "schedule_review").map((a) => (
            confirmed[a.args.concept]
              ? <p key={a.args.concept} className="mt-2 text-sm">{confirmed[a.args.concept]}</p>
              : <button key={a.args.concept} className="btn mt-2" onClick={() => confirm(a.args.concept)}>Confirm: review {a.args.concept} now</button>
          ))}
          {turn.hooks?.length ? <Trace hooks={turn.hooks} /> : null}
        </>
      )}
    </>
  );
}

export default function ChatPage() {
  const { lesson, seek } = useLesson();
  const [turns, setTurns] = useState<Shown[]>([]);
  const [mode, setMode] = useState("");
  const [running, setRunning] = useState<AbortController | null>(null);
  const log = useRef<HTMLDivElement>(null);

  const lessonId = lesson?.id;
  const load = useCallback(() => {
    // The history goes before anything already on screen: a question sent while it was loading must not be wiped
    // out by it (and its streamed answer must not land on the wrong message).
    if (lessonId) api<ChatTurn[]>(`/api/lessons/${lessonId}/chat`).then((h) => setTurns((now) => [...h, ...now])).catch(() => {});
  }, [lessonId]);
  useEffect(load, [load]);
  useEffect(() => { log.current?.scrollTo({ top: log.current.scrollHeight }); }, [turns]);

  if (!lesson) return null;

  const update = (patch: Partial<Shown>) =>
    setTurns((all) => [...all.slice(0, -1), { ...all[all.length - 1], ...patch }]);

  const send = async (message: string) => {
    if (running || !message.trim()) return;
    const ctrl = new AbortController();
    setRunning(ctrl);
    setTurns((all) => [...all, { role: "user", content: message }, { role: "assistant", content: "", pending: "Finding the passages…" }]);
    let raw = "";
    try {
      await streamApi(`/api/lessons/${lesson.id}/chat/stream`, { message, mode: mode || null }, (event, data) => {
        const d = data as { stage?: string; text?: string; detail?: string };
        if (event === "status" && d.stage === "generating") update({ pending: "Writing the answer…" });
        else if (event === "token") { raw += d.text ?? ""; update({ content: raw, streaming: true }); }
        else if (event === "final") {
          const r = data as unknown as ChatReply;
          update({ ...r, content: r.reply, streaming: false, pending: undefined });
        } else if (event === "cancelled") update({ content: raw, streaming: false, stopped: true });
        else if (event === "error") update({ error: d.detail, streaming: false });
      }, ctrl.signal);
    } catch (e) {
      if ((e as Error).name === "AbortError") update({ content: raw, streaming: false, stopped: true });
      else update({ error: (e as Error).message, streaming: false });
    } finally {
      setRunning(null);
    }
  };

  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const input = e.currentTarget.elements.namedItem("m") as HTMLInputElement;
    const text = input.value;
    input.value = "";
    send(text);
  };

  const clear = async () => {
    await api(`/api/lessons/${lesson.id}/chat`, { method: "DELETE" });
    setTurns([]);
  };

  const suggestions = ["Summarise this in 5 bullet points",
    ...lesson.analysis.concepts.slice(0, 3).map((c) => `Explain ${c.term} with a simple example`), "Quiz me on this lesson"];

  return (
    <section className="card flex h-[70vh] min-h-[480px] flex-col" aria-label="Chat with the lesson">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="muted text-sm">Answers come from the passages retrieved for your question, and cite them.</p>
        <button className="btn px-2.5 py-1 text-sm" onClick={clear}>Clear</button>
      </div>
      <div ref={log} className="flex-1 space-y-3 overflow-y-auto pr-1" aria-live="polite">
        {turns.length === 0 && (
          <div className="max-w-[85%] rounded-xl bg-accent-2 p-3">Hi! I&apos;ve studied <b>{lesson.title}</b>. Ask me to explain a concept, quiz you, or guide you through something.</div>
        )}
        {turns.map((t, i) => (
          <div key={i} className={t.role === "user" ? "ml-auto max-w-[80%] rounded-xl bg-accent px-3 py-2 text-accent-text" : "max-w-[85%] rounded-xl bg-surface-2 p-3"}>
            {t.role === "user" ? t.content : <Answer turn={t} lessonId={lesson.id} seek={seek} />}
          </div>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        {suggestions.map((s) => <button key={s} className="btn px-2.5 py-1 text-xs" disabled={!!running} onClick={() => send(s)}>{s}</button>)}
      </div>
      <fieldset className="mt-3 flex flex-wrap items-center gap-3 text-sm">
        <legend className="sr-only">How to answer</legend>
        {MODES.map((m) => (
          <label key={m.value} className="flex items-center gap-1.5">
            <input type="radio" name="mode" value={m.value} checked={mode === m.value} onChange={() => setMode(m.value)} /> {m.label}
          </label>
        ))}
        <span className="muted">Guide me asks you questions instead of telling you; Quiz me writes practice questions.</span>
      </fieldset>
      <form onSubmit={submit} className="mt-2 flex gap-2">
        <input name="m" className="input" placeholder="Ask about the lecture…" autoComplete="off" aria-label="Your question" />
        {running
          ? <button type="button" className="btn btn-danger" onClick={(e) => { e.preventDefault(); running.abort(); }}>Stop</button>
          : <button className="btn btn-primary">Send</button>}
      </form>
    </section>
  );
}
