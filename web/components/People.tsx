"use client";

import Link from "next/link";
import { useState } from "react";

import { api } from "@/lib/api";
import { plural } from "@/lib/format";

// People in Community and on a person's page: an avatar, a mastery meter, and the connect / cancel / unblock /
// block buttons, which call the users service and then refresh the page they're on.

export type Person = {
  id: number; display_name: string; username: string; lessons: number; match: number; status: string;
  course?: string; institution?: string; bio?: string; shared_topics: string[];
};

const hue = (s: string) => [...s].reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 360, 7);
const initials = (n: string) => n.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();

export function Avatar({ name }: { name: string }) {
  return <span aria-hidden className="grid h-9 w-9 shrink-0 place-items-center rounded-full text-sm font-semibold text-white"
               style={{ background: `hsl(${hue(name)} 55% 50%)` }}>{initials(name)}</span>;
}

export function Meter({ value }: { value: number | null }) {
  if (value == null) return <span className="muted text-sm">not practised yet</span>;
  const colour = value >= 75 ? "bg-good" : value >= 50 ? "bg-warn" : "bg-bad";
  return <div className="h-1.5 rounded-full bg-surface-2" title={`${value}% mastery`}><span className="sr-only">{value}% mastery</span>
    <div className={`h-1.5 rounded-full ${colour}`} style={{ width: `${value}%` }} /></div>;
}

/** The action for where the two people stand, and Block. */
export function PersonActions({ p, refresh, full = false }: { p: Person; refresh: () => void; full?: boolean }) {
  const [note, setNote] = useState("");
  const call = async (path: string, method: string, done?: string) => {
    try {
      const r = await api<{ status?: string }>(path, { method });
      setNote(done ?? (r.status === "connected" ? "You're connected." : "Request sent."));
      refresh();
    } catch (e) { setNote((e as Error).message); }
  };
  const connect = () => call(`/api/people/${p.id}/connect`, "POST");
  return (
    <span className="flex flex-wrap items-center justify-end gap-2">
      {p.status === "none" && <button className="btn btn-primary" onClick={connect}>Connect</button>}
      {p.status === "incoming" && <button className="btn btn-primary" onClick={connect}>Accept request</button>}
      {p.status === "outgoing" && <button className="btn" title="Cancel request" onClick={() => call(`/api/people/${p.id}/connect`, "DELETE", "Request cancelled.")}>Requested ✕</button>}
      {p.status === "connected" && <Link className="btn" href={`/messages/${p.id}`}>💬 Message</Link>}
      {p.status === "rejected" && <span className="chip" title="They declined your request. They can still connect with you.">Declined</span>}
      {p.status === "blocked" && <button className="btn" onClick={() => call(`/api/people/${p.id}/block`, "DELETE", "Unblocked.")}>Unblock</button>}
      {full && p.status === "connected" && <button className="btn" onClick={() => call(`/api/people/${p.id}/connect`, "DELETE", "Connection removed.")}>Remove connection</button>}
      {full && p.status !== "blocked" && (
        <button className="btn btn-danger" onClick={() => {
          if (confirm("Block this person? They won't be able to find you, connect, message you or share with you, and your connection ends.")) {
            call(`/api/people/${p.id}/block`, "POST", "Blocked.");
          }
        }}>Block</button>
      )}
      {note && <span role="status" className="muted w-full text-right text-xs">{note}</span>}
    </span>
  );
}

export function PersonRow({ p, refresh }: { p: Person; refresh: () => void }) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 border-b border-border py-3 last:border-0">
      <div className="flex min-w-0 flex-1 gap-3">
        <Avatar name={p.display_name} />
        <div className="min-w-0">
          <Link href={`/person/${p.id}`}><b>{p.display_name}</b></Link> <span className="muted text-sm">@{p.username} · {plural(p.lessons, "lesson")}</span>
          {(p.course || p.institution) && <p className="muted text-sm">{[p.course, p.institution].filter(Boolean).join(" · ")}</p>}
          {p.bio && <p className="text-sm">{p.bio}</p>}
          <div className="mt-1 flex flex-wrap gap-1">{p.shared_topics.length ? p.shared_topics.map((t) => <span key={t} className="chip">{t}</span>)
            : <span className="muted text-sm">No shared topics yet</span>}</div>
        </div>
      </div>
      <div className="text-right"><p className="muted text-sm">{p.match}% match</p><PersonActions p={p} refresh={refresh} /></div>
    </li>
  );
}
