// The knowledge map (tree) and network views, moved as they are from the classic interface (static/app.js
// layoutNetwork … graphViews): they draw SVG into a box element and wire their own pointer, wheel and keyboard
// handling. components/GraphViews.tsx mounts them. Every value put into markup goes through esc() first.
/* eslint-disable */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const parseTime = (t) => t.split(":").map(Number).reduce((a, b) => a * 60 + b, 0);
// [12:30] and [p. 4] become buttons that seek the player, or, given href (a page with no player), links into that lesson
const linkLocators = (html, href = "") => html
  .replace(/\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g, (_, t) => href ? `<a class="ts" href="${href}" data-jump-t="${parseTime(t)}" title="Open the lesson at ${t}">${t}</a>`
    : `<button type="button" class="ts" data-t="${parseTime(t)}" title="Jump to ${t}">${t}</button>`)
  .replace(/\[p\. ?(\d+)\]/g, (_, p) => href ? `<a class="ts" href="${href}" data-jump-page="${p}" title="Open the lesson at page ${p}">p. ${p}</a>`
    : `<button type="button" class="ts" data-page="${p}" title="Open page ${p}">p. ${p}</button>`);
const text = (s, href) => linkLocators(esc(s), href);
function toast(msg) {
  const el = document.createElement("div");
  el.className = "cg-toast";
  el.setAttribute("role", "status");
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function layoutNetwork(nodes, edges) {
  const index = new Map(nodes.map((n, i) => [n.id, i])), adj = nodes.map(() => new Set());
  for (const e of edges) {
    const a = index.get(e.source), b = index.get(e.target);
    if (a !== undefined && b !== undefined && a !== b) { adj[a].add(b); adj[b].add(a); }
  }
  const seen = nodes.map(() => false), groups = [];
  for (let s = 0; s < nodes.length; s++) {
    if (seen[s]) continue;
    const g = [s]; seen[s] = true;
    for (let q = 0; q < g.length; q++) for (const t of adj[g[q]]) if (!seen[t]) { seen[t] = true; g.push(t); }
    groups.push(g);
  }
  const placed = groups.map((g) => {
    const n = g.length, local = new Map(g.map((v, i) => [v, i]));
    const p = g.map((_, i) => ({ x: Math.cos(i * 2.399963) * Math.sqrt(i + 0.5), y: Math.sin(i * 2.399963) * Math.sqrt(i + 0.5) }));
    const links = g.flatMap((v) => [...adj[v]].filter((t) => v < t).map((t) => [local.get(v), local.get(t)]));
    let temp = Math.max(1, Math.sqrt(n) / 2);
    for (let step = 0; step < 400; step++) {
      const d = p.map(() => ({ x: 0, y: 0 }));
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
        const dx = p[i].x - p[j].x, dy = p[i].y - p[j].y, f = 1 / Math.max(dx * dx + dy * dy, 1e-3);   // repulsion ~ 1/d
        d[i].x += dx * f; d[i].y += dy * f; d[j].x -= dx * f; d[j].y -= dy * f;
      }
      for (const [a, b] of links) {
        const dx = p[a].x - p[b].x, dy = p[a].y - p[b].y, f = Math.hypot(dx, dy);                       // attraction ~ d²
        d[a].x -= dx * f; d[a].y -= dy * f; d[b].x += dx * f; d[b].y += dy * f;
      }
      for (let i = 0; i < n; i++) {
        d[i].x -= p[i].x * 0.02; d[i].y -= p[i].y * 0.02;                                               // a little gravity
        const len = Math.hypot(d[i].x, d[i].y) || 1, m = Math.min(len, temp);
        p[i].x += (d[i].x / len) * m; p[i].y += (d[i].y / len) * m;
      }
      temp = Math.max(temp * 0.985, 0.002);
    }
    for (let pass = 0; pass < 60; pass++) {                 // spread out a dense core: no two ideas closer than ~a link
      let moved = false;
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
        const dx = p[i].x - p[j].x, dy = p[i].y - p[j].y, d = Math.hypot(dx, dy) || 1e-3;
        if (d < 0.9) { const s = (0.9 - d) / 2 / d; p[i].x += dx * s; p[i].y += dy * s; p[j].x -= dx * s; p[j].y -= dy * s; moved = true; }
      }
      if (!moved) break;
    }
    const x0 = Math.min(...p.map((q) => q.x)), y0 = Math.min(...p.map((q) => q.y));
    p.forEach((q) => { q.x -= x0; q.y -= y0; });
    return { g, p, w: Math.max(...p.map((q) => q.x)), h: Math.max(...p.map((q) => q.y)) };
  });
  placed.sort((a, b) => b.g.length - a.g.length);           // shelf-pack, biggest group first
  const gap = 1.6, area = placed.reduce((s, b) => s + (b.w + gap) * (b.h + gap), 0);
  const rowW = Math.max(Math.sqrt(area) * 1.5, ...placed.map((b) => b.w));
  const pos = nodes.map(() => ({ x: 0, y: 0 }));
  let x = 0, y = 0, rowH = 0;
  for (const b of placed) {
    if (x > 0 && x + b.w > rowW) { x = 0; y += rowH + gap; rowH = 0; }
    b.g.forEach((v, i) => { pos[v] = { x: x + b.p[i].x, y: y + b.p[i].y }; });
    x += b.w + gap; rowH = Math.max(rowH, b.h);
  }
  return pos;
}

const KIND_LABEL = { concept: "Key concept", term: "Term", topic: "Topic", person: "Person", technology: "Technology" };
const EDGE_TYPES = ["related to", "depends on", "part of", "example of", "prerequisite of", "contrasts with"];

