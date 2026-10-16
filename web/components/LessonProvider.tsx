"use client";

import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { SourceDetails, SourcePanel, type Seeker } from "@/components/SourcePanel";
import { api } from "@/lib/api";
import { ACCESS_LABEL, ENGINE_LABEL, can, engineClass, fmtTime, has, shareSummary, tabAllowed } from "@/lib/format";
import { SOURCE_ICON, type Lesson } from "@/lib/types";

const LessonContext = createContext<{ lesson: Lesson | null; reload: () => void; seek: (loc: string) => void }>({
  lesson: null, reload: () => {}, seek: () => {},
});
export const useLesson = () => useContext(LessonContext);

// The lesson's tabs, in the classic order. A tab shows only when the share covers what it needs (lib/format
// tabAllowed). The source (player and transcript) stays beside them, and a locator on any tab seeks it.
const TABS: { slug: string; label: string }[] = [
  { slug: "", label: "Overview" }, { slug: "chapters", label: "Chapters" }, { slug: "structure", label: "Structure" },
  { slug: "notes", label: "Notes" }, { slug: "glossary", label: "Glossary" }, { slug: "graph", label: "Knowledge graph" },
  { slug: "chat", label: "Chat" }, { slug: "quiz", label: "Quiz" }, { slug: "adaptive", label: "Adaptive" },
  { slug: "cards", label: "Flashcards" }, { slug: "explain", label: "Explain it back" },
  { slug: "report", label: "Report & export" }, { slug: "share", label: "Share" },
];

function Actions({ lesson, reload }: { lesson: Lesson; reload: () => void }) {
  const router = useRouter();
  const [error, setError] = useState("");
  const run = (fn: () => Promise<unknown>) => { setError(""); return fn().catch((e) => setError(e.message)); };
  const ready = lesson.status === "ready";
  return (
    <div className="flex flex-wrap items-center gap-2">
      {ready && can(lesson, "download") && has(lesson, "summary") && <a className="btn" href={`/api/lessons/${lesson.id}/study-guide.pdf`}>⬇ Study guide</a>}
      {ready && can(lesson, "download") && has(lesson, "report") && <a className="btn" href={`/api/lessons/${lesson.id}/report.pdf`}>⬇ PDF report</a>}
      {ready && !lesson.mine && can(lesson, "copy") && (
        <button className="btn" title="Copy what's shared with you into your own library" onClick={() => run(async () => {
          const r = await api<{ id: number }>(`/api/lessons/${lesson.id}/copy`, { method: "POST" });
          router.push(`/lesson/${r.id}`);
        })}>⧉ Copy to my library</button>
      )}
      {can(lesson, "edit") && <>
        <button className="btn" onClick={() => run(async () => {
          const title = prompt("New title", lesson.title);
          if (!title || title === lesson.title) return;
          await api(`/api/lessons/${lesson.id}`, { method: "PUT", json: { title } });
          reload();
        })}>✎ Rename</button>
        <button className="btn" title="Run extraction and analysis again" onClick={() => run(async () => {
          await api(`/api/lessons/${lesson.id}/regenerate`, { method: "POST" });
          reload();
        })}>↻ Regenerate</button>
      </>}
      {lesson.access === "owner" && (
        <button className="btn btn-danger" onClick={() => run(async () => {
          if (!confirm(`Delete “${lesson.title}” and all its notes, quizzes and progress?`)) return;
          await api(`/api/lessons/${lesson.id}`, { method: "DELETE" });
          router.push("/library");
        })}>Delete</button>
      )}
      {error && <span role="alert" className="text-sm text-bad">{error}</span>}
    </div>
  );
}

