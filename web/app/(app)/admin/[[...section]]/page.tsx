"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";

import { useMe } from "@/components/AppShell";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";

// The administration console (/admin/{section}), for accounts with admin:system: service status, monitoring, the
// job queue, users and roles, organisations, the audit log, logs and request traces. Status, monitoring and the
// queue refresh every 10 s.

const SECTIONS = [["status", "System status"], ["monitoring", "Monitoring"], ["queue", "Job queue"], ["users", "Users & roles"],
  ["tenants", "Organisations"], ["audit", "Audit log"], ["logs", "Logs"], ["trace", "Trace"]] as const;

/** GET path, again every `every` ms when given. */
function useData<T>(path: string | null, every?: number): [T | null, string, () => void] {
  const [d, setD] = useState<T | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => { if (path) api<T>(path).then((x) => { setD(x); setError(""); }).catch((e) => setError(e.message)); }, [path]);
  useEffect(() => {
    load();
    if (!every) return;
    const timer = setInterval(load, every);
    return () => clearInterval(timer);
  }, [load, every]);
  return [d, error, load];
}

const Tile = ({ v, l, sub }: { v: ReactNode; l: string; sub?: ReactNode }) => (
  <div className="card p-4"><div className="text-xl font-semibold">{v}</div><div>{l}</div>{sub && <div className="muted text-sm">{sub}</div>}</div>
);
const Tiles = ({ children }: { children: ReactNode }) => <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">{children}</div>;
const tone = (ok: boolean, critical = true) => (ok ? "bg-good-bg text-good" : critical ? "bg-bad-bg text-bad" : "bg-warn-bg text-warn");
const Table = ({ head, children }: { head?: string[]; children: ReactNode }) => (
  <div className="overflow-x-auto"><table className="w-full text-left text-sm">
    {head && <thead><tr className="border-b border-border">{head.map((h) => <th key={h} className="p-1.5">{h}</th>)}</tr></thead>}
    <tbody className="[&_td]:p-1.5 [&_td]:align-top [&_tr]:border-b [&_tr]:border-border">{children}</tbody></table></div>
);
const TraceLink = ({ id }: { id?: string }) => (id && id !== "-" ? <Link href={`/admin/trace/${encodeURIComponent(id)}`} className="text-sm">trace →</Link> : null);

type Svc = { url: string; up: boolean; ready: boolean; checks?: Record<string, { ok: boolean; critical?: boolean; detail: string }> };
function Status() {
  const [s, error] = useData<{ services: Record<string, Svc>; queue: { counts?: Record<string, number> }; ollama: { running: boolean; models: string[] };
    tls: boolean; running_jobs: { id: number; type: string; attempts: number; worker?: string; progress?: string }[] }>("/api/admin/status", 10000);
  if (!s) return <p className="muted">{error || "Loading…"}</p>;
  const q = s.queue.counts ?? {}, svcs = Object.entries(s.services);
  return <>
    <Tiles>
      <Tile v={`${svcs.filter(([, x]) => x.ready).length}/${svcs.length}`} l="Services ready" />
      <Tile v={`${q.queued ?? 0} · ${q.running ?? 0}`} l="Jobs queued · running" />
      <Tile v={q.dead ?? 0} l="Dead jobs" />
      <Tile v={s.ollama.running ? "● on" : "○ off"} l={`Local AI (${s.ollama.models.join(", ") || "no models"})`} />
      <Tile v={s.tls ? "HTTPS" : "HTTP"} l="Gateway transport" />
    </Tiles>
    <div className="card"><h3 className="mb-2 font-semibold">Services</h3><Table>
      {svcs.map(([name, svc]) => (
        <tr key={name}><td><b>{name}</b><div className="muted text-xs">{svc.url}</div></td>
          <td><span className={`rounded-md px-2 py-0.5 text-xs font-semibold uppercase ${!svc.up ? tone(false) : svc.ready ? tone(true) : tone(false, false)}`}>
            {!svc.up ? "down" : svc.ready ? "ready" : "degraded"}</span></td>
          <td className="flex flex-wrap gap-1">{Object.entries(svc.checks ?? {}).map(([k, c]) => (
            <span key={k} title={c.detail} className={`rounded-full px-2 py-0.5 text-xs ${tone(c.ok, c.critical)}`}>{k}: {c.detail}</span>))}</td></tr>
      ))}</Table></div>
    {!!s.running_jobs.length && <div className="card mt-4"><h3 className="mb-2 font-semibold">Running now</h3>
      <ul>{s.running_jobs.map((j) => <li key={j.id} className="flex justify-between gap-2 py-1 text-sm"><span>#{j.id} {j.type} <span className="muted">attempt {j.attempts} · {j.worker}</span></span>
        <span>{j.progress || "working…"}</span></li>)}</ul></div>}
    <p className="muted mt-3 text-sm">Refreshes every 10 s. Metrics for Prometheus: <code>/metrics</code> on each service (ports 8100–8105).</p>
  </>;
}

