"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

import { ClassicLink } from "@/components/ClassicLink";
import { api } from "@/lib/api";
import { SOURCE_ICON, type Lesson } from "@/lib/types";

const LessonContext = createContext<{ lesson: Lesson | null; reload: () => void }>({ lesson: null, reload: () => {} });
export const useLesson = () => useContext(LessonContext);

// The lesson's tabs: Overview and Chat live here; the others open in the classic interface until they move.
const TABS: { slug: string; label: string; classic?: boolean }[] = [
  { slug: "", label: "Overview" },
  { slug: "chat", label: "Chat" },
  { slug: "chapters", label: "Chapters", classic: true },
  { slug: "notes", label: "Notes", classic: true },
  { slug: "glossary", label: "Glossary", classic: true },
  { slug: "graph", label: "Knowledge graph", classic: true },
  { slug: "quiz", label: "Quiz", classic: true },
  { slug: "cards", label: "Flashcards", classic: true },
  { slug: "report", label: "Report", classic: true },
];

export function LessonProvider({ children }: { children: ReactNode }) {
  const { id } = useParams<{ id: string }>();
  const path = usePathname();
  const [lesson, setLesson] = useState<Lesson | null>(null);
  const [error, setError] = useState("");
  const reload = useCallback(() => {
    api<Lesson>(`/api/lessons/${id}`).then(setLesson).catch((e) => setError(e.message));
  }, [id]);
  useEffect(reload, [reload]);

  const current = path.split("/")[3] ?? "";
  return (
    <LessonContext.Provider value={{ lesson, reload }}>
      <Link href="/library" className="text-sm">← Library</Link>
      {error && <p role="alert" className="mt-3 rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {lesson && (
        <>
          <h1 className="mt-1 text-2xl font-semibold">{lesson.title}</h1>
          <p className="muted mb-3 text-sm">
            {SOURCE_ICON[lesson.source_type]} {lesson.source_type}
            {lesson.difficulty && ` · ${lesson.difficulty}`}
            {lesson.study_minutes && ` · ~${lesson.study_minutes} min`}
          </p>
          <nav aria-label="Lesson" className="mb-5 flex flex-wrap gap-1 border-b border-border">
            {TABS.map((t) => t.classic
              ? <ClassicLink key={t.slug} href={`/#/lesson/${lesson.id}/${t.slug}`}
                   className="rounded-t-lg px-3 py-2 text-sm text-muted hover:bg-surface-2 hover:no-underline">{t.label}</ClassicLink>
              : <Link key={t.slug} href={`/lesson/${lesson.id}${t.slug ? `/${t.slug}` : ""}`} aria-current={current === t.slug ? "page" : undefined}
                      className={`rounded-t-lg px-3 py-2 text-sm hover:no-underline ${current === t.slug ? "border-b-2 border-accent font-medium text-accent" : "text-muted hover:bg-surface-2"}`}>{t.label}</Link>)}
          </nav>
          {children}
        </>
      )}
    </LessonContext.Provider>
  );
}
