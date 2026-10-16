// Types for lib/graph-views.js, the classic interface's graph code.
export function graphViews(box: HTMLElement, tree: unknown, network: () => Promise<unknown>, intro: string): void;
export function legacyGraph(analysis: unknown): { nodes: unknown[]; edges: unknown[] };
