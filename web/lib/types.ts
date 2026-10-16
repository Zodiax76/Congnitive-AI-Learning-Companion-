// The shapes the pages use, as the API returns them (services/*/app.py).

export interface Me {
  id: number;
  username: string;
  display_name: string;
  roles: string[];
  permissions: string[];
  tenant?: { name: string };
  bio?: string;
  institution?: string;
  course?: string;
  interests?: string[];
  profile_visibility?: "everyone" | "connections";
}

export interface LessonSummary {
  id: number;
  title: string;
  source_type: "youtube" | "audio" | "video" | "pdf" | "text" | "sample";
  status: string;
  status_detail: string | null;
  engine: string | null;
  owner: string;
  mine: boolean;
  topics: string[];
  difficulty: string | null;
  study_minutes: number | null;
  mastery: number | null;
  access: "owner" | "edit" | "reshare" | "view";
  source: { thumbnail?: string; duration?: number; pages?: number; channel?: string };
}

export interface Concept {
  term: string;
  definition: string;
  loc: string;
  importance?: number;
}

export interface Lesson extends LessonSummary {
  analysis: {
    executive_summary?: string;
    summary?: string;
    concepts: Concept[];
    key_takeaways?: string[];
    topics?: string[];
    sections: Chapter[];
    difficulty?: string;
    difficulty_reason?: string;
    prerequisites?: string[];
    detailed_summary?: { concept: string; text: string }[];
    glossary?: { term: string; definition: string; loc?: string; first_mention?: string; related?: string[] }[];
    relations?: unknown[];
  };
  source_ref: string;
  notes_md: string;
  source_meta: SourceMeta;
  segments: Segment[];
  structure?: { segmentation?: string; sections?: { start?: number | null; end?: number | null; title: string }[] };
  concept_mastery: { term: string; mastery: number | null }[];
  quiz: Question[];
  flashcard_count: number;
  perms: Perm[];
  items: Item[];
}

/** What a share lets someone do, and which parts of the study kit it covers (services/learning: PERMS, ITEMS). */
export type Perm = "view" | "interact" | "copy" | "download" | "reshare" | "edit";
export type Item = "lecture" | "summary" | "notes" | "report" | "flashcards" | "quiz" | "graph";

export interface Chapter {
  id?: string;
  title: string;
  question_count?: number;
  card_count?: number;
  summary?: string;
  points: string[];
  concepts?: string[];
  loc?: string;
  end_loc?: string;
}

/** One line of a transcript (start in seconds) or one block of a PDF page (services/learning: segments). */
export interface Segment {
  text: string;
  start?: number | null;
  speaker?: string | null;
  turn?: number;
  page?: number;
  page_label?: string;
  kind?: string;
  method?: string;
  level?: number;
  items?: string[];
  ordered?: boolean;
  rows?: (string | null)[][];
  caption?: string;
  confidence?: number;
}

/** What was learnt about the source while ingesting it (lessons.source_meta); only the fields the pages show. */
export interface SourceMeta {
  embeddable?: boolean;
  channel?: string;
  upload_date?: string;
  duration?: number;
  filename?: string;
  pages?: number;
  author?: string;
  url?: string;
  transcript_source?: string;
  chapters?: { start: number; title: string }[];
  channel_url?: string;
  description?: string;
  captions?: { chosen?: { language: string; generated: boolean; translated_to?: string | null } | null };
  transcription?: { model?: string; engine?: string; language?: string; language_probability?: number };
  speech?: { speakers?: string[]; speaker_turns?: number; speaker_source?: string };
  container_long?: string;
  video?: { codec: string; width: number; height: number; fps?: number };
  audio?: { codec: string; sample_rate: number; channels: number };
  size_bytes?: number;
  title?: string;
  text_pages?: number;
  ocr_pages?: number[];
  ocr_confidence?: number;
  structure?: { blocks?: Record<string, number>; running_headers_removed?: string[] };
  words?: number;
}

export interface Question {
  id: number;
  concept: string;
  question: string;
  options: string[];
  bloom: string;
  qtype: "mcq" | "true_false" | "fill_blank" | "short_answer" | "scenario" | "conceptual" | "application";
  difficulty: string;
  chapter_id: string | null;
  loc: string | null;
}

export interface AttemptResult {
  correct: boolean;
  score: number;
  answer_index: number;
  answer_text: string;
  explanation: string;
  feedback?: string;
}

export interface Card {
  id: number;
  lesson_id?: number;
  concept: string;
  front: string;
  back: string;
  bloom: string | null;
  loc: string | null;
}

export interface DeckStats {
  due_reviews: number;
  new: number;
  learning: number;
  young: number;
  mastered: number;
  retention: number | null;
  window_days: number;
  forecast?: number[];
}

export interface YouTubePreview {
  title: string;
  channel?: string;
  duration?: number;
  upload_date?: string;
  thumbnail?: string;
  chapters?: unknown[];
  embeddable?: boolean;
  captions?: { checked?: boolean; tracks: unknown[];
               chosen?: { language: string; generated: boolean; translated_to?: string | null } | null };
}

export interface Source {
  n: number;
  loc: string;
  span: string;
  topic?: string | null;
  timestamp_start?: number | null;
  page?: number | null;
  cited?: boolean;
}

export interface HookRun {
  stage: string;
  hook: string;
  ms: number;
  note?: string;
  error?: string;
}

export interface ProposedAction {
  tool: string;
  args: Record<string, string>;
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  sources?: Source[];
  covered?: boolean | null;
  related?: string[];
  intent?: string | null;
  hooks?: HookRun[];
  flags?: string[];
  proposed_actions?: ProposedAction[];
  metrics?: Record<string, number | boolean | null>;
}

export interface ChatReply extends ChatTurn {
  reply: string;
  engine: string;
}

export const SOURCE_ICON: Record<string, string> = {
  youtube: "▶️", audio: "🎧", video: "🎬", pdf: "📄", text: "📝", sample: "✨",
};