const mb = (v?: number | null) => (v == null ? "–" : v >= 1024 ? `${(v / 1024).toFixed(1)} GB` : v >= 10 ? `${Math.round(v)} MB` : `${v.toFixed(1)} MB`);
const num = (v: number | null | undefined, unit = "") => (v == null ? "–" : `${v}${unit}`);
type Mon = {
  window_minutes: number; queue: { counts?: Record<string, number> };
  api_requests: { count: number; errors_5xx: number; refused_4xx: number; p50_ms: number | null; p95_ms: number | null };
  jobs: { finished: number; failed: number; by_type: Record<string, number>; p50_s: number | null };
  rag_queries: { count: number; p50_ms: number | null };
  llm: { p50_s: number | null; p95_s: number | null; requests: number; errors: number; tokens_per_s: number | null; ttft_p50_s: number | null };
  embeddings: { requests: number; p50_ms: number | null };
  vector_db: { passages: number | null; upserts: number; searches: number };
  system: { cpu_percent: number; cpu_count: number; ram_used_mb: number; ram_total_mb: number; ollama_mb: number; process_mb: number; vector_db_mb: number;
            gpu: { name: string; util_percent: number | null; vram_used_mb: number; vram_total_mb: number } | null;
            disk_free_gb: number; disk_total_gb: number; uploads_mb: number; logs_mb: number; databases_mb: Record<string, number> };
  errors: { ts: number; service: string; msg: string; request_id?: string }[];
};
function Monitoring() {
  const [m, error] = useData<Mon>("/api/admin/monitoring", 10000);
  if (!m) return <p className="muted">{error || "Loading…"}</p>;
  const s = m.system, q = m.queue.counts ?? {};
  return <>
    <p className="muted mb-3 text-sm">The last {m.window_minutes} minutes, from every service&apos;s structured logs, and the machine right now. The same numbers are exported to Prometheus at <code>/metrics</code>.</p>
    <h3 className="mb-2 font-semibold">Platform</h3>
    <Tiles>
      <Tile v={m.api_requests.count} l="API requests" sub={`${m.api_requests.errors_5xx} errors · ${m.api_requests.refused_4xx} refused · p50 ${num(m.api_requests.p50_ms, " ms")} · p95 ${num(m.api_requests.p95_ms, " ms")}`} />
      <Tile v={m.jobs.finished} l="AI processing jobs" sub={`${Object.entries(m.jobs.by_type).map(([k, v]) => `${v} ${k.replace("lesson.", "")}`).join(" · ") || "none"} · p50 ${num(m.jobs.p50_s, " s")}`} />
      <Tile v={m.jobs.failed} l="Failed jobs" sub={`${q.dead ?? 0} dead in the queue`} />
      <Tile v={`${q.queued ?? 0} · ${q.running ?? 0}`} l="Queue: waiting · running" />
      <Tile v={m.rag_queries.count} l="RAG queries" sub={`p50 ${num(m.rag_queries.p50_ms, " ms")}`} />
      <Tile v={num(m.llm.p50_s, " s")} l="LLM latency (p50)" sub={`${m.llm.requests} requests · ${m.llm.errors} failed · p95 ${num(m.llm.p95_s, " s")} · ${num(m.llm.tokens_per_s, " tok/s")} · first token ${num(m.llm.ttft_p50_s, " s")}`} />
      <Tile v={m.embeddings.requests} l="Embedding requests" sub={`p50 ${num(m.embeddings.p50_ms, " ms")}`} />
      <Tile v={num(m.vector_db.passages)} l="Vector DB passages" sub={`${m.vector_db.upserts} indexed · ${m.vector_db.searches} searches · ${mb(s.vector_db_mb)}`} />
    </Tiles>
    <h3 className="mb-2 font-semibold">Machine</h3>
    <Tiles>
      <Tile v={`${Math.round(s.cpu_percent)}%`} l="CPU" sub={`${s.cpu_count} threads`} />
      <Tile v={mb(s.ram_used_mb)} l="RAM in use" sub={`of ${mb(s.ram_total_mb)} · Ollama ${mb(s.ollama_mb)} · this service ${mb(s.process_mb)}`} />
      <Tile v={s.gpu ? (s.gpu.util_percent == null ? "n/a" : `${s.gpu.util_percent}%`) : "none"} l="GPU"
            sub={s.gpu ? `${s.gpu.name} · VRAM ${mb(s.gpu.vram_used_mb)} of ${mb(s.gpu.vram_total_mb)}` : "no NVIDIA GPU"} />
      <Tile v={`${s.disk_free_gb} GB`} l="Storage free" sub={`of ${s.disk_total_gb} GB · uploads ${mb(s.uploads_mb)} · logs ${mb(s.logs_mb)}`} />
      <Tile v={mb(Object.values(s.databases_mb).reduce((a, b) => a + b, 0))} l="Databases" sub={Object.entries(s.databases_mb).map(([k, v]) => `${k} ${mb(v)}`).join(" · ")} />
    </Tiles>
    <div className="card"><h3 className="mb-2 font-semibold">Recent warnings and errors</h3>
      {m.errors.length ? <ul>{m.errors.map((e, i) => <li key={i} className="flex justify-between gap-2 py-1 text-sm">
        <span><span className="muted">{new Date(e.ts * 1000).toLocaleTimeString()}</span> [{e.service}] {e.msg}</span><TraceLink id={e.request_id} /></li>)}</ul>
        : <p className="muted text-sm">None in this window.</p>}</div>
  </>;
}

