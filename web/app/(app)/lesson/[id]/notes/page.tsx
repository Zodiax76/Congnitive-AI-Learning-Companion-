"use client";

import { useLesson } from "@/components/LessonProvider";
import { can } from "@/lib/format";
import { Markdown } from "@/lib/markdown";

// The generated report and study notes (Markdown); headings render as bold paragraphs, timestamps seek.
export default function NotesPage() {
  const { lesson, seek } = useLesson();
  if (!lesson) return null;
  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <span className="muted text-sm">Generated report &amp; study notes. Timestamps are clickable.</span>
        {can(lesson, "download") && <a className="btn" href={`/api/lessons/${lesson.id}/notes.md`}>⬇ Download</a>}
      </div>
      <div className="card"><Markdown text={lesson.notes_md.replace(/^#{1,6}\s+(.+)$/gm, "**$1**")} onLocator={seek} /></div>
    </section>
  );
}