// Lessons analysed before the typed graph existed: turn their plain relations into the same shape.
export function legacyGraph(a) {
  const info = Object.fromEntries([...(a.glossary || []), ...a.concepts].map((g) => [g.term.toLowerCase(), g]));
  const importance = Object.fromEntries(a.concepts.map((c) => [c.term.toLowerCase(), c.importance]));
  const ids = [...new Set((a.relations || []).flatMap((r) => [r.source.toLowerCase(), r.target.toLowerCase()]))];
  return { nodes: ids.map((id) => ({ id, label: info[id]?.term || id, kind: importance[id] ? "concept" : "term",
                                     importance: importance[id] || 1, definition: info[id]?.definition || "", loc: info[id]?.loc || "" })),
           edges: (a.relations || []).map((r) => ({ source: r.source.toLowerCase(), target: r.target.toLowerCase(), relation: r.relation })) };
}

/** The Network view: every idea and link at once. Zoom spreads the ideas apart while dots and text keep their size,
 *  labels that would collide give way to the more important idea, and filters hide links without moving anything. */
function drawGraph(box, graph, { intro = "", lessonLinks = false } = {}) {
  const UNIT = 80;                                           // pixels per link at 100%
  const known = new Set(graph.nodes.map((n) => n.id));
  const edges = graph.edges.filter((e) => known.has(e.source) && known.has(e.target) && e.source !== e.target);
  const linked = new Set(edges.flatMap((e) => [e.source, e.target]));
  const nodes = graph.nodes.filter((n) => linked.has(n.id));
  const at = new Map(nodes.map((n, i) => [n.id, i]));
  const EA = edges.map((e) => at.get(e.source)), EB = edges.map((e) => at.get(e.target));
  const nbr = nodes.map(() => new Set());
  EA.forEach((a, i) => { nbr[a].add(EB[i]); nbr[EB[i]].add(a); });
  const R = nodes.map((nd) => 6 + (nd.importance || 1) * 2 + (nd.lessons?.length > 1 ? 3 : 0));
  const P = layoutNetwork(nodes, edges).map((p) => ({ x: p.x * UNIT, y: p.y * UNIT }));
  const rank = (i) => (nodes[i].kind === "topic" ? 100 : 0) + (nodes[i].lessons?.length > 1 ? 20 : 0) + (nodes[i].importance || 1) * 10 + nbr[i].size;
  const order = nodes.map((_, i) => i).sort((a, b) => rank(b) - rank(a));
  const kinds = [...new Set(nodes.map((n) => n.kind))];

  box.innerHTML = `${intro ? `<p class="muted small">${intro}</p>` : ""}
    <div class="row graph-legend small">${kinds.map((k) => `<span><i class="dot kind-${esc(k)}"></i>${esc(KIND_LABEL[k] || k)}</span>`).join("")}</div>
    <div class="row graph-filters small">${EDGE_TYPES.filter((t) => edges.some((e) => e.relation === t)).map((t) =>
      `<label class="check"><input type="checkbox" data-rel="${esc(t)}" checked> ${esc(t)} (${edges.filter((e) => e.relation === t).length})</label>`).join("")}</div>
    <div class="row pz-bar small"><button data-pz="in" aria-label="Zoom in">+</button><button data-pz="out" aria-label="Zoom out">−</button>
      <button data-pz="reset" class="pz-level" title="Back to the whole graph">100%</button>
      <input class="net-find" list="net-ideas" placeholder="Find an idea…" aria-label="Find an idea">
      <datalist id="net-ideas">${[...new Set(nodes.map((n) => n.label))].sort().map((l) => `<option value="${esc(l)}">`).join("")}</datalist>
      <span class="muted">scroll or pinch to zoom · drag to move · drag a dot to rearrange</span></div>
    <div class="graph-area"><svg class="graph net" tabindex="0" role="group"
      aria-label="Knowledge graph of ${nodes.length} ideas. Arrow keys move the view, + and − zoom. Tab to the ideas: arrow keys move between them, Enter selects one.">
      <defs><marker id="net-arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M0,0 L10,5 L0,10 z" class="graph-arrow"/></marker></defs>
      <g class="edges">${edges.map((e) => { const soft = e.relation === "related to";
        return `<g class="edge rel-${esc(e.relation.replace(/ /g, "-"))}"><line ${soft ? 'class="soft"' : 'marker-end="url(#net-arrow)"'}/>
          <text class="edge-label">${esc(e.relation)}</text><title>${esc(nodes[at.get(e.source)].label)} — ${esc(e.relation)} → ${esc(nodes[at.get(e.target)].label)}</title></g>`; }).join("")}</g>
      <g class="nodes">${nodes.map((nd, i) => `<g class="node kind-${esc(nd.kind)}${nd.lessons?.length > 1 ? " shared" : ""}" data-i="${i}" data-id="${esc(nd.id)}"
        role="button" aria-label="${esc(nd.label)}, ${esc(KIND_LABEL[nd.kind] || nd.kind)}" tabindex="${i === order[0] ? 0 : -1}">
        <circle r="${R[i]}"/><text y="${-R[i] - 5}" text-anchor="middle">${esc(nd.label)}</text><title>${esc(nd.label)}</title></g>`).join("")}</g></svg>
      <div class="empty net-empty" hidden>No links of the selected types.</div></div>
    <div class="graph-info concept" style="margin-top:10px" aria-live="polite"><span class="muted small">Select an idea to see its definition and links.</span></div>`;

  const svg = $("svg.graph", box), level = $(".pz-level", box);
  const nodeEls = $$(".node", svg), edgeEls = $$(".edge", svg);
  const lines = edgeEls.map((g) => g.querySelector("line")), elabels = edgeEls.map((g) => g.querySelector("text"));
  let TW = null;                                             // label widths, measured once the SVG is on screen
  const shown = new Set(EDGE_TYPES), edgeOn = edges.map(() => true), nodeOn = nodes.map(() => true);
  const view = { k: 1, x: 0, y: 0 };                         // screen = graph × k + (x, y)
  let fitK = 1, sel = -1, hover = -1, queued = false, anim = 0;
  let stop = order[0] ?? -1;                                 // the one idea Tab reaches; arrow keys move it (roving tabindex)
  const rove = (i) => { if (stop >= 0) nodeEls[stop].tabIndex = -1; stop = i; if (i >= 0) nodeEls[i].tabIndex = 0; };

  const size = () => ({ W: svg.clientWidth || 760, H: svg.clientHeight || 520 });
  const declutter = (S) => {
    if (!TW) TW = nodeEls.map((el, i) => (el.querySelector("text").getComputedTextLength() || nodes[i].label.length * 6.3) + 6);
    const { W, H } = size(), f = hover >= 0 ? hover : sel;
    // every visible dot is an obstacle a label mustn't cover (a label never clashes with its own dot: it sits above it)
    const dots = nodes.map((_, i) => i).filter((i) => nodeOn[i]).map((i) => [S[i].x - R[i], S[i].y - R[i], S[i].x + R[i], S[i].y + R[i], i]);
    const placed = [];
    const first = f >= 0 ? [f, ...nbr[f]] : [], forced = new Set(f >= 0 ? [f] : []), early = new Set(first);   // neighbours first, the idea itself always
    for (const i of [...first, ...order.filter((j) => !early.has(j))]) {
      if (!nodeOn[i]) continue;
      const s = S[i], top = s.y - R[i] - 18, b = [s.x - TW[i] / 2, top, s.x + TW[i] / 2, top + 15];
      let ok = b[2] > 0 && b[0] < W && b[3] > 0 && b[1] < H;
      const hits = (o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1];
      if (ok && !forced.has(i)) ok = !placed.some(hits) && !dots.some((o) => o[4] !== i && hits(o));
      nodeEls[i].classList.toggle("nolabel", !ok);
      if (ok) placed.push(b);
    }
  };
  const render = () => {
    queued = false;
    const S = P.map((p) => ({ x: p.x * view.k + view.x, y: p.y * view.k + view.y }));
    nodeEls.forEach((el, i) => el.setAttribute("transform", `translate(${S[i].x.toFixed(1)},${S[i].y.toFixed(1)})`));
    lines.forEach((ln, i) => {
      const a = S[EA[i]], b = S[EB[i]], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
      const ra = R[EA[i]] + 1, rb = R[EB[i]] + (ln.classList.contains("soft") ? 1 : 3);   // stop at the dot, arrow visible
      ln.setAttribute("x1", (a.x + dx / d * ra).toFixed(1)); ln.setAttribute("y1", (a.y + dy / d * ra).toFixed(1));
      ln.setAttribute("x2", (b.x - dx / d * rb).toFixed(1)); ln.setAttribute("y2", (b.y - dy / d * rb).toFixed(1));
      elabels[i].setAttribute("x", ((a.x + b.x) / 2).toFixed(1)); elabels[i].setAttribute("y", ((a.y + b.y) / 2 - 4).toFixed(1));
      edgeEls[i].classList.toggle("short", d < edges[i].relation.length * 5.5 + ra + rb + 16);   // no room for its name
    });
    declutter(S);
    level.textContent = `${Math.round(100 * view.k / fitK)}%`;
  };
  const schedule = () => { if (!queued) { queued = true; requestAnimationFrame(render); } };

  const fitView = () => {
    const on = nodes.map((_, i) => i).filter((i) => nodeOn[i]);
    if (!on.length) return { ...view };
    const xs = on.map((i) => P[i].x), ys = on.map((i) => P[i].y), { W, H } = size();
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const k = Math.min((W - 160) / Math.max(x1 - x0, 1), (H - 80) / Math.max(y1 - y0, 1), 1.6);
    fitK = k;
    return { k, x: W / 2 - (x0 + x1) / 2 * k, y: H / 2 - (y0 + y1) / 2 * k + 8 };
  };
  const animateTo = (to) => {
    cancelAnimationFrame(anim);
    const from = { ...view }, t0 = performance.now();
    const step = (t) => {
      const u = Math.min(1, (t - t0) / 280), e = 1 - (1 - u) ** 3;
      for (const key of ["k", "x", "y"]) view[key] = from[key] + (to[key] - from[key]) * e;
      render();
      if (u < 1) anim = requestAnimationFrame(step);
    };
    anim = requestAnimationFrame(step);
  };
  const zoomAt = (f, mx, my) => {
    cancelAnimationFrame(anim);
    const k = Math.min(fitK * 12, Math.max(fitK * 0.3, view.k * f)); f = k / view.k;
    view.x = mx - (mx - view.x) * f; view.y = my - (my - view.y) * f; view.k = k; schedule();
  };
  const centreOn = (i) => {
    const { W, H } = size(), k = Math.max(view.k, fitK * 1.8);
    animateTo({ k, x: W / 2 - P[i].x * k, y: H / 2 - P[i].y * k });
  };

  const highlight = () => {
    const f = hover >= 0 ? hover : sel;
    svg.classList.toggle("focusing", f >= 0);
    nodeEls.forEach((el, i) => { el.classList.toggle("sel", i === sel); el.classList.toggle("near", f >= 0 && (i === f || nbr[f].has(i))); });
    edgeEls.forEach((el, i) => el.classList.toggle("hi", f >= 0 && (EA[i] === f || EB[i] === f)));
    schedule();
  };
  const select = (i) => {
    sel = i; highlight();
    if (i >= 0) rove(i);
    const info = $(".graph-info", box);
    if (i < 0) { info.innerHTML = `<span class="muted small">Select an idea to see its definition and links.</span>`; return; }
    const n = nodes[i], links = edges.map((e, j) => j).filter((j) => edgeOn[j] && (EA[j] === i || EB[j] === i));
    const at0 = lessonLinks && n.lessons?.length ? `/app/lesson/${esc(n.lessons[0].id)}` : "";   // a merged idea's locator is its first lesson's
    const name = (j) => j === i ? esc(nodes[j].label) : `<a href="#" data-goto="${j}">${esc(nodes[j].label)}</a>`;
    info.innerHTML = `<b>${esc(n.label)}</b> <span class="chip">${esc(KIND_LABEL[n.kind] || n.kind)}</span>
      <div class="small">${text(n.definition || "", at0)} ${text(n.loc || "", at0)}</div>
      ${lessonLinks && n.lessons ? `<div class="small muted">In: ${n.lessons.map((l) => `<a href="/app/lesson/${l.id}/graph">${esc(l.title)}</a>`).join(", ")}</div>` : ""}
      <ul class="small" style="margin:6px 0 0">${links.map((j) => `<li>${name(EA[j])} <i>${esc(edges[j].relation)}</i> ${name(EB[j])}</li>`).join("")}</ul>`;
  };
  $(".graph-info", box).addEventListener("click", (e) => {
    const go = e.target.closest("[data-goto]");
    if (go) { e.preventDefault(); select(+go.dataset.goto); centreOn(+go.dataset.goto); }
  });

  const applyFilter = () => {
    edges.forEach((e, j) => { edgeOn[j] = shown.has(e.relation) || !EDGE_TYPES.includes(e.relation); edgeEls[j].classList.toggle("off", !edgeOn[j]); });
    nodeOn.fill(false);
    edges.forEach((_, j) => { if (edgeOn[j]) nodeOn[EA[j]] = nodeOn[EB[j]] = true; });
    nodeEls.forEach((el, i) => el.classList.toggle("off", !nodeOn[i]));
    $(".net-empty", box).hidden = nodeOn.some(Boolean);
    if (sel >= 0 && !nodeOn[sel]) select(-1); else if (sel >= 0) select(sel);
    if (stop < 0 || !nodeOn[stop]) rove(order.find((j) => nodeOn[j]) ?? -1);
    schedule();
  };
  $$("[data-rel]", box).forEach((c) => c.onchange = () => { c.checked ? shown.add(c.dataset.rel) : shown.delete(c.dataset.rel); applyFilter(); });

  // pointer: drag the background to pan, drag a dot to move it, pinch to zoom, click a dot to select it
  const pts = new Map();
  let drag = null, pinch = null;
  svg.addEventListener("pointerdown", (e) => {
    if (e.button > 0) return;
    const el = e.target.closest(".node");
    pts.set(e.pointerId, e); svg.setPointerCapture(e.pointerId);
    if (pts.size === 2) {
      const [a, b] = [...pts.values()];
      pinch = { d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) }; drag = null; return;
    }
    const i = el ? +el.dataset.i : -1;
    drag = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, i, px: i >= 0 ? P[i].x : 0, py: i >= 0 ? P[i].y : 0, moved: false };
  });
  svg.addEventListener("pointermove", (e) => {
    if (!pts.has(e.pointerId)) return;
    pts.set(e.pointerId, e);
    const r = svg.getBoundingClientRect();
    if (pinch && pts.size === 2) {
      const [a, b] = [...pts.values()], d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
      zoomAt(d / pinch.d, (a.clientX + b.clientX) / 2 - r.left, (a.clientY + b.clientY) / 2 - r.top); pinch.d = d;
    } else if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < 4) return;
      drag.moved = true; svg.classList.add("dragging");
      if (drag.i >= 0) { P[drag.i].x = drag.px + dx / view.k; P[drag.i].y = drag.py + dy / view.k; }
      else { view.x = drag.vx + dx; view.y = drag.vy + dy; }
      schedule();
    }
  });
  const end = (e) => {
    if (drag && !drag.moved && pts.size === 1) select(drag.i >= 0 ? drag.i : -1);
    pts.delete(e.pointerId); if (pts.size < 2) pinch = null;
    drag = null; svg.classList.remove("dragging");
  };
  svg.addEventListener("pointerup", end); svg.addEventListener("pointercancel", end);
  svg.addEventListener("pointerover", (e) => { const el = e.target.closest(".node"); if (el && !drag?.moved) { hover = +el.dataset.i; highlight(); } });
  svg.addEventListener("pointerout", (e) => {
    const el = e.target.closest(".node");
    if (el && !el.contains(e.relatedTarget) && hover === +el.dataset.i) { hover = -1; highlight(); }
  });
  svg.addEventListener("focusin", (e) => { const el = e.target.closest?.(".node"); if (el) rove(+el.dataset.i); });
  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = svg.getBoundingClientRect();
    zoomAt(Math.exp(-Math.max(-120, Math.min(120, e.deltaY)) * 0.0015), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  svg.addEventListener("keydown", (e) => {
    const { W, H } = size(), el = e.target.closest(".node");
    if (el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); select(+el.dataset.i); return; }
    const step = el && { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
    if (step) {                                              // on an idea, arrows go to the next one, most important first
      e.preventDefault();
      const vis = order.filter((j) => nodeOn[j]), j = vis[(vis.indexOf(+el.dataset.i) + step + vis.length) % vis.length];
      rove(j); nodeEls[j].focus();
      const x = P[j].x * view.k + view.x, y = P[j].y * view.k + view.y;
      if (x < 20 || x > W - 20 || y < 20 || y > H - 20) centreOn(j);
      return;
    }
    const go = { "+": () => zoomAt(1.25, W / 2, H / 2), "=": () => zoomAt(1.25, W / 2, H / 2), "-": () => zoomAt(0.8, W / 2, H / 2),
                 "0": () => animateTo(fitView()), Escape: () => select(-1),
                 ArrowLeft: () => { view.x += 60; schedule(); }, ArrowRight: () => { view.x -= 60; schedule(); },
                 ArrowUp: () => { view.y += 60; schedule(); }, ArrowDown: () => { view.y -= 60; schedule(); } }[e.key];
    if (go) { e.preventDefault(); go(); }
  });
  const zoomBy = (f) => {                                    // animated zoom about the centre, for the buttons
    const { W, H } = size(), k = Math.min(fitK * 12, Math.max(fitK * 0.3, view.k * f)), g = k / view.k;
    animateTo({ k, x: W / 2 - (W / 2 - view.x) * g, y: H / 2 - (H / 2 - view.y) * g });
  };
  $(".pz-bar", box).onclick = (e) => {
    const a = e.target.closest("[data-pz]")?.dataset.pz;
    if (a === "in") zoomBy(1.4); else if (a === "out") zoomBy(1 / 1.4); else if (a === "reset") animateTo(fitView());
  };
  const find = $(".net-find", box);
  find.onchange = find.onkeydown = (e) => {
    if (e.type === "keydown" && e.key !== "Enter") return;
    const q = find.value.trim().toLowerCase(); if (!q) return;
    const i = order.find((j) => nodeOn[j] && nodes[j].label.toLowerCase() === q) ?? order.find((j) => nodeOn[j] && nodes[j].label.toLowerCase().includes(q));
    if (i === undefined) { toast("No idea by that name in this view"); return; }
    select(i); centreOn(i);
  };
  new ResizeObserver(schedule).observe(svg);
  Object.assign(view, fitView());
  render();
}

