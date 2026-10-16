"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { useLesson } from "@/components/LessonProvider";
import { api } from "@/lib/api";
import { ITEM_LABEL, PERM_LABEL, shareSummary } from "@/lib/format";
import type { Item, Perm } from "@/lib/types";

// Share a lesson with a study group or a connection, choosing what they get and what they may do
// (POST /api/lessons/{id}/share); the owner can change or revoke each share. A sharer passes on at most what
// they were given (the server checks too).

type Grant = { id: number; group_id: number | null; group_name?: string; user_name?: string; username?: string;
               items: Item[]; perms: Perm[]; granted_by: string; note?: string };
type Access = { your_perms: Perm[]; your_items: Item[]; items: Record<string, string>; perms: Record<string, string>; grants: Grant[] };
type Person = { id: number; display_name: string; username: string };

const picked = (form: HTMLFormElement, name: string) => new FormData(form).getAll(name).map(String);

function Checks({ name, labels, help, allowed, checked, locked = [] }: {
  name: string; labels: Record<string, string>; help: Record<string, string>; allowed: string[]; checked: string[]; locked?: string[];
}) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1">
      {Object.keys(labels).filter((k) => allowed.includes(k)).map((k) => (
        <label key={k} title={help[k] ?? ""} className="flex items-center gap-1.5 text-sm">
          {/* a locked box is always sent: a disabled input isn't, so a hidden one carries it */}
          {locked.includes(k) && <input type="hidden" name={name} value={k} />}
          <input type="checkbox" name={locked.includes(k) ? undefined : name} value={k} defaultChecked={checked.includes(k)} disabled={locked.includes(k)} />
          {labels[k]}
        </label>
      ))}
    </div>
  );
}

export default function SharePage() {
  const { lesson } = useLesson();
  const [d, setD] = useState<{ groups: { id: number; name: string; joined: boolean }[]; friends: Person[]; access: Access } | null>(null);
  const [note, setNote] = useState("");
  const id = lesson?.id;
  const load = useCallback(() => {
    if (!id) return;
    Promise.all([api<{ id: number; name: string; joined: boolean }[]>("/api/groups"), api<{ connected: Person[] }>("/api/connections"),
                 api<Access>(`/api/lessons/${id}/access`)])
      .then(([groups, conns, access]) => setD({ groups: groups.filter((g) => g.joined), friends: conns.connected, access }))
      .catch((e) => setNote(e.message));
  }, [id]);
  useEffect(load, [load]);
  if (!lesson) return null;
  if (!d) return <p className="muted">{note || "Loading…"}</p>;

  const { groups, friends, access } = d;
  const act = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); setNote(done); load(); } catch (e) { setNote((e as Error).message); }
  };
  const share = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = e.currentTarget, t = String(new FormData(f).get("target"));
    const body = { note: String(new FormData(f).get("note") ?? ""), perms: picked(f, "perm"), items: picked(f, "item"),
                   [t[0] === "g" ? "group_id" : "user_id"]: +t.slice(1) };
    if (!body.items.length) return setNote("Choose at least one thing to share.");
    act(() => api(`/api/lessons/${lesson.id}/share`, { json: body }), "Shared.");
  };
  const anyone = groups.length + friends.length > 0;

  return (
    <section>
      <p className="muted mb-3 text-sm">Share this lesson with a study group or a connection, and choose what they get and what they may do.
        Each person&apos;s progress stays their own.{!lesson.mine && " You can pass on at most what you were given."}</p>
      <form onSubmit={share} className="card grid gap-3">
        <label className="grid gap-1 text-sm">Share with
          <select name="target" required className="input">
            {!!groups.length && <optgroup label="Study groups">{groups.map((g) => <option key={g.id} value={`g${g.id}`}>👥 {g.name}</option>)}</optgroup>}
            {!!friends.length && <optgroup label="Connections">{friends.map((p) => <option key={p.id} value={`u${p.id}`}>👤 {p.display_name} (@{p.username})</option>)}</optgroup>}
          </select></label>
        <fieldset><legend className="mb-1 text-sm font-medium">What they get</legend>
          <Checks name="item" labels={ITEM_LABEL} help={access.items} allowed={access.your_items} checked={access.your_items} /></fieldset>
        <fieldset><legend className="mb-1 text-sm font-medium">What they may do</legend>
          <Checks name="perm" labels={PERM_LABEL} help={access.perms} allowed={access.your_perms}
                  checked={(["view", "interact"] as Perm[]).filter((k) => access.your_perms.includes(k))} locked={["view"]} /></fieldset>
        <label className="grid gap-1 text-sm">Note (optional)
          <input name="note" maxLength={300} className="input" placeholder="e.g. Great for revising chapter 3" /></label>
        <div><button className="btn btn-primary" disabled={!anyone}>Share</button></div>
        {!anyone && <p className="muted text-sm">Join a study group or connect with someone in <Link href="/community">Community</Link> first.</p>}
      </form>
      {note && <p role="status" className="muted mt-2 text-sm">{note}</p>}
      <h2 className="mb-2 mt-5 font-semibold">{lesson.mine ? "Who has access" : "People you've shared with"}</h2>
      {!access.grants.length && <p className="muted text-sm">Not shared with anyone yet.</p>}
      <ul className="space-y-2">
        {access.grants.map((g) => (
          <li key={g.id} className="flex flex-wrap items-start justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2">
            <div className="min-w-0 flex-1">
              {g.group_id ? <>👥 <b>{g.group_name}</b> <span className="muted text-sm">group</span></> : <>👤 <b>{g.user_name}</b> <span className="muted text-sm">@{g.username}</span></>}
              <p className="text-sm">{shareSummary(g)}</p>
              <p className="muted text-sm">shared by {g.granted_by}{g.note && ` — “${g.note}”`}</p>
              {lesson.mine && (
                <details className="text-sm"><summary className="cursor-pointer">Change</summary>
                  <form className="mt-2 grid gap-2" onSubmit={(e) => {
                    e.preventDefault();
                    const f = e.currentTarget;
                    act(() => api(`/api/shares/${g.id}`, { method: "PUT", json: { perms: picked(f, "perm"), items: picked(f, "item") } }), "Share updated.");
                  }}>
                    <fieldset><legend className="mb-1 font-medium">What they get</legend>
                      <Checks name="item" labels={ITEM_LABEL} help={access.items} allowed={Object.keys(ITEM_LABEL)} checked={g.items} /></fieldset>
                    <fieldset><legend className="mb-1 font-medium">What they may do</legend>
                      <Checks name="perm" labels={PERM_LABEL} help={access.perms} allowed={Object.keys(PERM_LABEL)} checked={g.perms} locked={["view"]} /></fieldset>
                    <div><button className="btn btn-primary px-2.5 py-1">Save</button></div>
                  </form>
                </details>
              )}
            </div>
            <button className="btn btn-danger px-2.5 py-1" onClick={() => act(() => api(`/api/shares/${g.id}`, { method: "DELETE" }), "Access revoked.")}>Revoke</button>
          </li>
        ))}
      </ul>
    </section>
  );
}
