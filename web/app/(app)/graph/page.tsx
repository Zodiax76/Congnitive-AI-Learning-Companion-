"use client";

import { useCallback, useEffect, useState } from "react";

import { GraphViews } from "@/components/GraphViews";
import { api } from "@/lib/api";
import { plural } from "@/lib/format";

// The knowledge map across every lesson (GET /api/graph/tree), one main topic per lesson, and the network of
// every idea at once (GET /api/graph).
export default function GraphPage() {
  const [tree, setTree] = useState<{ lessons: unknown[] } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => { api<{ lessons: unknown[] }>("/api/graph/tree").then(setTree).catch((e) => setError(e.message)); }, []);
  const network = useCallback(() => api<{ nodes: unknown[]; edges: unknown[] }>("/api/graph"), []);
  return (
    <section>
      <h1 className="mb-4 text-2xl font-semibold">Knowledge map</h1>
      {error && <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>}
      {!tree && !error && <p className="muted">Loading…</p>}
      {tree && !tree.lessons.length && <div className="card muted text-center">The map fills in as your lessons are analysed.</div>}
      {tree && !!tree.lessons.length && (
        <div className="card">
          <GraphViews tree={tree} network={network}
            intro={`${plural(tree.lessons.length, "main topic")}: one per lesson. Choose one, then open its branches; the Network view shows every idea at once.`} />
        </div>
      )}
    </section>
  );
}