// ------------------------------------------------------------------ knowledge map: a tree you can explore

const KM = { row: 40, gap: 64, pad: 14, maxLabel: 230, h: 28 };
const KM_KIND = { lesson: "Main topic", topic: "Topic", concept: "Key concept", term: "Term", group: "Group", person: "Person", technology: "Technology" };
let kmCtx;

function kmWidth(s) {
  kmCtx = kmCtx || document.createElement("canvas").getContext("2d");
  kmCtx.font = `600 13px ${getComputedStyle(document.body).fontFamily}`;
  return Math.ceil(kmCtx.measureText(s).width);
}

function kmFit(s, max) {
  if (kmWidth(s) <= max) return s;
  let t = s;
  while (t.length > 3 && kmWidth(t + "…") > max) t = t.slice(0, -1);
  return t + "…";
}

function kmIndex(root) {
  const idx = new Map();
  const walk = (n, parent, depth) => { idx.set(n.id, { node: n, parent, depth }); n.children.forEach((c) => walk(c, n, depth + 1)); };
  walk(root, null, 0);
  return idx;
}

/** Tidy left-to-right tree layout: leaves on rows, parents centred on their children, columns as wide as their widest box. */
function kmLayout(root, open) {
  const items = [], widest = [];
  let row = 0;
  const place = (n, depth) => {
    const label = kmFit(n.label, KM.maxLabel);
    const w = kmWidth(label) + KM.pad * 2 + (n.children.length ? 26 : 0);
    const it = { n, depth, label, w, kids: [] };
    items.push(it);
    widest[depth] = Math.max(widest[depth] || 0, w);
    const kids = open.has(n.id) ? n.children : [];
    if (!kids.length) { it.y = row++ * KM.row; return it; }
    it.kids = kids.map((c) => place(c, depth + 1));
    it.y = (it.kids[0].y + it.kids[it.kids.length - 1].y) / 2;
    return it;
  };
  place(root, 0);
  const colX = [0];
  for (let d = 1; d < widest.length; d++) colX[d] = colX[d - 1] + widest[d - 1] + KM.gap;
  items.forEach((it) => { it.x = colX[it.depth]; });
  return items;
}

