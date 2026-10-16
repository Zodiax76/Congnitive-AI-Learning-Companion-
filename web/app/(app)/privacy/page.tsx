"use client";

import Link from "next/link";
import { Fragment, useEffect, useState } from "react";

import { api } from "@/lib/api";

// Privacy (GET /api/system/privacy): where each AI step runs, whether the connection is encrypted, and every
// store of data by class, with how it's protected and what deletes it.

type Row = { class: string; holds: string; protection: string; deleted_with: string; store: string; table?: string };
type Privacy = { all_local: boolean; tls: boolean; ai: { stage: string; where: string; local: boolean }[];
                 classes: Record<string, string>; inventory: Row[]; stores: Row[] };
const ICON: Record<string, string> = { user: "👤", lecture: "🎓", generated: "✨", shared: "🤝", system: "⚙️", audit: "🧾" };

export default function PrivacyPage() {
  const [p, setP] = useState<Privacy | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<Privacy>("/api/system/privacy").then(setP).catch((e) => setError(e.message)); }, []);
  if (!p) return <p className="muted">{error || "Loading…"}</p>;
  const rows = [...p.inventory.map((t) => ({ ...t, where: `${t.store} · ${t.table}` })), ...p.stores.map((s) => ({ ...s, where: s.store }))];
  return (
    <section className="space-y-4">
      <h1 className="text-2xl font-semibold">Privacy</h1>
      <div className="card">
        <h2 className="font-semibold">Where your material is processed</h2>
        <p className={`mb-3 text-sm ${p.all_local ? "muted" : "text-bad"}`}>{p.all_local
          ? "Every step runs on this server. No lecture, transcript or question is sent to an outside AI provider."
          : "Warning: a processing step is configured outside this server."}</p>
        <ol className="flex flex-wrap items-center gap-2">{p.ai.map((s, i) => (
          <Fragment key={s.stage}>{i > 0 && <span aria-hidden className="muted">→</span>}
            <li className={`grid rounded-lg px-3 py-2 text-sm ${s.local ? "bg-good-bg" : "bg-bad-bg"}`}><b>{s.stage}</b><span>{s.where}</span>
              <span className={s.local ? "text-good" : "text-bad"}>{s.local ? "✓ local" : "✗ not local"}</span></li></Fragment>))}</ol>
        <p className="muted mt-3 text-sm">Connection: {p.tls ? "encrypted (TLS)" : "plain HTTP on this machine; turn on TLS (COMPANION_TLS=1) when others connect over a network"}.</p>
      </div>
      <div className="card">
        <h2 className="font-semibold">What is stored, and how it&apos;s protected</h2>
        <p className="muted text-sm">The six classes of data are kept apart. You can <a href="/api/me/export">download everything about you</a> or delete your account
          from your <Link href="/profile">profile</Link>.</p>
        {Object.entries(p.classes).map(([k, label]) => (
          <div key={k} className="mt-4"><h3 className="mb-1 font-semibold">{ICON[k]} {label}</h3>
            <div className="overflow-x-auto"><table className="w-full text-left text-sm">
              <thead><tr className="border-b border-border">{["Where", "What", "Protection", "Deleted with"].map((h) => <th key={h} className="p-1.5">{h}</th>)}</tr></thead>
              <tbody>{rows.filter((r) => r.class === k).map((r) => (
                <tr key={r.where} className="border-b border-border align-top"><td className="p-1.5"><code>{r.where}</code></td><td className="p-1.5">{r.holds}</td>
                  <td className="p-1.5">{r.protection}</td><td className="p-1.5">{r.deleted_with}</td></tr>))}</tbody></table></div></div>
        ))}
      </div>
    </section>
  );
}