type Job = { id: number; type: string; status: string; payload: { lesson_id?: number }; attempts: number; max_attempts: number; updated_at: number; last_error?: string };
function Queue() {
  const [all, e1, reloadAll] = useData<{ jobs: Job[] }>("/api/admin/queue", 10000);
  const [dead, e2, reloadDead] = useData<{ jobs: Job[] }>("/api/admin/queue?status=dead", 10000);
  const [note, setNote] = useState("");
  if (!all || !dead) return <p className="muted">{e1 || e2 || "Loading…"}</p>;
  const retry = (id: number) => api(`/api/admin/queue/${id}/retry`, { method: "POST" })
    .then(() => { setNote(""); reloadAll(); reloadDead(); }).catch((e) => setNote(e.message));
  const list = (jobs: Job[]) => <ul>{jobs.map((j) => (
    <li key={j.id} className="flex items-start justify-between gap-2 border-b border-border py-2 last:border-0">
      <div className="min-w-0"><b>#{j.id} {j.type}</b> <span className="chip">{j.status}</span>
        <span className="muted text-sm"> lesson {j.payload.lesson_id ?? "–"} · attempt {j.attempts}/{j.max_attempts} · {ago(j.updated_at)}</span>
        {j.last_error && <p className="mt-1 break-words text-sm text-bad">{j.last_error.slice(0, 300)}</p>}</div>
      {j.status === "dead" && <button className="btn" onClick={() => retry(j.id)}>Retry</button>}</li>))}</ul>;
  return <>
    {note && <p role="alert" className="mb-3 rounded-lg bg-bad-bg px-3 py-2 text-bad">{note}</p>}
    <div className="card mb-4"><h3 className="mb-2 font-semibold">Dead jobs ({dead.jobs.length})</h3>
      {dead.jobs.length ? list(dead.jobs) : <p className="muted text-sm">None — every job either succeeded or is still being retried.</p>}</div>
    <div className="card"><h3 className="mb-2 font-semibold">Recent jobs</h3>{all.jobs.length ? list(all.jobs) : <p className="muted text-sm">No jobs yet.</p>}</div>
  </>;
}