/**
 * The knowledge map. data: GET /api/graph/tree. Each lesson is a main topic; its tree opens to topics,
 * key concepts and terms. Click a box to open and select it, drag to pan, scroll or pinch to zoom,
 * arrow keys to walk the tree; links that cross branches show for the selected idea.
 */
function knowledgeMap(box, data, { single = false } = {}) {
  const lessons = data.lessons;
  if (!lessons.length) { box.innerHTML = `<div class="empty">The map fills in as your lessons are analysed.</div>`; return; }
  const opened = new Map();            // lesson id → the set of open boxes, kept while you switch lessons
  const st = { li: 0, sel: null, k: 1, x: 24, y: 24, links: true };
  const allLabels = lessons.flatMap((t, li) => [...kmIndex(t.root).values()].filter((v) => v.depth > 0 && v.node.kind !== "group")
    .map((v) => ({ li, id: v.node.id, label: v.node.label, lesson: t.title })));
  box.innerHTML = `<div class="kmap ${single ? "single" : ""}">
    ${single ? "" : `<aside class="kmap-topics"><h3>Main topics</h3><p class="small muted">Each lesson is a main topic. Choose one to open its map.</p>
      <div class="kmap-list">${lessons.map((t, i) => `<button class="kmap-lesson" data-li="${i}">
        <b>${esc(t.title)}</b><span class="small muted">${t.topics} topic${t.topics === 1 ? "" : "s"} · ${t.ideas} ideas</span></button>`).join("")}</div>
      ${Object.keys(data.shared || {}).length ? `<p class="small muted">${Object.keys(data.shared).length} idea${Object.keys(data.shared).length === 1 ? " is" : "s are"} in more than one lesson: they are marked ◆.</p>` : ""}</aside>`}
    <section class="kmap-main">
      <div class="kmap-bar">
        <input class="kmap-search" list="kmap-terms-${single ? "l" : "a"}" placeholder="Find an idea…" aria-label="Find an idea">
        <datalist id="kmap-terms-${single ? "l" : "a"}">${allLabels.map((a) => `<option value="${esc(a.label)}">${single ? "" : esc(a.lesson)}</option>`).join("")}</datalist>
        <div class="kmap-tools">
          <button data-act="in" title="Zoom in" aria-label="Zoom in">+</button><button data-act="out" title="Zoom out" aria-label="Zoom out">−</button>
          <button data-act="reset" class="kmap-zoom" title="Zoom level: click for 100%">100%</button>
          <button data-act="fit" title="Fit the map to the view">Fit</button>
          <button data-act="full" title="Full screen (Esc to leave)" aria-label="Full screen">⛶</button>
          <button data-act="expand" title="Open every branch">Expand all</button><button data-act="collapse" title="Back to topics">Collapse</button>
          <label class="check small" title="Draw the links that cross branches (depends on, contrasts with…) for the selected idea"><input type="checkbox" class="kmap-links" checked> Cross-links</label>
        </div>
      </div>
      <nav class="kmap-crumbs small" aria-label="Path"></nav>
      <div class="kmap-canvas" tabindex="0" role="application" aria-label="Knowledge map. Arrow keys move between ideas, Enter opens or closes a branch.">
        <svg><defs><marker id="km-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z"/></marker></defs><g class="vp"><g class="km-links"></g><g class="km-x"></g><g class="km-nodes"></g></g></svg>
      </div>
      <p class="kmap-say" aria-live="polite"></p>
      <p class="small muted kmap-hint">Click a box to open it · drag to move · scroll or pinch to zoom · arrow keys walk the tree</p>
    </section>
    <aside class="kmap-info"></aside></div>`;

  const svg = $("svg", box), vp = $(".vp", box), gLinks = $(".km-links", box), gX = $(".km-x", box), gNodes = $(".km-nodes", box);
  const canvas = $(".kmap-canvas", box);
  const els = new Map();               // node id → its <g>, kept between draws so moves animate
  let tree, idx, items, at;

  const view = () => {
    vp.setAttribute("transform", `translate(${st.x},${st.y}) scale(${st.k})`);
    $(".kmap-zoom", box).textContent = `${Math.round(st.k * 100)}%`;
  };
  const openSet = () => opened.get(tree.lesson_id);
  const say = (id) => {                // what a screen reader hears as the selection moves or a branch opens
    const n = idx.get(id).node;
    $(".kmap-say", box).textContent = `${KM_KIND[n.kind] || n.kind}: ${n.label}${n.children.length
      ? `, ${openSet().has(id) ? "open" : "closed"}, ${n.children.length} inside` : ""}`;
  };

  function pick(li, keepView = false) {
    st.li = li; tree = lessons[li]; idx = kmIndex(tree.root); st.sel = null;
    if (!opened.has(tree.lesson_id)) opened.set(tree.lesson_id, new Set([tree.root.id, ...tree.root.children.map((c) => c.id)]));
    els.forEach((g) => g.remove()); els.clear();
    $$(".kmap-lesson", box).forEach((b) => b.classList.toggle("active", +b.dataset.li === li));
    draw(); if (!keepView) fit(); info();
  }

  function draw() {
    items = kmLayout(tree.root, openSet());
    at = new Map(items.map((it) => [it.n.id, it]));
    const path = new Set();
    for (let id = st.sel; id; id = idx.get(id)?.parent?.id) path.add(id);
    gLinks.innerHTML = items.flatMap((p) => p.kids.map((c) => {
      const x1 = p.x + p.w, y1 = p.y, x2 = c.x, y2 = c.y, m = (x1 + x2) / 2;
      return `<path class="${path.has(c.n.id) ? "onpath" : ""}" d="M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}"/>`;
    })).join("");
    const live = new Set();
    for (const it of items) {
      const n = it.n, id = n.id;
      live.add(id);
      let g = els.get(id);
      if (!g) {
        g = document.createElementNS("http://www.w3.org/2000/svg", "g");
        g.dataset.id = id;
        const from = at.get(idx.get(id)?.parent?.id);           // grow out of the parent
        g.style.transform = `translate(${from ? from.x + from.w - 20 : it.x}px, ${(from ? from.y : it.y) - KM.h / 2}px)`;
        g.style.opacity = "0";
        gNodes.appendChild(g); els.set(id, g);
      }
      const isOpen = openSet().has(id), shared = (data.shared || {})[n.label.toLowerCase()];
      g.setAttribute("class", `tnode kind-${n.kind}${st.sel === id ? " sel" : ""}${path.has(id) ? " onpath" : ""}`);
      g.innerHTML = `<title>${esc(n.label)}${n.definition ? " — " + esc(n.definition) : ""}</title>
        <rect width="${it.w}" height="${KM.h}" rx="${KM.h / 2}"/>
        <text x="${KM.pad}" y="${KM.h / 2 + 4.5}">${shared ? "◆ " : ""}${esc(it.label)}</text>
        ${n.children.length ? `<g class="tg" transform="translate(${it.w - 16},${KM.h / 2})"><circle r="9"/>
          <text y="4" text-anchor="middle">${isOpen ? "−" : n.children.length > 9 ? "9+" : n.children.length}</text></g>` : ""}`;
      requestAnimationFrame(() => { g.style.transform = `translate(${it.x}px, ${it.y - KM.h / 2}px)`; g.style.opacity = "1"; });
    }
    for (const [id, g] of els) if (!live.has(id)) { g.remove(); els.delete(id); }
    crossLinks(); crumbs();
  }

  function crossLinks() {
    if (!st.sel || !st.links) { gX.innerHTML = ""; return; }
    gX.innerHTML = tree.links.filter((l) => (l.source === st.sel || l.target === st.sel) && at.has(l.source) && at.has(l.target)).map((l) => {
      const a = at.get(l.source), b = at.get(l.target);
      const x1 = a.x + a.w / 2, y1 = a.y, x2 = b.x + b.w / 2, y2 = b.y, bend = Math.max(40, Math.abs(y2 - y1) / 3);
      const cx = Math.max(a.x + a.w, b.x + b.w) + bend, cy = (y1 + y2) / 2;
      return `<g class="xl rel-${l.relation.replace(/ /g, "-")}"><path d="M${x1},${y1} Q${cx},${cy} ${x2},${y2}" marker-end="url(#km-arrow)"/>
        ${l.relation === "related to" ? "" : `<text x="${(x1 + 2 * cx + x2) / 4}" y="${cy - 4}">${esc(l.relation)}</text>`}</g>`;
    }).join("");
  }

  function crumbs() {
    const trail = [];
    for (let id = st.sel || tree.root.id; id; id = idx.get(id)?.parent?.id) trail.unshift(idx.get(id).node);
    $(".kmap-crumbs", box).innerHTML = trail.map((n, i) => i === trail.length - 1 ? `<b>${esc(n.label)}</b>`
      : `<a href="#" data-goto="${esc(n.id)}">${esc(n.label)}</a>`).join(" › ");
  }

  function info() {
    const panel = $(".kmap-info", box), lid = tree.lesson_id;
    const n = st.sel ? idx.get(st.sel).node : tree.root;
    const parent = st.sel ? idx.get(st.sel).parent : null;
    const jump = (loc) => {
      const bare = (loc || "").replace(/^\[|\]$/g, "");
      if (!bare) return "";
      const page = /^p/.test(bare), t = page ? "" : `data-jump-t="${parseTime(bare)}"`, p = page ? `data-jump-page="${esc(bare.replace(/\D/g, ""))}"` : "";
      return `<a class="btn" href="/app/lesson/${lid}" ${t} ${p}>▶ Open ${page ? "at " + esc(bare) : "at " + esc(bare)}</a>`;
    };
    const label = (id) => idx.get(id)?.node.label || id;
    const rels = tree.links.filter((l) => l.source === n.id || l.target === n.id);
    const shared = (data.shared || {})[n.label.toLowerCase()];
    panel.innerHTML = `<span class="chip kind-chip kind-${n.kind}">${KM_KIND[n.kind] || n.kind}</span>
      <h3 style="margin:6px 0">${esc(n.label)}</h3>
      ${n.kind === "lesson" ? `<p class="small muted">${tree.topics} topics · ${tree.ideas} ideas · ${tree.links.length} cross-links.
          Open a topic to see its key concepts; select an idea for its definition and links.</p>`
        : n.definition ? `<p>${esc(n.definition)}</p>` : `<p class="small muted">No definition was found in the material.</p>`}
      <div class="row">${jump(n.loc)}${n.kind === "lesson" ? `<a class="btn" href="/app/lesson/${lid}">Open the lesson</a>` : ""}</div>
      ${parent ? `<h4>Part of</h4><a href="#" data-goto="${esc(parent.id)}">${esc(parent.label)}</a>` : ""}
      ${n.children.length ? `<h4>${n.kind === "lesson" ? "Topics" : "Includes"} (${n.children.length})</h4>
        <div class="kmap-chips">${n.children.map((c) => `<a href="#" class="chip" data-goto="${esc(c.id)}">${esc(c.label)}</a>`).join("")}</div>` : ""}
      ${rels.length ? `<h4>Linked ideas</h4><ul class="kmap-rels small">${rels.map((l) => {
          const out = l.source === n.id, other = out ? l.target : l.source;
          return `<li>${out ? "" : `<a href="#" data-goto="${esc(other)}">${esc(label(other))}</a> `}<i>${esc(l.relation)}</i>${out ? ` <a href="#" data-goto="${esc(other)}">${esc(label(other))}</a>` : ` ${esc(n.label)}`}</li>`;
        }).join("")}</ul>` : ""}
      ${shared ? `<h4>Also in</h4>${shared.filter((s) => s.id !== lid).map((s) => `<a href="#" data-also="${s.id}" data-label="${esc(n.label)}">${esc(s.title)}</a>`).join("<br>")}` : ""}
      ${n.kind !== "lesson" && n.kind !== "group" ? `<div class="row" style="margin-top:12px">
        <a class="btn small-btn" href="/app/lesson/${lid}/adaptive">Practise</a><a class="btn small-btn" href="/app/lesson/${lid}/cards">Flashcards</a>
        <a class="btn small-btn" href="/app/lesson/${lid}/chat">Ask about it</a></div>` : ""}`;
  }

  function select(id, { center = true } = {}) {
    if (!idx.has(id)) return;
    for (let p = idx.get(id).parent; p; p = idx.get(p.id).parent) openSet().add(p.id);   // open the way to it
    st.sel = id;
    draw(); info(); say(id);
    if (center) focusOn(id);
  }

  function toggle(id) {
    const s = openSet();
    if (s.has(id)) {                  // closing also closes what's inside, so reopening starts tidy
      const close = (n) => { s.delete(n.id); n.children.forEach(close); };
      close(idx.get(id).node);
    } else s.add(id);
    draw(); say(id);
  }

  function focusOn(id) {
    const it = at.get(id), r = canvas.getBoundingClientRect();
    if (!it) return;
    const sx = (it.x + it.w / 2) * st.k + st.x, sy = it.y * st.k + st.y;
    if (sx < 60 || sx > r.width - 60 || sy < 40 || sy > r.height - 40) {
      st.x = r.width / 2 - (it.x + it.w / 2) * st.k; st.y = r.height / 2 - it.y * st.k;
      vp.classList.add("glide"); view(); setTimeout(() => vp.classList.remove("glide"), 400);
    }
  }

  function fit() {
    const r = canvas.getBoundingClientRect();
    const w = Math.max(...items.map((it) => it.x + it.w)) + 20, top = Math.min(...items.map((it) => it.y)) - KM.h, bottom = Math.max(...items.map((it) => it.y)) + KM.h;
    st.k = Math.max(0.6, Math.min(1.15, (r.width - 40) / w, (r.height - 40) / (bottom - top)));   // below ~60% text gets too small: pan instead
    st.x = Math.max(20, (r.width - w * st.k) / 2); st.y = (r.height - (bottom + top) * st.k) / 2;
    vp.classList.add("glide"); view(); setTimeout(() => vp.classList.remove("glide"), 400);
  }

  function zoom(f, px, py) {
    const r = canvas.getBoundingClientRect(), k = Math.max(0.3, Math.min(2.6, st.k * f));
    px = px ?? r.width / 2; py = py ?? r.height / 2;
    st.x = px - (px - st.x) * (k / st.k); st.y = py - (py - st.y) * (k / st.k); st.k = k; view();
  }

  // ---- events
  box.addEventListener("click", (e) => {
    const goto = e.target.closest("[data-goto]"), also = e.target.closest("[data-also]"), lesson = e.target.closest(".kmap-lesson");
    if (goto) { e.preventDefault(); select(goto.dataset.goto); return; }
    if (also) {
      e.preventDefault();
      const li = lessons.findIndex((t) => t.lesson_id === +also.dataset.also);
      pick(li); const hit = allLabels.find((a) => a.li === li && a.label.toLowerCase() === also.dataset.label.toLowerCase());
      if (hit) select(hit.id); return;
    }
    if (lesson) { pick(+lesson.dataset.li); return; }
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act === "in") zoom(1.2); else if (act === "out") zoom(1 / 1.2); else if (act === "fit") fit();
    else if (act === "reset") zoom(1 / st.k);
    else if (act === "full") {
      const main = $(".kmap-main", box);
      document.fullscreenElement ? document.exitFullscreen() : main.requestFullscreen?.().then(() => setTimeout(fit, 150));
    }
    else if (act === "expand") { idx.forEach((v) => v.node.children.length && openSet().add(v.node.id)); draw(); fit(); }
    else if (act === "collapse") { opened.set(tree.lesson_id, new Set([tree.root.id])); st.sel = null; draw(); fit(); info(); }
  });
  $(".kmap-links", box).onchange = (e) => { st.links = e.target.checked; crossLinks(); };
  $(".kmap-search", box).addEventListener("change", (e) => {
    const q = e.target.value.trim().toLowerCase();
    if (!q) return;
    const hit = allLabels.find((a) => a.label.toLowerCase() === q && a.li === st.li) || allLabels.find((a) => a.label.toLowerCase() === q)
      || allLabels.find((a) => a.label.toLowerCase().includes(q));
    if (!hit) { toast(`“${e.target.value}” isn't in your map`); return; }
    if (hit.li !== st.li) pick(hit.li, true);
    select(hit.id);
  });

  // pan (drag), zoom (wheel / pinch), select and open (click)
  const pointers = new Map();
  let drag = null, pinch = null;
  svg.addEventListener("pointerdown", (e) => {
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    svg.setPointerCapture(e.pointerId);
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), k: st.k }; drag = null;
    } else drag = { x: e.clientX, y: e.clientY, sx: st.x, sy: st.y, moved: false, target: e.target };
  });
  svg.addEventListener("pointermove", (e) => {
    if (!pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()], r = canvas.getBoundingClientRect();
      zoom((pinch.k * Math.hypot(a.x - b.x, a.y - b.y) / pinch.d) / st.k, (a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top);
    } else if (drag) {
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) { drag.moved = true; canvas.classList.add("panning"); }
      if (drag.moved) { st.x = drag.sx + dx; st.y = drag.sy + dy; view(); }
    }
  });
  const release = (e) => {
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinch = null;
    canvas.classList.remove("panning");
    if (drag && !drag.moved && e.type === "pointerup") {
      const node = drag.target.closest?.(".tnode");
      if (node) {
        const id = node.dataset.id, n = idx.get(id).node;
        if (drag.target.closest(".tg")) toggle(id);
        else { if (n.children.length && !openSet().has(id)) openSet().add(id); select(id, { center: false }); }
        canvas.focus({ preventScroll: true });
      }
    }
    drag = null;
  };
  svg.addEventListener("pointerup", release);
  svg.addEventListener("pointercancel", release);
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = canvas.getBoundingClientRect();
    zoom(e.deltaY < 0 ? 1.12 : 1 / 1.12, e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });

  canvas.addEventListener("keydown", (e) => {
    const id = st.sel || tree.root.id, v = idx.get(id), n = v.node, sibs = v.parent ? v.parent.children : [n], i = sibs.indexOf(n);
    const go = { ArrowRight: () => (n.children.length ? (openSet().has(id) ? select(n.children[0].id) : (openSet().add(id), select(id))) : null),
                 ArrowLeft: () => (n.children.length && openSet().has(id) ? toggle(id) : v.parent && select(v.parent.id)),
                 ArrowDown: () => sibs[i + 1] && select(sibs[i + 1].id), ArrowUp: () => sibs[i - 1] && select(sibs[i - 1].id),
                 Enter: () => n.children.length && toggle(id), " ": () => n.children.length && toggle(id),
                 Home: () => select(tree.root.id), "+": () => zoom(1.2), "-": () => zoom(1 / 1.2), f: () => fit() }[e.key];
    if (go) { e.preventDefault(); go(); }
  });

  pick(0);
}

