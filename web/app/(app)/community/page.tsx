"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { useMe, useRefreshBadges } from "@/components/AppShell";
import { Avatar, PersonRow, type Person } from "@/components/People";
import { api } from "@/lib/api";
import { plural } from "@/lib/format";
import { useLive } from "@/lib/live";

// Community: find people, answer connection requests, suggested learners ranked by shared topics, and study
// groups (courses first). A connection event refreshes the page.

type Group = { id: number; name: string; description?: string; kind: string; members: number; shared: number; joined: boolean };
type Conns = { incoming: (Person & { request_id: number })[]; connected: Person[]; blocked: Person[] };

export default function CommunityPage() {
  const me = useMe();
  const router = useRouter();
  const refreshBadges = useRefreshBadges();
  const [d, setD] = useState<{ people: Person[]; groups: Group[]; conns: Conns } | null>(null);
  const [hits, setHits] = useState<Person[] | null>(null);
  const [q, setQ] = useState("");
  const [note, setNote] = useState("");
  const load = useCallback(() => {
    Promise.all([api<Person[]>("/api/people"), api<Group[]>("/api/groups"), api<Conns>("/api/connections")])
      .then(([people, groups, conns]) => setD({ people, groups, conns })).catch((e) => setNote(e.message));
  }, []);
  useEffect(load, [load]);
  useLive((e) => e.type === "connection" && load());

  const search = async (e?: FormEvent) => {
    e?.preventDefault();
    try { setHits(await api<Person[]>(`/api/users/search?q=${encodeURIComponent(q)}`)); } catch (err) { setNote((err as Error).message); }
  };
  const refresh = () => { load(); refreshBadges(); if (hits) search(); };
  const act = (path: string) => api(path, { method: "POST" }).then(() => { load(); refreshBadges(); }).catch((e) => setNote(e.message));
  const createGroup = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.currentTarget));
    try {
      const r = await api<{ id: number }>("/api/groups", { json: { ...body, kind: body.kind || "group" } });
      router.push(`/group/${r.id}`);
    } catch (err) { setNote((err as Error).message); }
  };
  if (!d) return <p className="muted">{note || "Loading…"}</p>;
  const { people, groups, conns } = d;

  return (
    <section className="space-y-4">
      <h1 className="text-2xl font-semibold">Community</h1>
      {note && <p role="status" className="muted text-sm">{note}</p>}
      <div className="card">
        <form onSubmit={search} className="flex flex-wrap gap-2">
          <input className="input min-w-56 flex-1" placeholder="Find people by @username or name" minLength={2} required aria-label="Find people"
                 value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn btn-primary">Search</button>
        </form>
        {hits && (hits.length ? <ul className="mt-2">{hits.map((p) => <PersonRow key={p.id} p={p} refresh={refresh} />)}</ul>
          : <p className="muted mt-2 text-sm">Nobody matches “{q}”.</p>)}
      </div>
      {!!conns.incoming.length && (
        <div className="card">
          <h2 className="mb-2 font-semibold">Connection requests</h2>
          <ul>{conns.incoming.map((r) => (
            <li key={r.request_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span className="flex items-center gap-3"><Avatar name={r.display_name} /><span><b>{r.display_name}</b> <span className="muted text-sm">@{r.username} wants to connect</span></span></span>
              <span className="flex gap-2">
                <button className="btn btn-primary" onClick={() => act(`/api/connections/${r.request_id}/accept`)}>Accept</button>
                <button className="btn" onClick={() => act(`/api/connections/${r.request_id}/reject`)}>Reject</button>
                <button className="btn btn-danger" onClick={() => confirm("Block this person?") && act(`/api/people/${r.id}/block`)}>Block</button>
              </span>
            </li>
          ))}</ul>
        </div>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card">
          <h2 className="font-semibold">People</h2>
          <p className="muted text-sm">Suggested learners, ranked by how much their study topics overlap with yours.
            {!!conns.connected.length && ` You have ${plural(conns.connected.length, "connection")}.`}</p>
          {people.length ? <ul>{people.map((p) => <PersonRow key={p.id} p={p} refresh={refresh} />)}</ul>
            : <p className="muted py-4 text-center">No other learners yet. Ask a classmate to create an account.</p>}
          {!!conns.blocked.length && (
            <details className="mt-3 text-sm"><summary className="cursor-pointer">Blocked ({conns.blocked.length})</summary>
              <ul>{conns.blocked.map((b) => (
                <li key={b.id} className="flex items-center justify-between py-1"><span><b>{b.display_name}</b> <span className="muted">@{b.username}</span></span>
                  <button className="btn" onClick={() => api(`/api/people/${b.id}/block`, { method: "DELETE" }).then(load).catch((e) => setNote(e.message))}>Unblock</button></li>
              ))}</ul>
            </details>
          )}
        </div>
        <div className="card">
          <h2 className="mb-2 font-semibold">Study groups</h2>
          <form onSubmit={createGroup} className="mb-4 grid gap-2">
            <div className="flex gap-2"><input name="name" className="input flex-1" placeholder="New group name, e.g. ML Revision Squad" required minLength={2} aria-label="Group name" />
              <button className="btn btn-primary">Create</button></div>
            <input name="description" className="input" placeholder="What is this group for? (optional)" aria-label="Group description" />
            {me?.permissions.includes("course:create") && (
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="kind" value="course" />
                A course (instructors): listed first for everyone in {me.tenant?.name ?? "your organisation"}</label>
            )}
          </form>
          {!groups.length && <p className="muted py-4 text-center">No groups yet — create the first one.</p>}
          <ul>{groups.map((g) => (
            <li key={g.id} className="flex items-start justify-between gap-2 border-b border-border py-2 last:border-0">
              <div><b>{g.name}</b>{g.kind === "course" && <span className="chip ml-1">course</span>}
                <p className="muted text-sm">{plural(g.members, "member")} · {plural(g.shared, "shared lesson")}</p>
                {g.description && <p className="text-sm">{g.description}</p>}</div>
              {g.joined ? <Link className="btn btn-primary" href={`/group/${g.id}`}>Open</Link>
                : <button className="btn" onClick={() => api(`/api/groups/${g.id}/join`, { method: "POST" }).then(() => router.push(`/group/${g.id}`)).catch((e) => setNote(e.message))}>Join</button>}
            </li>
          ))}</ul>
        </div>
      </div>
    </section>
  );
}
