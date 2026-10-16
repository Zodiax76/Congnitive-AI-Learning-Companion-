"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { useMe, useRefreshBadges } from "@/components/AppShell";
import { Avatar } from "@/components/People";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { Inline } from "@/lib/markdown";
import type { Lesson, LessonSummary } from "@/lib/types";

// Private messages with connections (/messages, /messages/{peer}). A message can point at a lesson, a moment or
// page and a concept (a reference card); if the other person can't open that lesson yet, the sender is offered to
// share it and the receiver to ask for it. New messages arrive over the live socket, with a 30 s poll as backup.

type Convo = { peer_id: number; display_name: string; last_body?: string; unread: number };
type Ref = { lesson_id: number; title: string; loc?: string; kind?: string; concept?: string; available?: boolean; peer_can_open?: boolean };
type Msg = { id: number; sender_id: number; body: string; created_at: number; ref?: Ref | null };
type Peer = { id: number; display_name: string; username: string };
type Thread = { peer: Peer; messages: Msg[]; can_send: boolean };

function RefCard({ r, mine, peer, onShare, onAsk }: { r: Ref; mine: boolean; peer: Peer; onShare: () => void; onAsk: () => void }) {
  const bare = (r.loc ?? "").replace(/^\[|\]$/g, "");
  // the lesson opens at the moment or page (LessonProvider reads ?t= / ?page=)
  const at = r.kind === "timestamp" && bare ? `?t=${bare.split(":").map(Number).reduce((a, b) => a * 60 + b, 0)}`
    : r.kind === "page" && bare.replace(/\D/g, "") ? `?page=${bare.replace(/\D/g, "")}` : "";
  return (
    <div className="mt-1 rounded-lg border border-border bg-surface p-2 text-sm text-text">
      <div>📎 <b>Lecture:</b> {r.title}</div>
      {bare && <div>{r.kind === "page" ? "Page" : "Timestamp"}: {bare}</div>}
      {r.concept && <div>Concept: {r.concept}</div>}
      {r.available ? <Link href={`/lesson/${r.lesson_id}${at}`}>Open in the lesson →</Link> : <>
        <div className="muted">Not shared with you yet.</div>
        {!mine && <button className="btn mt-1 px-2 py-1" onClick={onAsk}>Ask {peer.display_name} to share it</button>}</>}
      {mine && r.peer_can_open === false && (
        <div className="mt-1 text-warn">{peer.display_name} can&apos;t open this lesson yet.{" "}
          <button className="btn px-2 py-1" onClick={onShare}>Share it with {peer.display_name}</button></div>
      )}
    </div>
  );
}

