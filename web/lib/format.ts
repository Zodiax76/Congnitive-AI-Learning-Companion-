import type { Lesson, LessonSummary, Perm, Item } from "@/lib/types";

// Small display helpers shared by the pages, as in the classic interface (static/app.js).

/** 75 → "1:15", 3725 → "1:02:05". */
export function fmtTime(seconds: number): string {
  const s = Math.floor(seconds);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** A lesson's length for its card: the recording's duration or the document's pages. */
export function sourceLength(l: LessonSummary): string {
  if (l.source?.duration) return fmtTime(l.source.duration);
  if (l.source?.pages) return plural(l.source.pages, "page");
  return "";
}

/** "3:10–7:45", or one time when the range has no end. */
export const timeRange = (a: number, b?: number | null) => (b != null && b !== a ? `${fmtTime(a)}–${fmtTime(b)}` : fmtTime(a));

export const bytes = (n: number) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} kB`;

/** A link taken from the source (a channel, the video's page) only when it is a web address, never javascript: etc. */
export const safeUrl = (u?: string | null) => (u && /^https?:\/\//i.test(u) ? u : "");

/** The engine that analysed a lesson, as a badge: the local model or the offline fallback (classic engineBadge). */
export const ENGINE_LABEL: Record<string, string> = { ollama: "Local AI", offline: "Offline" };
export const engineClass = (e: string) =>
  `rounded-md px-1.5 py-0.5 text-xs font-semibold ${e === "ollama" ? "bg-good-bg text-good" : "bg-warn-bg text-warn"}`;

// What a share allows (services/learning: Access). The owner can do everything; anyone else has the permissions and
// items their share names. A tab shows only when everything it needs is shared, as in the classic interface.
export const can = (l: Lesson, perm: Perm) => l.access === "owner" || l.perms.includes(perm);
export const has = (l: Lesson, item: Item) => l.access === "owner" || l.items.includes(item);

const TAB_NEEDS: Record<string, (Perm | Item)[]> = {
  "": [], chat: ["lecture", "interact"], quiz: ["quiz", "interact"], cards: ["flashcards", "interact"],
  chapters: ["summary"], structure: ["lecture"], notes: ["notes"], glossary: ["summary"], graph: ["graph"],
  adaptive: ["quiz", "interact"], explain: ["summary", "interact"], report: ["report"], share: ["reshare"],
};
const PERMS: readonly string[] = ["view", "interact", "copy", "download", "reshare", "edit"];

export const tabAllowed = (l: Lesson, tab: string) =>
  (TAB_NEEDS[tab] ?? []).every((n) => (PERMS.includes(n) ? can(l, n as Perm) : has(l, n as Item)));

export const QTYPE_LABEL: Record<string, string> = {
  mcq: "Multiple choice", true_false: "True / false", fill_blank: "Fill in the blank", short_answer: "Short answer",
  scenario: "Scenario", conceptual: "Conceptual", application: "Application",
};

export const PERM_LABEL: Record<Perm, string> = { view: "View", interact: "Interact", copy: "Copy", download: "Download", reshare: "Reshare", edit: "Edit" };
export const ITEM_LABEL: Record<Item, string> = { lecture: "Lecture", summary: "Summaries", notes: "Notes", report: "Report", flashcards: "Flashcards", quiz: "Quiz", graph: "Knowledge graph" };
export const ACCESS_LABEL: Record<string, string> = { owner: "Owner", edit: "Can edit", reshare: "Can reshare", view: "View only" };
export const shareSummary = (g: { items: Item[]; perms: Perm[] }) =>
  `${g.items.length === Object.keys(ITEM_LABEL).length ? "Everything" : g.items.map((i) => ITEM_LABEL[i]).join(", ")} · ${g.perms.map((p) => PERM_LABEL[p]).join(", ")}`;


/** A Unix time as "45s ago", "12 min ago", "3 h ago", "2 d ago". */
export function ago(t?: number | null): string {
  if (!t) return "never";
  const s = Math.round(Date.now() / 1000 - t);
  return s < 90 ? `${s}s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
}
