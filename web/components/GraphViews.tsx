"use client";

import "@/app/graph.css";

import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";

import { fmtTime } from "@/lib/format";
import { graphViews } from "@/lib/graph-views";

// Mounts the classic knowledge map and network views (lib/graph-views.js) in a box. Their links into a lesson are
// followed with the router, and a timestamp or page in them seeks the lesson's player when there is one (onSeek).

type Graph = { nodes: unknown[]; edges: unknown[] };

export function GraphViews({ tree, network, intro, onSeek }: {
  tree: { lessons: unknown[]; single?: boolean };
  network: () => Promise<Graph>;
  intro: string;
  onSeek?: (loc: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const router = useRouter();
  useEffect(() => {
    if (box.current) graphViews(box.current, tree, network, intro);
  }, [tree, network, intro]);

  const onClick = (e: React.MouseEvent) => {
    const el = e.target as HTMLElement;
    const jump = el.closest<HTMLElement>("[data-jump-t], [data-jump-page], .ts");
    if (jump && onSeek) {
      const t = jump.dataset.jumpT ?? jump.dataset.t, page = jump.dataset.jumpPage ?? jump.dataset.page;
      if (t !== undefined || page !== undefined) {
        e.preventDefault();
        onSeek(t !== undefined ? fmtTime(+t) : `p. ${page}`);
        return;
      }
    }
    const a = el.closest<HTMLAnchorElement>('a[href^="/app/"]');
    if (a) {
      e.preventDefault();
      router.push(a.getAttribute("href")!.slice(4));   // the router adds the /app base path itself
    }
  };
  // delegation only: the links and buttons inside handle the keyboard themselves
  return <div ref={box} className="cg" onClick={onClick} />;
}
