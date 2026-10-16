"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Avatar, PersonActions, type Person } from "@/components/People";
import { api } from "@/lib/api";
import { plural } from "@/lib/format";

// A person's page (GET /api/people/{id}): their profile unless they show it to connections only, the topics you
// both study, and connect / message / remove / block.

type Profile = Person & { profile_hidden?: boolean; mutual_connections?: number; interests?: string[] };
const STATUS: Record<string, string> = { none: "Not connected", outgoing: "Request sent", incoming: "Wants to connect with you",
  connected: "Connected", rejected: "Declined your request", blocked: "Blocked by you" };

export default function PersonPage() {
  const { id } = useParams<{ id: string }>();
  const [p, setP] = useState<Profile | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => { api<Profile>(`/api/people/${id}`).then(setP).catch((e) => setError(e.message)); }, [id]);
  useEffect(load, [load]);
  if (error) return <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>;
  if (!p) return <p className="muted">Loading…</p>;
  return (
    <section className="card max-w-2xl">
      <Link href="/community" className="text-sm">← Community</Link>
      <div className="my-3 flex items-center gap-3"><Avatar name={p.display_name} />
        <div><h1 className="text-xl font-semibold">{p.display_name}</h1>
          <p className="muted text-sm">@{p.username} · {STATUS[p.status]}{!!p.mutual_connections && ` · ${plural(p.mutual_connections, "mutual connection")}`}</p></div></div>
      {p.profile_hidden ? <p className="muted text-sm">{p.display_name} shows their profile to connections only.</p> : <>
        <dl className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {([["Institution", p.institution], ["Course", p.course], ["Lessons", p.lessons], ["Topic match", `${p.match}%`]] as const)
            .filter(([, v]) => v != null && v !== "").map(([k, v]) => (
              <div key={k} className="rounded-lg bg-surface-2 px-3 py-2"><dt className="muted text-xs">{k}</dt><dd className="font-semibold">{v}</dd></div>))}
        </dl>
        {p.bio && <p className="mb-2">{p.bio}</p>}
        {!!p.interests?.length && <><h2 className="mb-1 text-sm font-semibold">Interests</h2>
          <div className="mb-2 flex flex-wrap gap-1">{p.interests.map((t) => <span key={t} className="chip">{t}</span>)}</div></>}
      </>}
      {!!p.shared_topics.length && <><h2 className="mb-1 text-sm font-semibold">Topics you both study</h2>
        <div className="flex flex-wrap gap-1">{p.shared_topics.map((t) => <span key={t} className="chip">{t}</span>)}</div></>}
      <div className="mt-4"><PersonActions p={p} refresh={load} full /></div>
    </section>
  );
}
