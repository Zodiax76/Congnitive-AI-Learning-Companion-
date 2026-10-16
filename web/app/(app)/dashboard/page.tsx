"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { Forecast } from "@/components/Flashcards";
import { Meter } from "@/components/People";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";

// The learner's dashboard (GET /api/dashboard, /api/progress): headline tiles, what to revise, weak concepts,
// recent activity and the analytics behind them, and an AI learning report on request.

type Level = { answered: number; accuracy: number; difficulty?: string; bloom?: string };
type Dash = {
  tiles: { lectures: number; study_hours: number; quiz_accuracy: number | null; quiz_answers: number; flashcard_retention: number | null;
           topics_completed: number; topics_total: number; reviews_due: number };
  recommended: { kind: string; text: string; href?: string }[];
  weak_concepts: { term: string; lesson: string; lesson_id: number; weakest?: string; days_since?: number | null; mastery: number }[];
  recent_lectures: { id: number; title: string; last_active?: number; mastery: number | null }[];
  recent_quizzes: { lesson_id: number; title: string; day: string; correct: number; answered: number; accuracy: number }[];
  upcoming_reviews: { due_now: number; forecast: { count: number }[] };
  learning_progress: { id: number; title: string; topics_completed: number; topics: number; mastery: number | null }[];
  analytics: {
    learning_time: { day: string; minutes: number }[];
    consistency: { active_days: number; window_days: number; streak: number; longest_streak: number; score: number; days: { day: string; active: boolean }[] };
    quiz_accuracy: { week: string; accuracy: number | null; answered: number }[];
    difficulty: Level[]; cognitive: Level[];
    retention: { retention: number | null; success_rate: number | null; scheduled_reviews: number; states: Record<string, number>;
                 weekly: { week: string; retention: number | null; reviews: number }[] };
    revision: { reviews: number; review_days: number; per_review_day: number; reviews_per_card: number };
    topic_completion: { completed: number; total: number };
  };
};
type Progress = { concepts: { term: string; lesson: string; lesson_id: number; mastery: number }[] };
type Coach = { headline: string; strengths: string[]; weak_areas: string[]; recommendations: string[] };