export function LessonProvider({ children }: { children: ReactNode }) {
  const { id } = useParams<{ id: string }>();
  const path = usePathname();
  const params = useSearchParams();
  const router = useRouter();
  const [lesson, setLesson] = useState<Lesson | null>(null);
  const [error, setError] = useState("");
  const source = useRef<Seeker>(null);
  const reload = useCallback(() => {
    api<Lesson>(`/api/lessons/${id}`).then((l) => { setLesson(l); setError(""); }).catch((e) => setError(e.message));
  }, [id]);
  useEffect(reload, [reload]);
  // a lesson being analysed moves on by itself
  const pending = lesson != null && lesson.status !== "ready" && lesson.status !== "failed";
  useEffect(() => {
    if (!pending) return;
    const timer = setInterval(reload, 5000);
    return () => clearInterval(timer);
  }, [pending, reload]);
  const seek = useCallback((loc: string) => source.current?.seek(loc), []);

  const current = path.split("/")[3] ?? "";
  const ready = lesson?.status === "ready";
  const youtube = lesson?.source_type === "youtube";
  // a link to a moment or a page (/lesson/7?t=750, ?page=4) seeks there once the lesson is ready; YouTube's embed
  // needs a moment before it takes commands. The parameter then leaves the URL, so a reload doesn't jump again.
  useEffect(() => {
    const t = params.get("t"), page = params.get("page");
    if (!ready || (t == null && page == null)) return;
    const timer = setTimeout(() => {
      if (page != null && /^\d+$/.test(page)) seek(`p. ${page}`);
      else if (t != null && /^\d+(\.\d+)?$/.test(t)) seek(fmtTime(+t));
      const rest = new URLSearchParams(params);
      rest.delete("t");
      rest.delete("page");
      router.replace(`${path}${rest.size ? `?${rest}` : ""}`, { scroll: false });
    }, youtube ? 1500 : 0);
    return () => clearTimeout(timer);
  }, [ready, youtube, params, path, router, seek]);
  // a tab the share doesn't cover (opened by a link or the URL) falls back to the overview, as in the classic interface
  const allowed = !lesson || tabAllowed(lesson, current);
  useEffect(() => {
    if (ready && !allowed) router.replace(`/lesson/${id}${params.size ? `?${params}` : ""}`);
  }, [ready, allowed, id, params, router]);
  return (
    <LessonContext.Provider value={{ lesson, reload, seek }}>
      <Link href="/library" className="text-sm">← Library</Link>
      {error && <p role="alert" className="mt-3 rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {lesson && (
        <>
          <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
            <div>
              <h1 className="mt-1 text-2xl font-semibold">{lesson.title}</h1>
              <p className="muted text-sm">
                {SOURCE_ICON[lesson.source_type]} {lesson.source_type}
                {!lesson.mine && <> · shared by {lesson.owner} · <span className="chip" title={shareSummary(lesson)}>{ACCESS_LABEL[lesson.access]}</span></>}
                {lesson.difficulty && ` · ${lesson.difficulty}`}
                {lesson.study_minutes && ` · ~${lesson.study_minutes} min`}
                {ready && lesson.engine && <> · <span className={engineClass(lesson.engine)}>{ENGINE_LABEL[lesson.engine] ?? lesson.engine}</span></>}
              </p>
            </div>
            <Actions lesson={lesson} reload={reload} />
          </div>
          {lesson.status === "failed" && <div role="alert" className="card bg-bad-bg text-bad"><b>Processing failed.</b> {lesson.status_detail}</div>}
          {pending && <div className="card" role="status"><b>{lesson.status}…</b> <span className="muted">{lesson.status_detail || "Queued"}</span></div>}
          {!ready && <SourceDetails lesson={lesson} open className="card mt-3 text-sm" />}
          {lesson.status === "ready" && (
            <div className="grid gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
              <div><SourcePanel lesson={lesson} ref={source} /></div>
              <div className="min-w-0">
                <nav aria-label="Lesson" className="mb-5 flex flex-wrap gap-1 border-b border-border">
                  {TABS.filter((t) => tabAllowed(lesson, t.slug)).map((t) => (
                    <Link key={t.slug} href={`/lesson/${lesson.id}${t.slug ? `/${t.slug}` : ""}`} aria-current={current === t.slug ? "page" : undefined}
                          className={`rounded-t-lg px-3 py-2 text-sm hover:no-underline ${current === t.slug ? "border-b-2 border-accent font-medium text-accent" : "text-muted hover:bg-surface-2"}`}>{t.label}</Link>
                  ))}
                </nav>
                {allowed && children}
              </div>
            </div>
          )}
        </>
      )}
    </LessonContext.Provider>
  );
}
