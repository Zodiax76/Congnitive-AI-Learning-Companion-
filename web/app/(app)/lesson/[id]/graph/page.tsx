"use client";

import { useCallback, useEffect, useState } from "react";

import { GraphViews } from "@/components/GraphViews";
import { useLesson } from "@/components/LessonProvider";
import { api } from "@/lib/api";
import { legacyGraph } from "@/lib/graph-views";

// The lesson's ideas as a tree (GET /api/graph/tree?lesson_id=) and as a network (the analysis's typed graph, or
// one built from the plain relations of a lesson analysed before the graph existed).
export default function LessonGraphPage() {
  const { lesson, seek } = useLesson();
  const [tree, setTree] = useState<{ lessons: unknown[]; single?: boolean } | null>(null);
  const [error, setError] = useState("");
  const id = lesson?.id;
  useEffect(() => {
    if (id) api<{ lessons: unknown[] }>(`/api/graph/tree?lesson_id=${id}`).then((t) => setTree({ ...t, single: true })).catch((e) => setError(e.message));
  }, [id]);
  const analysis = lesson?.analysis as { graph?: { nodes: unknown[]; edges: unknown[] } } | undefined;
  const network = useCallback(async () => (analysis?.graph?.nodes?.length ? analysis.graph : legacyGraph(analysis)), [analysis]);
  if (error) return <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-bad">{error}</p>;
  if (!tree) return <p className="muted">Loading…</p>;
  return <GraphViews tree={tree} network={network} onSeek={seek}
    intro="The ideas in this material as a tree: topics, their key concepts, and the terms that belong to them. Select an idea for its definition, the moment it's explained, and how it links to the rest." />;
}