export function graphViews(box, mapData, network, intro) {
  box.innerHTML = `<div class="row spread" style="margin-bottom:10px"><p class="muted small" style="margin:0;flex:1">${esc(intro)}</p>
      <div class="seg" role="tablist"><button class="active" data-view="map" role="tab" aria-selected="true">Map</button><button data-view="net" role="tab" aria-selected="false">Network</button></div></div>
    <div class="graph-view"></div>`;
  const area = $(".graph-view", box);
  let current;
  const show = async (v) => {
    current = v;
    $$("[data-view]", box).forEach((b) => { b.classList.toggle("active", b.dataset.view === v); b.setAttribute("aria-selected", String(b.dataset.view === v)); });
    if (v === "map") { knowledgeMap(area, mapData, { single: mapData.lessons.length === 1 && !!mapData.single }); return; }
    let g;
    try { g = await network(); }
    catch (e) { if (current === v) area.innerHTML = `<div class="empty" role="alert">${esc(e.message)}</div>`; return; }
    if (current !== v) return;                               // the map was chosen again while the network loaded
    g.edges.length ? drawGraph(area, g, { lessonLinks: !mapData.single }) : (area.innerHTML = `<div class="empty">No concept links were found.</div>`);
  };
  $$("[data-view]", box).forEach((b) => b.onclick = () => show(b.dataset.view));
  show("map");
}

