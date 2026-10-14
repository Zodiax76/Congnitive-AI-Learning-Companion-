// The shapes the pages use, as the API returns them (services/*/app.py).

export interface Me {
  id: number;
  username: string;
  display_name: string;
  roles: string[];
  permissions: string[];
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
  access: string;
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
  };
  concept_mastery: { term: string; mastery: number | null }[];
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
