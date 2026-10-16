import { Fragment, type ReactNode } from "react";

// A small Markdown renderer for model answers: paragraphs, "- " and "1. " lists, **bold**, *italic*, and locators
// such as [12:30] or [p. 4] shown as chips. It builds React elements and never sets HTML, so nothing in an answer
// can inject markup or script.

const INLINE = /(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|\[(?:\d{1,2}:\d{2}(?::\d{2})?|p\. ?\d+|S\d+)\])/g;

function inline(text: string, onLocator?: (loc: string) => void): ReactNode[] {
  return text.split(INLINE).filter(Boolean).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.length > 2 && part.startsWith("*") && part.endsWith("*")) return <em key={i}>{part.slice(1, -1)}</em>;
    if (/^\[(?:\d|p\.|S\d)/.test(part)) {
      const loc = part.slice(1, -1);
      return onLocator && !loc.startsWith("S")
        ? <button key={i} type="button" onClick={() => onLocator(part)}
                  className="mx-0.5 rounded bg-accent-2 px-1 text-xs text-accent hover:underline">{loc}</button>
        : <span key={i} className="mx-0.5 rounded bg-accent-2 px-1 text-xs text-accent">{loc}</span>;
    }
    return <Fragment key={i}>{part}</Fragment>;
  });
}

/** One line of text with bold, italic and locator chips, for questions, answers and card faces. */
export function Inline({ text, onLocator }: { text: string; onLocator?: (loc: string) => void }) {
  return <>{inline(text, onLocator)}</>;
}

export function Markdown({ text, className = "", onLocator }: { text: string; className?: string;
                                                                   onLocator?: (loc: string) => void }) {
  const blocks = text.replace(/\r/g, "").split(/\n{2,}/);
  return (
    <div className={`space-y-2 ${className}`}>
      {blocks.map((block, b) => {
        const lines = block.split("\n").filter((l) => l.trim());
        if (lines.length && lines.every((l) => /^\s*[-*•]\s+/.test(l))) {
          return <ul key={b} className="list-disc space-y-1 pl-5">
            {lines.map((l, i) => <li key={i}>{inline(l.replace(/^\s*[-*•]\s+/, ""), onLocator)}</li>)}</ul>;
        }
        if (lines.length && lines.every((l) => /^\s*\d+[.)]\s+/.test(l))) {
          return <ol key={b} className="list-decimal space-y-1 pl-5">
            {lines.map((l, i) => <li key={i}>{inline(l.replace(/^\s*\d+[.)]\s+/, ""), onLocator)}</li>)}</ol>;
        }
        return <p key={b}>{lines.map((l, i) => <Fragment key={i}>{i > 0 && <br />}{inline(l, onLocator)}</Fragment>)}</p>;
      })}
    </div>
  );
}