const pct = (v: number | null | undefined) => (v == null ? "–" : `${v}%`);
const day = (d: string) => new Date(`${d}T12:00:00`).toLocaleDateString([], { weekday: "short", day: "numeric" });
const href = (h: string) => h.replace(/^#/, "");   // the API still names classic routes (#/lesson/3/quiz)
const LEVEL: Record<string, string> = { easy: "Easy", medium: "Medium", hard: "Hard", expert: "Expert", remember: "Remember", understand: "Understand",
  apply: "Apply", analyze: "Analyze", evaluate: "Evaluate", create: "Create" };

const Card = ({ title, sub, children }: { title: string; sub?: string; children: ReactNode }) => (
  <div className="card"><h3 className="font-semibold">{title}</h3>{sub && <p className="muted mb-2 text-sm">{sub}</p>}<div className="mt-2">{children}</div></div>
);
const Empty = ({ children }: { children: ReactNode }) => <p className="muted py-3 text-center text-sm">{children}</p>;
const Kv = ({ rows }: { rows: [string, ReactNode][] }) => (
  <dl className="mb-2 grid grid-cols-2 gap-2 sm:grid-cols-4">{rows.map(([k, v]) => (
    <div key={k} className="rounded-lg bg-surface-2 px-2 py-1.5"><dt className="muted text-xs">{k}</dt><dd className="font-semibold">{v}</dd></div>))}</dl>
);
function Bars({ rows, max }: { rows: { label: string; value: number | null; unit: string }[]; max?: number }) {
  const top = max ?? Math.max(1, ...rows.map((r) => r.value ?? 0));
  return (
    <div className="flex h-24 items-end gap-px" role="img" aria-label={rows.map((r) => `${r.label}: ${r.value ?? "–"}${r.unit}`).join(", ")}>
      {rows.map((r, i) => <div key={i} className="flex-1 rounded-t bg-accent" title={`${r.label}: ${r.value ?? "–"}${r.unit}`}
                                style={{ height: `${(100 * (r.value ?? 0)) / top}%`, minHeight: r.value ? 2 : 0 }} />)}
    </div>
  );
}
const Levels = ({ rows, keyName }: { rows: Level[]; keyName: "difficulty" | "bloom" }) => rows.length ? (
  <ul className="space-y-2">{rows.map((r) => (
    <li key={r[keyName]} className="grid grid-cols-[1fr_2fr_auto] items-center gap-2 text-sm">
      <span>{LEVEL[r[keyName]!] ?? r[keyName]} <span className="muted">· {r.answered}</span></span><Meter value={r.accuracy} /><b>{r.accuracy}%</b></li>))}</ul>
) : <Empty>Answer some quiz questions to see this.</Empty>;

function Row({ children, right }: { children: ReactNode; right?: ReactNode }) {
  return <li className="flex items-center justify-between gap-3 border-b border-border py-2 last:border-0"><div className="min-w-0">{children}</div>{right}</li>;
}

export default function DashboardPage() {
  const [d, setD] = useState<Dash | null>(null);
  const [p, setP] = useState<Progress | null>(null);
  const [coach, setCoach] = useState<Coach | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([api<Dash>("/api/dashboard"), api<Progress>("/api/progress")]).then(([dd, pp]) => { setD(dd); setP(pp); }).catch((e) => setError(e.message));
  }, []);
  const report = async () => {
    setBusy(true);
    try { setCoach(await api<Coach>("/api/progress/report", { method: "POST" })); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  if (!d || !p) return <p className="muted">{error || "Loading…"}</p>;
  const t = d.tiles, a = d.analytics, c = a.consistency;
  const tiles: [ReactNode, string, ReactNode?][] = [
    [t.lectures, "Lectures"], [t.study_hours, "Study hours", `${a.learning_time.reduce((s, x) => s + x.minutes, 0).toFixed(0)} min in 30 days`],
    [pct(t.quiz_accuracy), "Quiz accuracy", `${t.quiz_answers} answers`], [pct(t.flashcard_retention), "Flashcard retention", `${a.retention.scheduled_reviews} scheduled reviews`],
    [<>{t.topics_completed}<span className="muted text-sm"> / {t.topics_total}</span></>, "Topics completed"],
    [t.reviews_due, "Reviews due", <Link key="r" href="/review">Review now →</Link>],
  ];

  return (
    <section className="space-y-4">
      <h1 className="text-2xl font-semibold">Dashboard</h1>
      {error && <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        {tiles.map(([v, l, sub]) => <div key={l} className="card p-4"><div className="text-2xl font-semibold">{v}</div><div>{l}</div>{sub && <div className="muted text-sm">{sub}</div>}</div>)}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Recommended revision">{d.recommended.length ? <ul>{d.recommended.map((r, i) => <Row key={i}>{r.href ? <Link href={href(r.href)}>{r.text}</Link> : r.text}</Row>)}</ul>
          : <Empty>Nothing to revise right now. Add a lesson or take a quiz.</Empty>}</Card>
        <Card title="Weak concepts" sub="Under 60% mastery, weakest first.">{d.weak_concepts.length ? <ul>{d.weak_concepts.map((w) => (
          <Row key={`${w.lesson_id}-${w.term}`} right={<div className="w-2/5"><Meter value={w.mastery} /><div className="muted text-right text-xs">{w.mastery}%</div></div>}>
            <b>{w.term}</b><div className="muted text-sm"><Link href={`/lesson/${w.lesson_id}`}>{w.lesson}</Link>{w.weakest && ` · weakest in ${w.weakest}`}
              {w.days_since != null && ` · ${w.days_since ? `${w.days_since} d ago` : "today"}`}</div></Row>))}</ul> : <Empty>No weak concepts.</Empty>}</Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Recent lectures">{d.recent_lectures.length ? <ul>{d.recent_lectures.map((l) => (
          <Row key={l.id} right={<div className="w-1/3"><Meter value={l.mastery} /></div>}><Link href={`/lesson/${l.id}`}>{l.title}</Link>
            <div className="muted text-sm">{l.last_active ? `studied ${ago(l.last_active)}` : "not studied yet"}</div></Row>))}</ul> : <Empty>No lectures yet.</Empty>}</Card>
        <Card title="Recent quizzes">{d.recent_quizzes.length ? <ul>{d.recent_quizzes.map((q, i) => (
          <Row key={i} right={<b>{q.accuracy}%</b>}><Link href={`/lesson/${q.lesson_id}/quiz`}>{q.title}</Link>
            <div className="muted text-sm">{day(q.day)} · {q.correct}/{q.answered} right</div></Row>))}</ul> : <Empty>No quizzes taken yet.</Empty>}</Card>
        <Card title="Upcoming reviews" sub={`${d.upcoming_reviews.due_now} due now (new cards included); reviewed cards coming due:`}>
          <Forecast days={d.upcoming_reviews.forecast.map((f) => f.count)} /></Card>
      </div>
      <Card title="Learning progress">{d.learning_progress.length ? <ul>{d.learning_progress.map((l) => (
        <Row key={l.id} right={<div className="flex w-1/2 items-center gap-2"><span className="muted whitespace-nowrap text-sm">{l.topics_completed}/{l.topics} topics</span>
          <div className="flex-1"><Meter value={l.mastery} /></div></div>}><Link href={`/lesson/${l.id}`}>{l.title}</Link></Row>))}</ul> : <Empty>No lessons yet.</Empty>}</Card>

      <h2 className="pt-2 text-xl font-semibold">Analytics</h2>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Learning time · 30 days">
          <Bars rows={a.learning_time.map((x) => ({ label: x.day, value: x.minutes, unit: " min" }))} />
          <div className="muted flex justify-between text-sm"><span>{day(a.learning_time[0].day)}</span><span>today</span></div></Card>
        <Card title="Learning consistency">
          <Kv rows={[["Active days", `${c.active_days}/${c.window_days}`], ["Streak", `${c.streak} 🔥`], ["Longest", c.longest_streak], ["Consistency", `${c.score}%`]]} />
          <div className="flex flex-wrap gap-1">{c.days.map((x) => <span key={x.day} title={x.day} className={`h-3 w-3 rounded-sm ${x.active ? "bg-accent" : "bg-surface-2"}`} />)}</div></Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Quiz accuracy · by week">
          <Bars max={100} rows={a.quiz_accuracy.map((x) => ({ label: `${x.week} (${x.answered})`, value: x.accuracy, unit: "%" }))} />
          <div className="muted flex justify-between text-sm"><span>{a.quiz_accuracy[0].week}</span><span>this week</span></div></Card>
        <Card title="Question difficulty" sub="Your latest answer to each question."><Levels rows={a.difficulty} keyName="difficulty" /></Card>
        <Card title="Cognitive level" sub="Bloom's taxonomy, latest answers."><Levels rows={a.cognitive} keyName="bloom" /></Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Flashcard retention">
          <Kv rows={[["Retention", pct(a.retention.retention)], ["All reviews", pct(a.retention.success_rate)]]} />
          <Bars max={100} rows={a.retention.weekly.map((x) => ({ label: `${x.week} (${x.reviews})`, value: x.retention, unit: "%" }))} />
          <p className="muted mt-1 text-sm">{Object.entries(a.retention.states).map(([k, v]) => `${v} ${k}`).join(" · ")}</p></Card>
        <Card title="Revision frequency">
          <Kv rows={[["Reviews · 30 d", a.revision.reviews], ["Review days", a.revision.review_days], ["Per review day", a.revision.per_review_day], ["Per card", a.revision.reviews_per_card]]} /></Card>
        <Card title="Topic completion" sub="A topic (chapter) is complete when all its key concepts are at 80%.">
          <Meter value={a.topic_completion.total ? Math.round((100 * a.topic_completion.completed) / a.topic_completion.total) : null} />
          <p className="mt-1"><b>{a.topic_completion.completed}</b> of {a.topic_completion.total} topics</p></Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Concept mastery" sub="Weakest first. Combines quiz answers (40%), explanations (40%) and flashcard recall (20%).">
          {p.concepts.length ? <ul>{p.concepts.map((x) => (
            <Row key={`${x.lesson_id}-${x.term}`} right={<div className="w-2/5"><Meter value={x.mastery} /><div className="muted text-right text-xs">{x.mastery}%</div></div>}>
              <b className="capitalize">{x.term}</b><div className="muted text-sm"><Link href={`/lesson/${x.lesson_id}`}>{x.lesson}</Link></div></Row>))}</ul>
            : <Empty>No practice yet.</Empty>}</Card>
        <div className="card">
          <div className="flex items-center justify-between"><h3 className="font-semibold">AI learning report</h3>
            <button className="btn btn-primary" disabled={busy} onClick={report}>{busy ? "Writing…" : "Generate"}</button></div>
          {!coach ? <p className="muted mt-2 text-sm">A coach&apos;s summary of your strengths, gaps and what to study next.</p> : (
            <div className="mt-2 text-sm" role="status"><b>{coach.headline}</b>
              {([["Strengths", coach.strengths], ["Needs work", coach.weak_areas], ["Next steps", coach.recommendations]] as const).filter(([, l]) => l.length).map(([h, l]) => (
                <div key={h}><h4 className="mb-1 mt-3 font-semibold">{h}</h4><ul className="list-disc pl-5">{l.map((i) => <li key={i}>{i}</li>)}</ul></div>))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