type User = { id: number; username: string; display_name: string; roles: string[]; disabled: boolean | number; tenant_id: number; last_login_at?: number };
type Tenant = { id: number; name: string; slug: string; users: number; courses: number };
function Users() {
  const me = useMe();
  const [users, error, reload] = useData<User[]>("/api/admin/users");
  const [tenants, tErr] = useData<Tenant[]>("/api/admin/tenants");
  const [note, setNote] = useState("");
  if (!users || !tenants) return <p className="muted">{error || tErr || "Loading…"}</p>;
  const put = (path: string, json: unknown, done: string) => api(path, { method: "PUT", json }).then(() => setNote(done)).catch((e) => setNote(e.message)).finally(reload);
  return (
    <div className="card">
      {note && <p role="status" className="muted mb-2 text-sm">{note}</p>}
      <Table head={["User", "Role", "Organisation", "Last sign-in", ""]}>
        {users.map((u) => (
          <tr key={u.id}>
            <td><b>{u.display_name}</b> <span className="muted">@{u.username}</span>{!!u.disabled && <span className="ml-1 rounded bg-bad-bg px-1 text-xs text-bad">disabled</span>}</td>
            <td><select className="input w-auto py-1" aria-label={`Role of ${u.username}`} value={["admin", "instructor", "learner"].find((r) => u.roles.includes(r)) ?? "learner"}
                        onChange={(e) => put(`/api/admin/users/${u.id}/roles`, { roles: [e.target.value] }, "Role updated — takes effect at their next token refresh.")}>
              {["learner", "instructor", "admin"].map((r) => <option key={r}>{r}</option>)}</select></td>
            <td><select className="input w-auto py-1" aria-label={`Organisation of ${u.username}`} value={u.tenant_id} onChange={(e) => {
              // controlled: a cancelled move or a refused change shows the stored value again
              if (confirm("Move this account? It leaves its groups and connections, its lessons move with it, and it is signed out.")) put(`/api/admin/users/${u.id}/tenant`, { tenant_id: +e.target.value }, "Moved.");
            }}>{tenants.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></td>
            <td>{ago(u.last_login_at)}</td>
            <td>{u.id !== me?.id && <button className={`btn px-2 py-1 ${u.disabled ? "" : "btn-danger"}`}
                  onClick={() => put(`/api/admin/users/${u.id}/disabled`, { disabled: !u.disabled }, u.disabled ? "Enabled." : "Disabled.")}>{u.disabled ? "Enable" : "Disable"}</button>}</td>
          </tr>
        ))}
      </Table>
      <p className="muted mt-2 text-sm">Learner: study and share. Instructor: also moderate groups and see group analytics. Admin: also this console.</p>
    </div>
  );
}

function Tenants() {
  const [tenants, error, reload] = useData<Tenant[]>("/api/admin/tenants");
  const [code, setCode] = useState<{ name: string; code: string } | null>(null);
  const [note, setNote] = useState("");
  if (!tenants) return <p className="muted">{error || "Loading…"}</p>;
  const add = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    try { const r = await api<{ code: string }>("/api/admin/tenants", { json: body }); setCode({ name: body.name, code: r.code }); reload(); }
    catch (err) { setNote((err as Error).message); }
  };
  const newCode = async (t: Tenant) => {
    if (!confirm("Make a new join code? The old one stops working.")) return;
    try { setCode({ name: t.name, code: (await api<{ code: string }>(`/api/admin/tenants/${t.id}/code`, { method: "POST" })).code }); setNote(""); }
    catch (err) { setNote((err as Error).message); }
  };
  return (
    <div className="card">
      <p className="muted mb-2 text-sm">Each organisation (a university, say) has its own learners, courses and content: nobody finds, connects with or shares with
        anyone outside their own. Learners join one with its code when they sign up.</p>
      <Table head={["Organisation", "Learners", "Courses", "Join code"]}>
        {tenants.map((t) => <tr key={t.id}><td><b>{t.name}</b> <span className="muted">{t.slug}</span></td><td>{t.users}</td><td>{t.courses}</td>
          <td>{t.id === 1 ? <span className="muted">no code: the default</span> : <button className="btn px-2 py-1" onClick={() => newCode(t)}>New code</button>}</td></tr>)}
      </Table>
      <form onSubmit={add} className="mt-4 flex flex-wrap gap-2">
        <input name="name" className="input flex-[2]" placeholder="e.g. University of Mumbai" required minLength={2} aria-label="Organisation name" />
        <input name="slug" className="input flex-1" placeholder="short-name" required pattern="[a-z0-9]+(-[a-z0-9]+)*" title="Lower-case letters, digits and hyphens" aria-label="Short name" />
        <button className="btn btn-primary">Add organisation</button>
      </form>
      {note && <p role="status" className="mt-2 text-sm text-bad">{note}</p>}
      {code && <div role="status" className="mt-3 rounded-lg bg-accent-2 p-3">Join code for <b>{code.name}</b>: <code className="text-lg">{code.code}</code>
        <p className="muted text-sm">Shown once: only its fingerprint is stored. Give it to the organisation&apos;s learners.</p></div>}
    </div>
  );
}

