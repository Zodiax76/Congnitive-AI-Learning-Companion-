import { Fragment, type ReactNode } from "react";

// A small Markdown renderer for model answers and notes, ported from the classic md() (static/app.js): # to ####
// headings, "> " quotes, ``` code blocks, "- " and "1. " lists (one may start right after a paragraph line),
// `code`, **bold**, *italic* and _italic_, and locators such as [12:30] or [p. 4] shown as chips, inside bold and
// headings too. It builds React elements and never sets HTML, so nothing in an answer can inject markup or script.

type Step = (s: string) => ReactNode[];

const LOCATOR = /(\[(?:\d{1,2}:\d{2}(?::\d{2})?|p\. ?\d+|S\d+)\])/;

/** Split on a pattern with one capture group: the captured parts are wrapped, the parts between go on to `rest`. */
const rule = (re: RegExp, wrap: (inner: ReactNode[]) => ReactNode, inner: Step, rest: Step): Step => (s) =>
  s.split(re).map((part, i) => <Fragment key={i}>{i % 2 ? wrap(inner(part)) : rest(part)}</Fragment>);

function inline(text: string, onLocator?: (loc: string) => void): ReactNode[] {
  const locators: Step = (s) => s.split(LOCATOR).map((part, i) => {
    if (!(i % 2)) return part;
    const loc = part.slice(1, -1);
    return onLocator && !loc.startsWith("S")
      ? <button key={i} type="button" onClick={() => onLocator(part)} title={loc.startsWith("p") ? `Open page ${loc.replace(/\D/g, "")}` : `Jump to ${loc}`}
                className="mx-0.5 rounded bg-accent-2 px-1 text-xs text-accent hover:underline">{loc}</button>
      : <span key={i} className="mx-0.5 rounded bg-accent-2 px-1 text-xs text-accent">{loc}</span>;
  });
  const under = rule(/(?<=^|[\s(])_([^_\s][^_]*)_(?=[\s).,!?:;]|$)/, (c) => <em>{c}</em>, locators, locators);
  const star = rule(/(?<=^|[\s(])\*([^*\s][^*]*)\*(?=[\s).,!?:;]|$)/, (c) => <em>{c}</em>, under, under);
  const bold = rule(/\*\*([^*]+)\*\*/, (c) => <strong>{c}</strong>, star, star);
  const code = rule(/`([^`]+)`/, (c) => <code className="rounded bg-surface-2 px-1 text-[0.9em]">{c}</code>, (s) => [s], bold);
  return code(text);
}

/** One line of text with bold, italic and locator chips, for questions, answers and card faces. */
export function Inline({ text, onLocator }: { text: string; onLocator?: (loc: string) => void }) {
  return <>{inline(text, onLocator)}</>;
}

const HEADING = ["text-xl font-semibold", "text-lg font-semibold", "font-semibold", "text-sm font-semibold"];

export function Markdown({ text, className = "", onLocator }: { text: string; className?: string;
                                                                   onLocator?: (loc: string) => void }) {
  // Line by line, as md() does: a paragraph gathers lines until a blank line or a line of another kind.
  const out: ReactNode[] = [];
  let list = null as { kind: "ul" | "ol"; items: string[] } | null, para: string[] = [], code: string[] | null = null;
  const flush = () => { if (para.length) out.push(<p key={out.length}>{inline(para.join(" "), onLocator)}</p>); para = []; };
  const close = () => {
    if (list) {
      const L = list.kind;
      out.push(<L key={out.length} className={`${L === "ol" ? "list-decimal" : "list-disc"} space-y-1 pl-5`}>
        {list.items.map((t, i) => <li key={i}>{inline(t, onLocator)}</li>)}</L>);
    }
    list = null;
  };
  const pre = (lines: string[]) => out.push(
    <pre key={out.length} className="overflow-x-auto rounded-lg bg-surface-2 p-3 text-sm"><code>{lines.join("")}</code></pre>);
  for (const line of text.replace(/\r/g, "").split("\n")) {
    if (/^```/.test(line)) {
      flush(); close();
      if (code) { pre(code); code = null; } else code = [];
      continue;
    }
    if (code) { code.push(line + "\n"); continue; }
    let m: RegExpMatchArray | null;
    if ((m = line.match(/^(#{1,4})\s+(.*)/))) {
      flush(); close();
      const H = `h${m[1].length}` as "h1" | "h2" | "h3" | "h4";
      out.push(<H key={out.length} className={HEADING[m[1].length - 1]}>{inline(m[2], onLocator)}</H>);
    } else if ((m = line.match(/^>\s?(.*)/))) {
      flush(); close();
      out.push(<blockquote key={out.length} className="muted rounded-r-lg border-l-[3px] border-accent bg-surface-2 px-3 py-1.5">
        {inline(m[1], onLocator)}</blockquote>);
    } else if ((m = line.match(/^\s*[-*•]\s+(.*)/)) || (m = line.match(/^\s*\d+[.)]\s+(.*)/))) {
      flush();
      const kind = /^\s*\d/.test(line) ? "ol" : "ul";
      if (list?.kind !== kind) { close(); list = { kind, items: [] }; }
      list.items.push(m[1]);
    } else if (!line.trim()) { flush(); close(); }
    else { close(); para.push(line); }
  }
  flush(); close();
  if (code) pre(code);
  return <div className={`space-y-2 ${className}`}>{out}</div>;
}
