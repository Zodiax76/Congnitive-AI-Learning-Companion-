"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { useMe } from "@/components/AppShell";
import { Avatar, Meter } from "@/components/People";
import { api } from "@/lib/api";
import { useLive } from "@/lib/live";
import { Inline, Markdown } from "@/lib/markdown";
import { SOURCE_ICON } from "@/lib/types";

// A study group: its chat (a message starting /ask is answered by the companion from the group's shared material),
// the lessons shared with it, and each member's mastery on them.

type Msg = { id: number; user_id: number | null; author: string; content: string; created_at: number };
type Group = { name: string; description?: string };
type Shared = { lessons: { id: number; title: string; source_type: string; shared_by: string; note?: string }[];
                members: { id: number; display_name: string; username: string; mastery: number | null }[] };

export default function GroupPage() {
  const { id } = useParams<{ id: string }>();
  const me = useMe();
  const router = useRouter();
  const [g, setG] = useState<(Group & Shared) | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const log = useRef<HTMLDivElement>(null);

  useEffect(() => {
    Promise.all([api<Group>(`/api/groups/${id}`), api<Shared>(`/api/groups/${id}/lessons`)])
      .then(([info, shared]) => setG({ ...info, ...shared })).catch((e) => setNote(e.message));
  }, [id]);
  const load = useCallback(() => {
    api<Msg[]>(`/api/groups/${id}/messages?after=0`).then((m) => { setMsgs(m); setLoaded(true); setLoadError(""); })
      .catch((e) => setLoadError(e.message));
  }, [id]);
  useEffect(load, [load]);
  useEffect(() => { const timer = setInterval(load, 30000); return () => clearInterval(timer); }, [load]);
  useLive((e) => e.type === "group_message" && e.group_id === +id && load());
  useEffect(() => { log.current?.scrollTo(0, log.current.scrollHeight); }, [msgs.length]);
  // the log announces only messages that arrive after the history has rendered, not the whole history on load
  const shown = loaded && !!g;
  useEffect(() => { if (shown) log.current?.setAttribute("aria-live", "polite"); }, [shown]);

  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget, content = String(new FormData(form).get("m") ?? "").trim();
    if (!content) return;
    setBusy(true);
    try { await api(`/api/groups/${id}/messages`, { json: { content } }); form.reset(); load(); }
    catch (err) { setNote((err as Error).message); }
    finally { setBusy(false); }
  };
  if (!g) return <p className="muted">{note || "Loading…"}</p>;

  return (
    <section>
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div><Link href="/community" className="text-sm">← Community</Link><h1 className="mt-1 text-2xl font-semibold">👥 {g.name}</h1>
          {g.description && <p className="muted">{g.description}</p>}</div>
        <button className="btn" onClick={() => api(`/api/groups/${id}/leave`, { method: "POST" }).then(() => router.push("/community")).catch((e) => setNote(e.message))}>Leave group</button>
      </div>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
        <div className="card">
          <h2 className="mb-2 font-semibold">Group chat</h2>
          <div ref={log} className="mb-2 max-h-[55vh] min-h-48 space-y-2 overflow-y-auto" aria-live="off">
            {loadError ? <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-sm text-bad">Couldn&apos;t load the chat: {loadError}</p>
              : !loaded ? <p className="muted py-6 text-center text-sm">Loading…</p>
              : !msgs.length && <p className="muted py-6 text-center text-sm">No messages yet. Say hello 👋</p>}
            {msgs.map((m) => {
              const mine = m.user_id === me?.id, ai = m.user_id === null;
              return (
                <div key={m.id} className={`max-w-[85%] rounded-xl px-3 py-2 ${mine ? "ml-auto bg-accent text-accent-text" : ai ? "border border-accent bg-accent-2" : "bg-surface-2"}`}>
                  <div className="text-xs opacity-75">{ai && "🧠 "}{m.author} · {new Date(m.created_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>
                  {ai ? <Markdown text={m.content} /> : <Inline text={m.content} />}
                </div>
              );
            })}
          </div>
          <p className="muted mb-1 text-sm">Tip: start a message with <code>/ask</code> and the AI companion answers from this group&apos;s shared material.</p>
          {note && <p role="status" className="mb-1 text-sm text-bad">{note}</p>}
          <form onSubmit={send} className="flex gap-2">
            <input name="m" className="input flex-1" placeholder="Message the group… or /ask what is overfitting?" autoComplete="off" required aria-label="Message" />
            <button className="btn btn-primary" disabled={busy}>{busy ? "Sending…" : "Send"}</button>
          </form>
        </div>
        <div className="space-y-4">
          <div className="card">
            <h2 className="mb-2 font-semibold">Shared material</h2>
            {!g.lessons.length && <p className="muted text-sm">Nothing shared yet. Open a lesson and use its Share tab.</p>}
            <ul className="space-y-2">{g.lessons.map((l) => (
              <li key={l.id}><Link href={`/lesson/${l.id}`}>{SOURCE_ICON[l.source_type]} {l.title}</Link>
                <p className="muted text-sm">by {l.shared_by}{l.note && ` — “${l.note}”`}</p></li>
            ))}</ul>
          </div>
          <div className="card">
            <h2 className="font-semibold">Members&apos; progress</h2>
            <p className="muted mb-2 text-sm">Average mastery on this group&apos;s shared lessons.</p>
            <ul className="space-y-2">{g.members.map((m) => (
              <li key={m.username} className="flex items-center justify-between gap-3">
                <span className="flex items-center gap-3"><Avatar name={m.display_name} /><span><b>{m.display_name}</b><span className="muted block text-sm">@{m.username}</span></span></span>
                <span className="w-2/5"><Meter value={m.mastery} /><span className="muted block text-right text-xs">{m.mastery == null ? "–" : `${m.mastery}%`}</span></span>
              </li>
            ))}</ul>
          </div>
        </div>
      </div>
    </section>
  );
}