function Audit() {
  const [filter, setFilter] = useState("");
  const [a, error] = useData<{ integrity: Record<string, { ok: boolean; entries: number; broken_at?: number }>;
    entries: { ts: number; action: string; service: string; target_type?: string; target_id?: string; actor?: string; ip?: string; details: unknown }[] }>(
    `/api/admin/audit?limit=200${filter ? `&action=${encodeURIComponent(filter)}` : ""}`);
  return <>
    {a && <div className="mb-3 flex flex-wrap gap-1">{Object.entries(a.integrity).map(([svc, r]) => (
      <span key={svc} className={`rounded-full px-2 py-0.5 text-xs ${tone(r.ok)}`}>{svc}: {r.ok ? `chain intact (${r.entries})` : `TAMPERED at entry ${r.broken_at}`}</span>))}</div>}
    <form className="mb-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); setFilter(String(new FormData(e.currentTarget).get("q") ?? "").trim()); }}>
      <input name="q" defaultValue={filter} className="input flex-1" placeholder="Filter by action, e.g. auth.* or share.*" aria-label="Filter by action" /><button className="btn">Filter</button></form>
    {!a ? <p className="muted">{error || "Loading…"}</p> : <div className="card"><Table>
      {a.entries.length ? a.entries.map((e, i) => (
        <tr key={i}><td className="whitespace-nowrap">{new Date(e.ts * 1000).toLocaleString()}</td>
          <td><b>{e.action}</b><div className="muted">{e.service}{e.target_type && ` · ${e.target_type} ${e.target_id}`}</div></td>
          <td>{e.actor || "—"}<div className="muted">{e.ip}</div></td><td><code className="break-all text-xs">{JSON.stringify(e.details)}</code></td></tr>
      )) : <tr><td>No entries.</td></tr>}</Table></div>}
  </>;
}

function Logs() {
  const [q, setQ] = useState<Record<string, string>>({});
  const params = new URLSearchParams(Object.entries({ limit: "200", ...q }).filter(([, v]) => v));
  const [entries, error] = useData<{ ts: number; level: string; service: string; msg: string; request_id?: string }[]>(`/api/admin/logs?${params}`);
  return <>
    <form key={JSON.stringify(q)} className="mb-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); setQ(Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>); }}>
      <select name="service" className="input w-auto" defaultValue={q.service ?? ""} aria-label="Service"><option value="">all services</option>
        {["gateway", "users", "learning", "chat", "rag", "worker"].map((s) => <option key={s}>{s}</option>)}</select>
      <select name="level" className="input w-auto" defaultValue={q.level ?? ""} aria-label="Level"><option value="">any level</option>
        {["INFO", "WARNING", "ERROR"].map((l) => <option key={l}>{l}</option>)}</select>
      <input name="request_id" className="input flex-1" defaultValue={q.request_id ?? ""} placeholder="Request ID (follows one action across services)" aria-label="Request ID" />
      <button className="btn">Show</button></form>
    {!entries ? <p className="muted">{error || "Loading…"}</p> : <div className="card font-mono text-xs">
      {entries.length ? entries.map((e, i) => (
        <div key={i} className="border-b border-border py-1 last:border-0"><span className="muted">{new Date(e.ts * 1000).toLocaleTimeString()}</span>{" "}
          <b className={e.level === "ERROR" ? "text-bad" : e.level === "WARNING" ? "text-warn" : "text-accent"}>{e.level}</b> [{e.service}] {e.msg}{" "}
          {e.request_id && e.request_id !== "-" && <><button type="button" className="muted underline" onClick={() => setQ({ request_id: e.request_id! })}>{e.request_id}</button> <TraceLink id={e.request_id} /></>}
        </div>)) : "No log lines."}</div>}
  </>;
}