function Conversation({ peerId, onRead }: { peerId: number; onRead: () => void }) {
  const me = useMe();
  const [t, setT] = useState<Thread | null>(null);
  const [note, setNote] = useState("");
  const [text, setText] = useState("");
  const [picking, setPicking] = useState(false);
  const [lessons, setLessons] = useState<LessonSummary[]>([]);
  const [concepts, setConcepts] = useState<string[]>([]);
  const [ref, setRef] = useState({ lesson: "", loc: "", concept: "" });
  const [fetched, setPreview] = useState<{ text: string; peerCanOpen: boolean } | null>(null);
  const [alsoShare, setAlsoShare] = useState(true);
  const log = useRef<HTMLDivElement>(null);

  const load = useCallback(() => {
    api<Thread>(`/api/messages/${peerId}`).then((th) => { setT(th); onRead(); }).catch((e) => setNote(e.message));
  }, [peerId, onRead]);
  useEffect(load, [load]);
  useEffect(() => { const timer = setInterval(load, 30000); return () => clearInterval(timer); }, [load]);
  useLive((e) => e.type === "dm" && e.from === peerId && load());
  useEffect(() => { log.current?.scrollTo(0, log.current.scrollHeight); }, [t?.messages.length]);

  // what the reference will say, and whether the other person can open the lesson
  useEffect(() => {
    if (!picking || !ref.lesson) return;
    const q = new URLSearchParams({ lesson_id: ref.lesson, loc: ref.loc, concept: ref.concept, text, peer_id: String(peerId) });
    api<Ref & { loc?: string }>(`/api/messages/reference?${q}`)
      .then((r) => setPreview({ text: `📎 ${r.title}${r.concept ? ` · ${r.concept}` : ""}${r.loc ? ` · ${r.loc}` : ""}`, peerCanOpen: r.peer_can_open !== false }))
      .catch((e) => setPreview({ text: e.message, peerCanOpen: true }));
    // text is left out on purpose: the preview follows the reference, not each keystroke
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picking, ref, peerId]);

  const preview = picking && ref.lesson ? fetched : null;
  const togglePicker = async () => {
    setPicking((p) => !p);
    try { if (!lessons.length) setLessons((await api<LessonSummary[]>("/api/lessons")).filter((l) => l.status === "ready")); }
    catch (err) { setNote((err as Error).message); }
  };
  const pickLesson = async (lesson: string) => {
    setRef({ lesson, loc: ref.loc, concept: "" });
    try { setConcepts(lesson ? (await api<Lesson>(`/api/lessons/${lesson}`)).analysis.concepts.map((c) => c.term) : []); }
    catch (err) { setConcepts([]); setNote((err as Error).message); }
  };
  const shareLesson = (lessonId: number) => api(`/api/lessons/${lessonId}/share`, { json: { user_id: peerId, permission: "view" } });
  const run = (fn: () => Promise<unknown>, done: string) => fn().then(() => { setNote(done); load(); }).catch((e) => setNote(e.message));

  const send = async (e: FormEvent) => {
    e.preventDefault();
    const r = picking && ref.lesson ? { lesson_id: +ref.lesson, loc: ref.loc.trim(), concept: ref.concept } : null;
    if (!text.trim() && !r) return;
    try {
      if (r && preview && !preview.peerCanOpen && alsoShare) await shareLesson(r.lesson_id);   // share, then point at it
      await api(`/api/messages/${peerId}`, { json: { content: text.trim(), ref: r } });
      setText(""); setPicking(false); setRef({ lesson: "", loc: "", concept: "" }); setNote("");
      load();
    } catch (err) { setNote((err as Error).message); }
  };

  if (!t) return <p className="muted">{note || "Loading…"}</p>;
  const peer = t.peer;
  return (
    <div className="flex h-full flex-col">
      <h2 className="mb-2 font-semibold">💬 {peer.display_name} <span className="muted text-sm font-normal">@{peer.username}</span></h2>
      <div ref={log} className="mb-3 max-h-[55vh] min-h-48 flex-1 space-y-2 overflow-y-auto" aria-live="polite">
        {!t.messages.length && <p className="muted py-6 text-center text-sm">No messages yet. Say hello 👋</p>}
        {t.messages.map((m) => {
          const mine = m.sender_id === me?.id;
          return (
            <div key={m.id} className={`max-w-[85%] rounded-xl px-3 py-2 ${mine ? "ml-auto bg-accent text-accent-text" : "bg-surface-2"}`}>
              <div className="text-xs opacity-75">{new Date(m.created_at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</div>
              <Inline text={m.body} />
              {m.ref && <RefCard r={m.ref} mine={mine} peer={peer}
                onShare={() => run(() => shareLesson(m.ref!.lesson_id), `Shared with ${peer.display_name}.`)}
                onAsk={() => run(() => api(`/api/messages/${peerId}`, { json: { content: `Could you share “${m.ref!.title}” with me? I can't open it yet.` } }), "Asked.")} />}
            </div>
          );
        })}
      </div>
      {note && <p role="status" className="muted mb-2 text-sm">{note}</p>}
      {!t.can_send ? <p className="muted text-sm">You&apos;re no longer connected with {peer.display_name}, so you can&apos;t send new messages.</p> : <>
        {picking && (
          <div className="mb-2 grid gap-2 rounded-lg bg-surface-2 p-2 text-sm">
            <div className="flex flex-wrap gap-2">
              <select className="input w-auto" aria-label="Lesson" value={ref.lesson} onChange={(e) => pickLesson(e.target.value)}>
                <option value="">Choose a lesson…</option>{lessons.map((l) => <option key={l.id} value={l.id}>{l.title}</option>)}</select>
              <input className="input w-32" aria-label="Time or page" placeholder="18:42 or p. 14" maxLength={20} value={ref.loc}
                     onChange={(e) => setRef({ ...ref, loc: e.target.value })} />
              <select className="input w-auto" aria-label="Concept" value={ref.concept} onChange={(e) => setRef({ ...ref, concept: e.target.value })}>
                <option value="">Any concept</option>{concepts.map((c, i) => <option key={c} value={c}>{i + 1}. {c}</option>)}</select>
              <button type="button" className="btn" title="Remove the reference" onClick={() => { setPicking(false); setRef({ lesson: "", loc: "", concept: "" }); }}>✕</button>
            </div>
            <p className="muted">Point at a lesson: <b>Lesson</b> is required; a <b>time</b> (1:23) or <b>page</b> (p. 4) and a <b>concept</b> are optional.
              {" "}{peer.display_name} gets a card that opens the lesson there.</p>
            {preview && <span>{preview.text}</span>}
            {preview && !preview.peerCanOpen && (
              <label className="flex items-center gap-2"><input type="checkbox" checked={alsoShare} onChange={(e) => setAlsoShare(e.target.checked)} />
                Also share this lesson with {peer.display_name} (they can&apos;t open it yet)</label>
            )}
          </div>
        )}
        <form onSubmit={send} className="flex gap-2">
          <button type="button" className="btn" title="Attach a lesson reference" aria-label="Attach a lesson reference" onClick={togglePicker}>📎</button>
          <input className="input flex-1" placeholder="Write a private message…" autoComplete="off" aria-label="Message" value={text} onChange={(e) => setText(e.target.value)} />
          <button className="btn btn-primary">Send</button>
        </form>
      </>}
    </div>
  );
}

export default function MessagesPage() {
  const { peer } = useParams<{ peer?: string[] }>();
  const peerId = peer?.[0] ? +peer[0] : null;
  const [d, setD] = useState<{ convos: Convo[]; others: Peer[] } | null>(null);
  const [error, setError] = useState("");
  const refreshBadges = useRefreshBadges();
  const load = useCallback(() => {
    Promise.all([api<Convo[]>("/api/messages"), api<{ connected: Peer[] }>("/api/connections")]).then(([convos, conns]) => {
      const known = new Set(convos.map((c) => c.peer_id));
      setD({ convos, others: conns.connected.filter((c) => !known.has(c.id)) });
      setError("");
    }).catch((e) => setError(e.message));
  }, []);
  useEffect(load, [load]);
  // the thread's GET marks its messages read: refresh the list and the header's badge once it has
  const onRead = useCallback(() => { load(); refreshBadges(); }, [load, refreshBadges]);
  useLive((e) => e.type === "dm" && load());
  const row = (id: number, name: string, sub: string, unread = 0) => (
    <li key={id}><Link href={`/messages/${id}`} aria-current={id === peerId ? "page" : undefined}
        className={`flex items-center justify-between gap-2 rounded-lg px-2 py-2 text-text hover:bg-surface-2 hover:no-underline ${id === peerId ? "bg-accent-2" : ""}`}>
      <span className="flex min-w-0 items-center gap-3"><Avatar name={name} /><span className="min-w-0"><b>{name}</b><span className="muted block truncate text-sm">{sub}</span></span></span>
      {!!unread && <span className="rounded-full bg-accent px-2 text-xs text-accent-text">{unread}</span>}</Link></li>
  );

  return (
    <section className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
      <div className="card h-fit">
        <h1 className="text-xl font-semibold">Messages</h1>
        <p className="muted mb-2 text-sm">Private conversations with your connections.</p>
        {error ? <p role="alert" className="mb-2 rounded-lg bg-bad-bg px-3 py-2 text-sm text-bad">{error}</p> : !d && <p className="muted text-sm">Loading…</p>}
        {d && <ul>{d.convos.map((c) => row(c.peer_id, c.display_name, (c.last_body ?? "").slice(0, 60), c.peer_id === peerId ? 0 : c.unread))}</ul>}
        {!!d?.others.length && <><h2 className="mb-1 mt-3 text-sm font-semibold">Start a conversation</h2><ul>{d.others.map((c) => row(c.id, c.display_name, `@${c.username}`))}</ul></>}
        {d && !d.convos.length && !d.others.length && <p className="muted text-sm">Connect with people in <Link href="/community">Community</Link> to message them.</p>}
      </div>
      <div className="card">{peerId ? <Conversation key={peerId} peerId={peerId} onRead={onRead} /> : <p className="muted py-6 text-center">Choose a conversation.</p>}</div>
    </section>
  );
}