const HUE: Record<string, number> = { gateway: 250, users: 200, learning: 150, chat: 30, rag: 320, worker: 0 };
type Step = { t_ms: number; latency_ms?: number | null; service?: string; operation: string; status?: string; level?: string; error?: string; detail: Record<string, unknown> };
function Trace({ id }: { id?: string }) {
  const router = useRouter();
  const [recent, rErr] = useData<{ ts: number; method: string; path: string; status: number; latency_ms: number; request_id: string }[]>(id ? null : "/api/admin/requests?limit=40");
  const [t, error] = useData<{ request_id: string; started: number; duration_ms: number; services: string[]; steps: Step[] }>(id ? `/api/admin/trace/${encodeURIComponent(id)}` : null);
  if (!id) return <>
    <form className="mb-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); router.push(`/admin/trace/${encodeURIComponent(String(new FormData(e.currentTarget).get("rid")).trim())}`); }}>
      <input name="rid" className="input flex-1" placeholder="Request ID, e.g. REQ-20261005-3f9a1c0b2e" required aria-label="Request ID" /><button className="btn btn-primary">Trace</button></form>
    <div className="card"><h3 className="font-semibold">Recent requests</h3>
      <p className="muted mb-2 text-sm">Pick one to see its path through the services, the queue, the models and the vector database.</p>
      {recent ? <Table>{recent.map((r) => <tr key={r.request_id}><td className="muted">{new Date(r.ts * 1000).toLocaleTimeString()}</td><td>{r.method} {r.path}</td>
        <td>{r.status}</td><td>{Math.round(r.latency_ms)} ms</td><td><Link href={`/admin/trace/${encodeURIComponent(r.request_id)}`}>{r.request_id}</Link></td></tr>)}</Table>
        : <p className="muted">{rErr || "Loading…"}</p>}</div>
  </>;
  const back = <p className="mb-2"><Link href="/admin/trace">← Recent requests</Link></p>;
  if (error) return <>{back}<p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p></>;
  if (!t) return <p className="muted">Loading…</p>;
  const total = Math.max(1, t.duration_ms);
  return <>{back}
    <div className="card"><h3 className="font-semibold">{t.request_id}</h3>
      <p className="muted mb-3 text-sm">{new Date(t.started * 1000).toLocaleString()} · {(t.duration_ms / 1000).toFixed(1)} s from first to last line ·{" "}
        {t.services.map((s) => <span key={s} className="mr-1 rounded-full px-2 py-0.5 text-xs text-black" style={{ background: `hsl(${HUE[s] ?? 90} 60% 88%)` }}>{s}</span>)}</p>
      <ol className="space-y-1">{t.steps.map((s, i) => {
        const left = (100 * s.t_ms) / total, dur = s.latency_ms ? (100 * s.latency_ms) / total : 0;
        const start = Math.max(0, left - dur);   // a line is written when the operation ends
        const detail = Object.entries(s.detail).filter(([k]) => k !== "path").map(([k, v]) => `${k} ${v}`).join(" · ");
        return (
          <li key={i} className={`grid gap-1 text-sm md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] ${s.status === "error" || s.level === "ERROR" ? "text-bad" : ""}`}>
            <span><span className="muted">+{(s.t_ms / 1000).toFixed(2)} s</span> <b>{s.service}</b> {s.operation}{" "}
              {s.latency_ms != null && <span className="muted">{s.latency_ms >= 1000 ? `${(s.latency_ms / 1000).toFixed(1)} s` : `${Math.round(s.latency_ms)} ms`}</span>}
              {s.error && <span className="text-bad"> {s.error}</span>}{detail && <span className="muted"> {detail}</span>}</span>
            <span className="relative h-3 rounded bg-surface-2"><span className="absolute top-0 h-3 rounded"
              style={{ left: `${start}%`, width: `${Math.max(dur, 0.6)}%`, background: `hsl(${HUE[s.service ?? ""] ?? 90} 65% 55%)` }} /></span>
          </li>
        );
      })}</ol></div>
  </>;
}

export default function AdminPage() {
  const me = useMe();
  const { section } = useParams<{ section?: string[] }>();
  const [current = "status", arg] = section ?? [];
  if (!me) return <p className="muted">Loading…</p>;
  if (!me.permissions.includes("admin:system")) return <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">Administrators only.</p>;
  const body = { status: <Status />, monitoring: <Monitoring />, queue: <Queue />, users: <Users />, tenants: <Tenants />, audit: <Audit />, logs: <Logs />,
                 trace: <Trace id={arg && decodeURIComponent(arg)} /> }[current] ?? <Status />;
  return (
    <section>
      <h1 className="mb-3 text-2xl font-semibold">Administration</h1>
      <nav aria-label="Administration" className="mb-5 flex flex-wrap gap-1 border-b border-border">
        {SECTIONS.map(([k, l]) => (
          <Link key={k} href={`/admin/${k}`} aria-current={current === k ? "page" : undefined}
                className={`rounded-t-lg px-3 py-2 text-sm hover:no-underline ${current === k ? "border-b-2 border-accent font-medium text-accent" : "text-muted hover:bg-surface-2"}`}>{l}</Link>
        ))}
      </nav>
      {body}
    </section>
  );
}
