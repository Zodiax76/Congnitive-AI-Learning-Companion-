"use strict";
/* Cognitive Companion front end: a small hash-routed single page app, no build step. */

const state = { me: null, lesson: null, player: null, timers: [], listeners: [] };
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const app = $("#app");

// A single-page app never wants the browser's own form submission (it reloads the page and loses
// what was typed). Each form handles submit itself; this only blocks the native fallback.
document.addEventListener("submit", (e) => e.preventDefault(), true);

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let refreshing = null;

/** Exchange the refresh cookie for a new 15-minute access token. Concurrent callers share one request. */
function refreshSession() {
  if (!refreshing) {
    refreshing = fetch("/api/auth/refresh", { method: "POST", credentials: "same-origin" })
      .then((r) => r.ok).catch(() => false).finally(() => setTimeout(() => { refreshing = null; }, 0));
  }
  return refreshing;
}

async function api(path, opts = {}, retried = false) {
  const init = { credentials: "same-origin", ...opts };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.json);
  }
  const res = await fetch(path, init);
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    if (!retried && await refreshSession()) return api(path, opts, true);   // access token expired: renew and retry once
    signedOut();
    throw new Error("Please sign in");
  }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) {
    const d = data && data.detail;
    throw new Error(Array.isArray(d) ? d.map((e) => `${e.loc?.slice(-1)[0]}: ${e.msg}`).join("; ") : d || `Request failed (${res.status})`);
  }
  return data;
}

function signedOut() {
  state.me = null;
  disconnectLive();
  renderAuth();
}

function toast(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function every(ms, fn) { state.timers.push(setInterval(fn, ms)); }
function clearTimers() { state.timers.forEach(clearInterval); state.timers = []; state.listeners = []; }
/** Run fn for live events while the current view is open (cleared on navigation). */
function onLive(fn) { state.listeners.push(fn); }

// ------------------------------------------------------------------ live updates (WebSocket)

const live = { ws: null, retry: 1000, ping: null };

function connectLive() {
  if (live.ws || !state.me) return;
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  live.ws = ws;
  ws.onopen = () => {
    live.retry = 1000;
    $("#live-dot").classList.add("on"); $("#live-dot").title = "Live updates connected";
    live.ping = setInterval(() => ws.readyState === 1 && ws.send("ping"), 25000);
  };
  ws.onmessage = (e) => {
    let event;
    try { event = JSON.parse(e.data); } catch { return; }
    if (["dm", "connection"].includes(event.type)) pollBadges();
    state.listeners.forEach((fn) => { try { fn(event); } catch (err) { console.warn(err); } });
  };
  ws.onclose = async (e) => {
    clearInterval(live.ping);
    live.ws = null;
    $("#live-dot")?.classList.remove("on");
    if (!state.me) return;
    if (e.code === 4401) await refreshSession();   // token expired while connected
    setTimeout(connectLive, live.retry);
    live.retry = Math.min(live.retry * 2, 30000);
  };
}

function disconnectLive() {
  const ws = live.ws;
  live.ws = null;
  if (ws) ws.close();
}

// ------------------------------------------------------------------ text helpers

function parseTime(t) { return t.split(":").map(Number).reduce((a, b) => a * 60 + b, 0); }
function fmtTime(s) {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
}

/** Make [12:30] and [p. 4] locators clickable. Input is already-escaped HTML. */
function linkLocators(html) {
  return html
    .replace(/\[(\d{1,2}:\d{2}(?::\d{2})?)\]/g, (_, t) => `<span class="ts" data-t="${parseTime(t)}" title="Jump to ${t}">${t}</span>`)
    .replace(/\[p\. ?(\d+)\]/g, (_, p) => `<span class="ts" data-page="${p}" title="Open page ${p}">p. ${p}</span>`);
}

/** Minimal Markdown: headings, lists, quotes, code, bold/italic. Escapes first, so it is XSS-safe. */
function md(src) {
  const out = [];
  let list = null, para = [], code = false;
  const inline = (s) => s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[\s(])\*([^*\s][^*]*)\*(?=[\s).,!?:;]|$)/g, "$1<i>$2</i>")
    .replace(/(^|[\s(])_([^_\s][^_]*)_(?=[\s).,!?:;]|$)/g, "$1<i>$2</i>");
  const flush = () => { if (para.length) out.push(`<p>${inline(para.join(" "))}</p>`); para = []; };
  const close = () => { if (list) out.push(`</${list}>`); list = null; };
  for (const line of esc(src).split("\n")) {
    if (/^```/.test(line)) { flush(); close(); out.push(code ? "</code></pre>" : "<pre><code>"); code = !code; continue; }
    if (code) { out.push(line + "\n"); continue; }
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)/))) { flush(); close(); out.push(`<h${m[1].length}>${inline(m[2])}</h${m[1].length}>`); }
    else if ((m = line.match(/^&gt;\s?(.*)/))) { flush(); close(); out.push(`<blockquote>${inline(m[1])}</blockquote>`); }
    else if ((m = line.match(/^\s*[-*•]\s+(.*)/)) || (m = line.match(/^\s*\d+[.)]\s+(.*)/))) {
      flush();
      const kind = /^\s*\d/.test(line) ? "ol" : "ul";
      if (list !== kind) { close(); out.push(`<${kind}>`); list = kind; }
      out.push(`<li>${inline(m[1])}</li>`);
    }
    else if (!line.trim()) { flush(); close(); }
    else { close(); para.push(line); }
  }
  flush(); close();
  if (code) out.push("</code></pre>");
  return linkLocators(out.join(""));
}

const text = (s) => linkLocators(esc(s));
const SOURCE_ICON = { youtube: "▶️", audio: "🎧", video: "🎬", pdf: "📄", text: "📝", sample: "✨" };
const initials = (n) => n.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
const hue = (s) => [...s].reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 360, 7);
const avatar = (name) => `<div class="avatar" style="background:hsl(${hue(name)} 55% 50%)">${esc(initials(name))}</div>`;
function meter(v) {
  if (v === null || v === undefined) return `<span class="small muted">not practised yet</span>`;
  const cls = v >= 75 ? "good" : v >= 50 ? "warn" : "bad";
  return `<div class="meter ${cls}" title="${v}% mastery"><div style="width:${v}%"></div></div>`;
}
const ENGINE_LABEL = { ollama: "Local AI", offline: "Offline" };
const engineBadge = (e) => e ? `<span class="badge ${e}">${ENGINE_LABEL[e] || esc(e)}</span>` : "";

const STAGES = ["Add source", "Extract / Transcribe", "Analyze", "Reports & Notes", "Chat with lecture",
  "Practice & Review", "Connect", "Share", "Collaborate", "Evaluate"];
function flow(...active) {
  return `<div class="flow" aria-label="Learning flow">${STAGES.map((s, i) =>
    `${i ? "<i>→</i>" : ""}<span class="${active.includes(s) ? "on" : ""}">${s}</span>`).join("")}</div>`;
}

// ------------------------------------------------------------------ player & locator clicks

function seek(seconds) {
  const p = state.player;
  if (p?.kind === "youtube") {
    const post = (func, args = []) => p.el.contentWindow.postMessage(JSON.stringify({ event: "command", func, args }), "*");
    post("seekTo", [seconds, true]); post("playVideo");
  } else if (p?.kind === "media") {
    p.el.currentTime = seconds; p.el.play().catch(() => {});
  }
  // Always highlight the matching transcript line too.
  const segs = $$(".transcript .seg[data-t]");
  let target = null;
  for (const s of segs) if (+s.dataset.t <= seconds + 0.5) target = s;
  if (target) {
    segs.forEach((s) => (s.style.background = ""));
    target.style.background = "var(--accent-2)";
    target.scrollIntoView({ block: "center", behavior: "smooth" });
  }
}

// A thumbnail that can't load (offline, or YouTube blocked) disappears instead of showing a broken image.
document.addEventListener("error", (e) => { if (e.target.classList?.contains("thumb")) e.target.remove(); }, true);

document.addEventListener("click", (e) => {
  const link = e.target.closest(".seg-link");
  if (link) {
    e.preventDefault();
    document.getElementById(`seg-${link.dataset.i}`)?.scrollIntoView({ block: "start", behavior: "smooth" });
    return;
  }
  const ts = e.target.closest(".ts");
  if (!ts) return;
  if (ts.dataset.t !== undefined) seek(+ts.dataset.t);
  else if (ts.dataset.page && state.lesson?.source_type === "pdf") {
    const frame = $("#pdf-frame");
    if (frame) frame.src = `/api/lessons/${state.lesson.id}/media#page=${ts.dataset.page}`;
  }
});

// ------------------------------------------------------------------ auth

function renderAuth(mode = "login") {
  clearTimers();
  $("#topbar").classList.add("hidden");
  app.innerHTML = `
    <div class="auth">
      <div class="hero"><div class="logo">🧠</div>
        <h1>Cognitive Companion</h1>
        <p class="muted">Turn lectures, recordings and PDFs into notes, quizzes, flashcards and a tutor you can chat with.</p>
      </div>
      <div class="card">
        <div class="tabs"><a href="#" data-mode="login" class="${mode === "login" ? "active" : ""}">Sign in</a>
          <a href="#" data-mode="register" class="${mode === "register" ? "active" : ""}">Create account</a></div>
        <form id="auth-form" class="stack">
          <div><label for="u">Username</label><input id="u" name="username" autocomplete="username" required minlength="3"></div>
          ${mode === "register" ? `<div><label for="d">Display name</label><input id="d" name="display_name" placeholder="e.g. Priya Sharma"></div>` : ""}
          <div><label for="p">Password</label><input id="p" name="password" type="password" autocomplete="${mode === "login" ? "current" : "new"}-password" required minlength="${mode === "login" ? 1 : 8}"
            ${mode === "register" ? 'placeholder="At least 8 characters"' : ""}></div>
          <div id="auth-error" class="error hidden"></div>
          <button class="primary" style="width:100%">${mode === "login" ? "Sign in" : "Create account"}</button>
        </form>
      </div>
    </div>`;
  $$("[data-mode]").forEach((a) => a.onclick = (e) => { e.preventDefault(); renderAuth(a.dataset.mode); });
  $("#auth-form").onsubmit = async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.target));
    try {
      await api(mode === "login" ? "/api/auth/login" : "/api/auth/register", { json: body });
      await boot();
    } catch (err) {
      const box = $("#auth-error"); box.textContent = err.message; box.classList.remove("hidden");
    }
  };
}

async function boot() {
  try { state.me = await api("/api/me"); } catch { return; }
  $("#topbar").classList.remove("hidden");
  $("#me-name").textContent = state.me.display_name;
  $("#admin-link").classList.toggle("hidden", !state.me.permissions.includes("admin:system"));
  connectLive();
  showEngine();
  pollBadges();
  if (!state.badgeTimer) state.badgeTimer = setInterval(pollBadges, 60000);       // live events do the fast path
  if (!state.refreshTimer) state.refreshTimer = setInterval(refreshSession, 12 * 60 * 1000);  // keep the session warm
  if (!location.hash || location.hash === "#/") location.hash = "#/library";
  else route();
}

async function showEngine() {
  const badge = $("#engine-badge");
  try {
    const m = await api("/api/system/engine");
    badge.className = `badge ${m.engine}`;
    badge.textContent = m.engine === "ollama" ? `Local AI · ${m.model}` : "Offline engine";
    badge.title = m.engine === "ollama" ? `Runs on this computer via Ollama (${m.ollama_host}). Search: ${m.embedding_available ? m.embedding_model : "keywords only"}. Nothing leaves your machine.`
      : "The local model isn't available, so the built-in offline engine is in use. Nothing leaves your machine.";
  } catch { badge.textContent = ""; }
}

async function pollBadges() {
  if (!state.me) return;
  try {
    const [m, r] = await Promise.all([api("/api/messages/unread"), api("/api/requests/count")]);
    const set = (id, v) => { const el = $(id); el.textContent = v; el.classList.toggle("hidden", !v); };
    set("#dm-badge", m.messages); set("#req-badge", r.requests);
  } catch { /* signed out or a service restarting */ }
}

$("#logout").onclick = async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); location.hash = ""; signedOut(); };

// ------------------------------------------------------------------ router

window.addEventListener("hashchange", route);
function route() {
  if (!state.me) return renderAuth();
  clearTimers();
  pollBadges();
  const [view, id, tab] = location.hash.replace(/^#\/?/, "").split("/");
  $$("nav.main a, .me a[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === ({ group: "community", person: "community" }[view] || view || "library")));
  if (view !== "lesson") { state.lesson = null; state.player = null; }
  const views = { lesson: () => renderLesson(+id, tab || "overview"), community: renderCommunity, group: () => renderGroup(+id),
    messages: () => renderMessages(id ? +id : null), progress: renderProgress, profile: renderProfile, admin: renderAdmin };
  (views[view] || renderLibrary)().catch((err) => { app.innerHTML = `<div class="error">${esc(err.message)}</div>`; });
}

// ------------------------------------------------------------------ library

let addMode = "youtube";

async function renderLibrary() {
  app.innerHTML = `${flow("Add source", "Extract / Transcribe", "Analyze")}
    <div class="card" style="margin-bottom:24px">
      <h2>Add study material</h2>
      <p class="muted small">Paste a YouTube lecture, upload a recording or PDF, and the companion extracts the content, analyses it and builds your study kit.</p>
      <div class="add-tabs">
        <button data-add="youtube">▶️ YouTube URL</button><button data-add="upload">📁 Upload file</button><button data-add="sample">✨ Try a sample lecture</button>
      </div>
      <div id="add-panel"></div>
    </div>
    <div class="row spread"><h2>Your library</h2><span class="muted small" id="lib-count"></span></div>
    <div id="lessons" class="grid"><div class="empty"><span class="spinner"></span></div></div>`;
  $$("[data-add]").forEach((b) => b.onclick = () => { addMode = b.dataset.add; drawAddPanel(); });
  drawAddPanel();
  await drawLessons();
}

function drawAddPanel() {
  $$("[data-add]").forEach((b) => b.classList.toggle("active", b.dataset.add === addMode));
  const panel = $("#add-panel");
  if (addMode === "youtube") {
    panel.innerHTML = `<form class="row" id="yt-form"><input name="url" placeholder="https://www.youtube.com/watch?v=…" required style="flex:1;min-width:240px">
      <button class="primary">Check video</button></form>
      <p class="small muted" style="margin-top:8px">Checks the video and its captions first. Captions are used when they exist; otherwise the audio is downloaded and transcribed locally with Whisper.</p>
      <div id="yt-preview"></div>`;
    $("#yt-form").onsubmit = previewYouTube;
    $("#yt-form").url.oninput = () => { $("#yt-preview").innerHTML = ""; };
  } else if (addMode === "upload") {
    panel.innerHTML = `<form class="stack" id="up-form">
      <div class="row"><input type="file" name="file" required style="flex:2;min-width:240px"
        accept=".mp3,.wav,.m4a,.aac,.ogg,.flac,.opus,.wma,.mp4,.mkv,.webm,.mov,.avi,.m4v,.pdf,.txt,.md,.srt,.vtt">
        <input name="title" placeholder="Title (optional)" style="flex:1;min-width:180px"><button class="primary">Upload</button></div>
      <p class="small muted">Audio &amp; video (mp3, wav, m4a, mp4, mkv, webm…) are transcribed locally. PDFs, text and subtitle files (.srt/.vtt) are read directly. Max 500 MB.</p></form>`;
    $("#up-form").onsubmit = (e) => submitLesson(e, () => api("/api/lessons/upload", { method: "POST", body: new FormData(e.target) }));
  } else {
    panel.innerHTML = `<div class="row"><p style="flex:1;margin:0">A 7-minute <b>Introduction to Machine Learning</b> lecture transcript with timestamps. Works fully offline, which makes it a good way to try every feature.</p>
      <button class="primary" id="sample-btn">Add sample lecture</button></div>`;
    $("#sample-btn").onclick = (e) => submitLesson(e, () => api("/api/lessons/sample", { method: "POST" }));
  }
}

function captionPlan(p) {
  const c = p.captions || {};
  if (c.chosen) {
    const kind = c.chosen.generated ? "auto-generated" : "human-made";
    return `✅ ${esc(kind)} ${esc(c.chosen.language)} captions${c.chosen.translated_to ? " (translated to English)" : ""} will be used`
      + (c.tracks.length > 1 ? ` <span class="muted">· ${c.tracks.length} caption tracks</span>` : "");
  }
  if (c.checked) return "🎙️ No captions: the audio will be transcribed locally with Whisper";
  return "⚠️ Couldn't reach YouTube to check captions. You can still add the video; the worker will check again";
}

async function previewYouTube(e) {
  e.preventDefault();
  const form = e.target, btn = $("button", form), box = $("#yt-preview");
  btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> Checking…`;
  try {
    const p = await api("/api/lessons/youtube/preview", { json: { url: form.url.value } });
    const facts = [p.channel && esc(p.channel), p.duration && fmtTime(p.duration), p.upload_date && esc(p.upload_date),
      p.chapters?.length && `${p.chapters.length} chapters`].filter(Boolean).join(" · ");
    box.innerHTML = `<div class="yt-preview">
        <img class="thumb" src="${esc(p.thumbnail)}" alt="">
        <div class="stack" style="gap:6px;flex:1;min-width:220px">
          <b>${esc(p.title)}</b>
          <div class="small muted">${facts || "Details unavailable: YouTube couldn't be reached"}</div>
          <div class="small">${captionPlan(p)}</div>
          <div class="row"><button class="primary" id="yt-add">Add this lecture</button><button id="yt-cancel">Cancel</button></div>
        </div></div>`;
    $("#yt-cancel").onclick = () => { box.innerHTML = ""; };
    $("#yt-add").onclick = (ev) => submitLesson(ev, async () => {
      await api("/api/lessons/youtube", { json: { url: form.url.value } });
      form.reset(); box.innerHTML = "";
    });
  } catch (err) {
    box.innerHTML = `<div class="error" style="margin-top:10px">${esc(err.message)}</div>`;
  } finally { btn.disabled = false; btn.textContent = "Check video"; }
}

async function submitLesson(e, send) {
  e.preventDefault();
  const btn = e.target.tagName === "BUTTON" ? e.target : $("button", e.target);
  btn.disabled = true; const label = btn.textContent; btn.innerHTML = `<span class="spinner"></span> Working…`;
  try {
    await send();
    toast("Added — processing has started");
    if (e.target.reset) e.target.reset();
    await drawLessons();
  } catch (err) { toast(err.message); }
  finally { btn.disabled = false; btn.textContent = label; }
}

async function drawLessons() {
  const lessons = await api("/api/lessons");
  const box = $("#lessons");
  if (!box) return;
  $("#lib-count").textContent = lessons.length ? `${lessons.length} lesson${lessons.length > 1 ? "s" : ""}` : "";
  box.innerHTML = lessons.length ? lessons.map(lessonCard).join("")
    : `<div class="empty card" style="grid-column:1/-1">No lessons yet. Add a YouTube link, a file, or the sample lecture above.</div>`;
  $$(".lesson-card", box).forEach((c) => c.onclick = () => location.hash = `#/lesson/${c.dataset.id}`);
  clearTimers();
  onLive((e) => e.type === "lesson" && drawLessons());
  if (lessons.some((l) => !["ready", "failed"].includes(l.status))) every(15000, drawLessons);   // fallback if live updates drop
}

function statusBadge(l) {
  if (l.status === "ready") return `<span class="badge ready">Ready</span>`;
  if (l.status === "failed") return `<span class="badge failed">Failed</span>`;
  return `<span class="badge working"><span class="spinner" style="width:10px;height:10px"></span> ${esc(l.status)}</span>`;
}

function lessonCard(l) {
  const body = l.status === "ready"
    ? `<div>${l.topics.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>
       <div class="small muted">${esc(l.difficulty || "")} · ~${l.study_minutes || "?"} min ${engineBadge(l.engine)}</div>
       <div><div class="small muted">Your mastery</div>${meter(l.mastery)}</div>`
    : `<div class="small ${l.status === "failed" ? "error" : "muted"}">${esc(l.status_detail || "Waiting to start…")}</div>`;
  const src = l.source || {};
  const length = src.duration ? fmtTime(src.duration) : src.pages ? `${src.pages} page${src.pages > 1 ? "s" : ""}` : "";
  return `<div class="card lesson-card" data-id="${l.id}" tabindex="0">
    ${src.thumbnail ? `<img class="thumb" src="${esc(src.thumbnail)}" alt="" loading="lazy">` : ""}
    <div class="row spread"><span class="src-icon">${SOURCE_ICON[l.source_type] || "📘"}${length ? ` <span class="small muted">${length}</span>` : ""}</span>${statusBadge(l)}</div>
    <h3>${esc(l.title)}</h3>${l.mine ? "" : `<div class="small muted">Shared by ${esc(l.owner)}</div>`}${body}</div>`;
}

// ------------------------------------------------------------------ lesson

const LESSON_TABS = [["overview", "Overview", "Analyze"], ["chapters", "Chapters", "Analyze"], ["notes", "Notes", "Reports & Notes"],
  ["glossary", "Glossary", "Reports & Notes"], ["graph", "Knowledge graph", "Analyze"], ["chat", "Chat", "Chat with lecture"],
  ["quiz", "Quiz", "Practice & Review"], ["cards", "Flashcards", "Practice & Review"], ["explain", "Explain it back", "Practice & Review"],
  ["report", "Report & export", "Reports & Notes"], ["share", "Share", "Share"]];
const ACCESS_LABEL = { owner: "Owner", edit: "Can edit", reshare: "Can reshare", view: "View only" };
const canDo = (L, need) => ({ view: 1, reshare: 2, edit: 3, owner: 4 })[L.access] >= ({ view: 1, reshare: 2, edit: 3, owner: 4 })[need];

async function renderLesson(id, tab) {
  const fresh = state.lesson?.id !== id || !$("#lesson-panel");
  if (fresh || state.lesson.status !== "ready") {
    state.lesson = await api(`/api/lessons/${id}`);
    state.player = null;
    drawLessonShell();
  }
  const L = state.lesson;
  if (L.status !== "ready") {
    if (L.status !== "failed") {
      const check = async () => {
        const next = await api(`/api/lessons/${id}`);
        if (next.status !== L.status || next.status_detail !== L.status_detail) { state.lesson = next; drawLessonShell(); if (next.status === "ready") drawTab(tab); }
      };
      onLive((e) => e.type === "lesson" && e.lesson_id === id && check());
      every(15000, check);
    }
    return;
  }
  drawTab(tab);
}

function drawLessonShell() {
  const L = state.lesson;
  const ready = L.status === "ready";
  const a = L.analysis || {};
  app.innerHTML = `<div id="lesson-flow"></div>
    <div class="row spread" style="margin-bottom:14px">
      <div><a href="#/library" class="small">← Library</a>
        <h1 style="margin:4px 0">${esc(L.title)}</h1>
        <div class="row small muted">${SOURCE_ICON[L.source_type] || ""} ${esc(L.source_type)}${L.mine ? "" : ` · shared by ${esc(L.owner)} · <span class="chip">${ACCESS_LABEL[L.access]}</span>`}
          ${ready ? ` · ${esc(a.difficulty)} · ~${a.study_minutes} min ${engineBadge(L.engine)}` : ""}</div></div>
      <div class="row">
        ${ready ? `<a class="btn" href="/api/lessons/${L.id}/report.pdf">⬇ PDF report</a>` : ""}
        ${canDo(L, "edit") ? `<button id="rename">✎ Rename</button><button id="regen" title="Run extraction and analysis again">↻ Regenerate</button>` : ""}
        ${L.access === "owner" ? `<button class="danger" id="del">Delete</button>` : ""}
      </div>
    </div>
    ${ready ? `<div class="lesson-layout">
        <div class="card" id="source-card">${playerHtml(L)}${sourceDetails(L)}<div class="transcript" id="transcript">${transcriptHtml(L)}</div></div>
        <div class="card"><div class="tabs">${LESSON_TABS.map(([k, label]) => `<a href="#/lesson/${L.id}/${k}" data-tab="${k}">${label}</a>`).join("")}</div>
          <div id="lesson-panel"></div></div>
      </div>`
    : `<div class="card"><div id="lesson-panel">${L.status === "failed"
        ? `<div class="error"><b>Processing failed.</b> ${esc(L.status_detail)}</div>`
        : `<div class="row"><span class="spinner"></span><div><b>${esc(L.status)}…</b><div class="muted small">${esc(L.status_detail || "Queued")}</div></div></div>`}</div>
        ${sourceDetails(L, true)}</div>`}`;
  const el = $("#yt-player") || $("#media-player");
  state.player = el ? { kind: el.id === "yt-player" ? "youtube" : "media", el } : null;
  $("#regen")?.addEventListener("click", async () => {
    await api(`/api/lessons/${L.id}/regenerate`, { method: "POST" });
    toast("Regenerating…"); state.lesson = null; route();
  });
  $("#rename")?.addEventListener("click", async () => {
    const title = prompt("New title", L.title);
    if (!title || title === L.title) return;
    await api(`/api/lessons/${L.id}`, { method: "PUT", json: { title } });
    state.lesson = null; route();
  });
  $("#del")?.addEventListener("click", async () => {
    if (!confirm(`Delete “${L.title}” and all its notes, quizzes and progress?`)) return;
    await api(`/api/lessons/${L.id}`, { method: "DELETE" }); location.hash = "#/library";
  });
}

function playerHtml(L) {
  const src = `/api/lessons/${L.id}/media`;
  if (L.source_type === "youtube")
    return `<iframe id="yt-player" class="player" src="https://www.youtube.com/embed/${encodeURIComponent(L.source_ref)}?enablejsapi=1&rel=0"
      title="Lecture video" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>`;
  if (L.source_type === "video") return `<video id="media-player" class="player" controls preload="metadata" src="${src}"></video>`;
  if (L.source_type === "audio") return `<audio id="media-player" class="player" controls preload="metadata" src="${src}"></audio>`;
  if (L.source_type === "pdf") return `<iframe id="pdf-frame" class="player" style="aspect-ratio:3/4;background:#fff" src="${src}" title="PDF"></iframe>`;
  return `<h3 style="margin-bottom:0">Transcript</h3><p class="small muted">Click a timestamp anywhere to jump to that point.</p>`;
}

const bytes = (n) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} kB`;
const safeUrl = (u) => /^https:\/\//.test(u || "") ? u : "";

function transcriptSource(m) {
  if (m.transcript_source === "captions" && m.captions?.chosen) {
    const c = m.captions.chosen;
    return `${c.generated ? "Auto-generated" : "Human-made"} ${esc(c.language)} captions${c.translated_to ? ", translated to English" : ""}`;
  }
  if (m.transcript_source === "whisper") {
    const t = m.transcription || {};
    return `Transcribed locally with Whisper (${esc(t.model || t.engine || "")})`
      + (t.language ? ` · language ${esc(t.language)}${t.language_probability ? ` (${Math.round(t.language_probability * 100)}%)` : ""}` : "");
  }
  return m.transcript_source ? esc(m.transcript_source) : "";
}

function sourceDetails(L, open = false) {
  const m = L.source_meta || {};
  if (!Object.keys(m).length || L.source_type === "sample") return "";
  const rows = [];
  const add = (label, value) => value && rows.push(`<dt>${label}</dt><dd>${value}</dd>`);
  if (L.source_type === "youtube") {
    const ch = safeUrl(m.channel_url);
    add("Channel", m.channel && (ch ? `<a href="${esc(ch)}" target="_blank" rel="noopener">${esc(m.channel)}</a>` : esc(m.channel)));
    add("Published", m.upload_date && esc(m.upload_date));
    add("Length", m.duration && fmtTime(m.duration));
    add("Transcript", transcriptSource(m));
    add("Chapters", m.chapters?.length && m.chapters.map((c) => `<span class="ts" data-t="${+c.start || 0}">${fmtTime(+c.start || 0)}</span> ${esc(c.title)}`).join("<br>"));
    add("Source", safeUrl(m.url) && `<a href="${esc(m.url)}" target="_blank" rel="noopener">${esc(m.url)}</a>`);
    add("Description", m.description && `<details><summary>Show</summary><div class="desc">${esc(m.description)}</div></details>`);
  } else if (L.source_type === "audio" || L.source_type === "video") {
    add("File", m.filename && esc(m.filename));
    add("Format", m.container_long && esc(m.container_long));
    add("Length", m.duration && fmtTime(m.duration));
    add("Video", m.video && `${esc(m.video.codec)} · ${m.video.width}×${m.video.height}${m.video.fps ? ` · ${m.video.fps} fps` : ""}`);
    add("Audio", m.audio && `${esc(m.audio.codec)} · ${m.audio.sample_rate} Hz · ${m.audio.channels === 1 ? "mono" : m.audio.channels === 2 ? "stereo" : `${m.audio.channels} channels`}`);
    add("Size", m.size_bytes && bytes(m.size_bytes));
    add("Transcript", transcriptSource(m));
  } else if (L.source_type === "pdf") {
    add("File", m.filename && esc(m.filename));
    add("Title", m.title && esc(m.title));
    add("Author", m.author && esc(m.author));
    add("Pages", m.pages);
    const ocr = m.ocr_pages || [];
    add("Text", m.text_pages !== undefined && `${m.text_pages} page${m.text_pages === 1 ? "" : "s"} with a text layer` +
      (ocr.length ? `, ${ocr.length} scanned page${ocr.length === 1 ? "" : "s"} read with OCR (${Math.round((m.ocr_confidence || 0) * 100)}% confidence)` : ""));
    add("Size", m.size_bytes && bytes(m.size_bytes));
    documentRows(m.structure, add);
  } else {
    add("File", m.filename && esc(m.filename));
    add("Words", m.words);
  }
  speechRows(m, add);
  chunkingRows(m.chunking, add);
  return rows.length ? `<details class="source-info"${open ? " open" : ""}><summary>Source details</summary><dl>${rows.join("")}</dl></details>` : "";
}

// Phase 4: the topic outline, speakers and transcript cleaning found for a timed transcript.
function speechRows(m, add) {
  const sp = m.speech;
  if (!sp) return;
  if (sp.outline_method === "lexical" && sp.outline?.length)
    add("Outline", sp.outline.map((o) => `<span class="ts" data-t="${+o.start || 0}">${fmtTime(+o.start || 0)}</span>–${fmtTime(+o.end || 0)} ${esc(o.title)}`).join("<br>")
      + `<div class="small muted">Found from where the vocabulary changes</div>`);
  const who = sp.speakers;
  if (who) add("Speakers", who.people?.length
    ? who.people.map((p) => `${esc(p.name)} (${fmtTime(p.seconds)})`).join(", ") + (who.turns > 1 ? ` · ${who.turns} turns` : "")
    : esc(who.note || ""));
  const n = sp.normalization || {};
  const fixes = [[n.fillers_removed, "hesitation", "hesitations"], [n.repeats_removed, "repeated word", "repeated words"],
    [n.overlaps_removed, "caption echo", "caption echoes"], [n.duplicates_merged, "duplicate caption", "duplicate captions"],
    [n.cues_removed, "sound cue", "sound cues"], [n.timestamps_repaired, "timestamp", "timestamps"]]
    .filter(([v]) => v > 0).map(([v, one, many]) => `${v} ${v === 1 ? one : many}`);
  if (fixes.length) add("Cleaned", `Removed or repaired: ${fixes.join(", ")}`);
}

// Phase 4: how the lesson was cut into search passages (semantic chunking).
function chunkingRows(c, add) {
  if (!c || !c.chunks) return;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  add("Search passages", esc(plural(c.chunks, "passage", "passages") + (c.chapters ? ` in ${plural(c.chapters, "chapter", "chapters")}` : "")
    + ` · about ${c.median_words} words each`)
    + `<div class="small muted">Each stays within one section (and one page of a PDF), is cut where the vocabulary changes, and carries its chapter and topic for search</div>`);
}

const speakerName = (s) => s.speaker || "Another speaker";

// Phase 4: what the PDF's layout was read as, its headings as a contents list, and the furniture removed.
function documentRows(st, add) {
  if (!st) return;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  const parts = [[st.headings, "heading", "headings"], [st.paragraphs, "paragraph", "paragraphs"], [st.lists, "list", "lists"],
    [st.tables, "table", "tables"], [st.figures, "figure", "figures"], [st.references, "reference", "references"]]
    .filter(([n]) => n > 0).map(([n, one, many]) => plural(n, one, many));
  add("Structure", parts.length && esc(parts.join(" · ")) + (st.two_column_pages?.length
    ? `<div class="small muted">Read column by column on ${plural(st.two_column_pages.length, "two-column page", "two-column pages")}</div>` : ""));
  const heads = (st.outline || []).filter((h) => h.level <= 3);
  add("Contents", heads.length && heads.map((h) => `<div class="toc-${Math.min(h.level, 3)}"><span class="ts" data-page="${+h.page}">p. ${+h.page}</span> ${esc(h.title)}</div>`).join(""));
  const r = st.removed || {};
  const gone = [[r.page_numbers, "page number", "page numbers"], [r.headers, "running header", "running headers"],
    [r.footers, "running footer", "running footers"]].filter(([n]) => n > 0).map(([n, one, many]) => plural(n, one, many));
  if (gone.length) add("Left out", `${esc(gone.join(", "))}<div class="small muted">So they don't turn up in search, notes or quizzes</div>`);
}

// One PDF block, drawn as what it is. Lessons from before Phase 4 have no kind and are paragraphs.
function blockHtml(s) {
  switch (s.kind) {
    case "heading": return `<div class="doc-h doc-h${Math.min(s.level || 3, 4)}">${esc(s.text)}</div>`;
    case "list": return `<ul class="para">${(s.items || [s.text]).map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`;
    case "table": {
      const rows = s.rows || [];
      return `<div class="para doc-table">${s.caption ? `<div class="doc-caption">${esc(s.caption)}</div>` : ""}<div class="table-scroll"><table>${rows.map((r, n) =>
        `<tr>${r.map((c) => n === 0 ? `<th>${esc(c)}</th>` : `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</table></div></div>`;
    }
    case "figure": return `<div class="para doc-figure"><span class="badge" title="${s.image_bbox ? "An image on this page" : "A drawing on this page"}">Figure</span> ${esc(s.text).replace(/\n/g, "<br>")}</div>`;
    case "caption": return `<div class="para doc-caption">${esc(s.text)}</div>`;
    case "reference": return `<p class="para doc-ref">${esc(s.text)}</p>`;
    default: return `<p class="para">${esc(s.text)}</p>`;
  }
}

// An anchor where each chapter starts, so the Chapters tab can scroll the transcript to it.
function chapterAnchors(L) {
  const starts = new Set(((L.analysis || {}).sections || []).filter((c) => c.segments).map((c) => +c.segments[0]));
  return (i) => starts.has(i) ? `<span class="seg-anchor" id="seg-${i}"></span>` : "";
}

function transcriptHtml(L) {
  const anchor = chapterAnchors(L);
  const index = new Map(L.segments.map((s, i) => [s, i]));
  if (L.source_type === "pdf") {
    const pages = new Map();
    for (const s of L.segments) { if (!pages.has(s.page)) pages.set(s.page, []); pages.get(s.page).push(s); }
    const label = L.segments.some((s) => s.kind) ? "blocks" : "paragraphs";
    return `<p class="small muted">${L.segments.length} ${label} from ${pages.size} page${pages.size === 1 ? "" : "s"}. Click a page number to open it.</p>` +
      [...pages].map(([page, segs]) => {
        const ocr = segs.filter((s) => s.method === "ocr");
        const conf = ocr.length ? Math.round(ocr.reduce((a, s) => a + (s.confidence || 0), 0) / ocr.length * 100) : 0;
        const printed = segs[0].page_label && segs[0].page_label !== String(page) ? `<span class="small muted" title="The page number printed on the page">printed ${esc(segs[0].page_label)}</span>` : "";
        return `<div class="page-group"><div class="page-head"><span class="ts" data-page="${page}">p. ${page}</span>${printed}
            ${ocr.length ? `<span class="badge ocr" title="This page is a scanned image; its text was read with OCR">OCR ${conf}%</span>` : ""}</div>
          ${segs.map((s) => anchor(index.get(s)) + blockHtml(s)).join("")}</div>`;
      }).join("");
  }
  const topics = (L.source_meta?.speech?.outline || []).slice();
  let turn = null;
  return L.segments.map((s, i) => {
    if (s.start === null || s.start === undefined) return `${anchor(i)}<div class="seg"><span>${esc(s.text)}</span></div>`;
    let head = "";
    while (topics.length && +topics[0].start <= s.start + 0.001) head += `<div class="topic-head">${esc(topics.shift().title)}</div>`;
    if (s.turn !== undefined && s.turn !== turn) { head += `<div class="speaker-head">${esc(speakerName(s))}</div>`; turn = s.turn; }
    return `${anchor(i)}${head}<div class="seg" data-t="${s.start}"><span class="ts" data-t="${s.start}">${fmtTime(s.start)}</span><span>${esc(s.text)}</span></div>`;
  }).join("");
}

function drawTab(tab) {
  const L = state.lesson;
  const entry = LESSON_TABS.find(([k]) => k === tab) || LESSON_TABS[0];
  $("#lesson-flow").innerHTML = flow(entry[2]);
  $$(".tabs a[data-tab]").forEach((a) => a.classList.toggle("active", a.dataset.tab === entry[0]));
  const panel = $("#lesson-panel");
  ({ overview: tabOverview, chapters: tabChapters, notes: tabNotes, glossary: tabGlossary, graph: tabGraph, chat: tabChat,
     quiz: tabQuiz, cards: tabCards, explain: tabExplain, report: tabReport, share: tabShare }[entry[0]])(panel, L);
}

function tabOverview(panel, L) {
  const a = L.analysis;
  const mastery = Object.fromEntries((L.concept_mastery || []).map((c) => [c.term.toLowerCase(), c.mastery]));
  const overall = L.mastery;
  panel.innerHTML = `
    <div class="kv" style="margin-bottom:16px">
      <div><span class="small muted">Difficulty</span><b>${esc(a.difficulty)}</b></div>
      <div><span class="small muted">Study time</span><b>~${a.study_minutes} min</b></div>
      <div><span class="small muted">Key concepts</span><b>${a.concepts.length}</b></div>
      <div><span class="small muted">Your mastery</span><b>${overall ?? "–"}${overall != null ? "%" : ""}</b></div>
    </div>
    ${a.executive_summary ? `<h3>In brief</h3><p><b>${text(a.executive_summary)}</b></p>` : ""}
    <h3>Summary</h3><p>${text(a.summary)}</p>
    <p class="small muted">${esc(a.difficulty_reason)}</p>
    <h3>Topics</h3><div style="margin-bottom:14px">${a.topics.map((t) => `<span class="chip accent">${esc(t)}</span>`).join("")}</div>
    ${a.prerequisites?.length ? `<h3>Before you start</h3><ul>${a.prerequisites.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
    <h3>Key concepts</h3>
    <div class="stack" style="margin-bottom:16px">${a.concepts.map((c) => `
      <div class="concept"><div class="row spread"><span class="term">${esc(c.term)}</span>
        <span class="dots" title="Importance ${c.importance}/5">${"●".repeat(c.importance)}${"○".repeat(Math.max(0, 5 - c.importance))}</span></div>
        <div class="small">${text(c.definition)} ${text(c.loc || "")}</div>
        <div style="margin-top:6px">${meter(mastery[c.term.toLowerCase()])}</div></div>`).join("")}</div>
    ${a.detailed_summary?.length ? `<details class="detailed" style="margin-bottom:14px"><summary><b>Detailed summary</b>
      <span class="small muted">· concept by concept</span></summary>${a.detailed_summary.map((d) => `
      <div style="margin:8px 0"><b style="text-transform:capitalize">${esc(d.concept)}</b>${d.chapter ? ` <span class="small muted">· chapter ${+d.chapter}</span>` : ""}
        <div class="small">${text(d.text)}</div></div>`).join("")}</details>` : ""}
    <h3>Key points</h3><ul>${a.key_takeaways.map((t) => `<li>${text(t)}</li>`).join("")}</ul>
    <p class="small muted">${a.sections.length} chapters · ${(a.glossary || []).length} glossary terms · ${(a.relations || []).length} concept links —
      see the Chapters, Glossary and Knowledge graph tabs.</p>`;
}

const CHAPTER_METHOD = {
  headings: "Chapters follow the document's headings.",
  chapters: "Chapters are the video's own chapters.",
  lexical: "Chapters were found where the lecture's vocabulary changes.",
  model: "Chapters were proposed by the local AI.",
  whole: "The material is short, so it is one chapter.",
};

// Where a chapter is: a time range (clickable), a page range, or its locators for lessons from before Phase 5.
function chapterSpan(c) {
  if (c.start !== null && c.start !== undefined) {
    return `<span class="ts" data-t="${+c.start}">${fmtTime(+c.start)}</span>${c.end > c.start ? `–${fmtTime(+c.end)}` : ""}`;
  }
  if (c.page) {
    const open = `<span class="ts" data-page="${+c.page}">p. ${+c.page}</span>`;
    return c.end_page && c.end_page !== c.page ? `${open}–${+c.end_page}` : open;
  }
  return `${text(c.loc || "")}${c.end_loc && c.end_loc !== c.loc ? ` – ${text(c.end_loc)}` : ""}`;
}

function tabChapters(panel, L) {
  const chapters = L.analysis.sections;
  const method = CHAPTER_METHOD[L.analysis.chapter_method || chapters[0]?.method];
  const count = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  panel.innerHTML = `<p class="muted small">${method ? esc(method) + " " : "Chapters detected in the material. "}${L.source_type === "pdf" ? "Click a page to open it." : chapters.some((c) => c.start != null) ? "Click a time to jump there." : ""}</p>
    <div class="stack">${chapters.map((c, i) => {
      const linked = [...(c.concepts || []), ...(c.terms || [])];
      const practice = [c.questions && `<a href="#/lesson/${L.id}/quiz">${count(c.questions, "question", "questions")}</a>`,
        c.flashcards && `<a href="#/lesson/${L.id}/cards">${count(c.flashcards, "flashcard", "flashcards")}</a>`].filter(Boolean);
      return `<div class="concept">
      <div class="row spread"><b>${+(c.no || i + 1)}. ${esc(c.title)}</b><span class="small">${chapterSpan(c)}</span></div>
      ${c.summary ? `<p class="small" style="margin:4px 0">${text(c.summary)}</p>` : ""}
      ${c.points.length ? `<ul class="small" style="margin:4px 0 0">${c.points.map((p) => `<li>${text(p)}</li>`).join("")}</ul>` : ""}
      ${linked.length ? `<div style="margin-top:6px">${linked.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}
      ${c.segments || practice.length ? `<div class="row small muted" style="margin-top:6px;gap:12px">
        ${c.segments ? `<a href="javascript:void 0" class="seg-link" data-i="${+c.segments[0]}">Read it in the ${L.source_type === "pdf" ? "document" : "transcript"}</a>` : ""}
        ${practice.length ? `<span>Practice: ${practice.join(" · ")}</span>` : ""}</div>` : ""}</div>`;
    }).join("")}</div>`;
}

function tabGlossary(panel, L) {
  const terms = L.analysis.glossary || [];
  panel.innerHTML = `<div class="row spread" style="margin-bottom:10px"><span class="muted small">${terms.length} terms explained in this material, A–Z.</span>
      <input id="gloss-q" placeholder="Filter terms…" style="max-width:220px"></div>
    <div id="gloss-list"></div>`;
  const draw = (q = "") => {
    const hits = terms.filter((g) => (g.term + " " + g.definition).toLowerCase().includes(q.toLowerCase()));
    let letter = "";
    $("#gloss-list").innerHTML = hits.length ? hits.map((g) => {
      const first = g.term[0].toUpperCase(), head = first !== letter ? `<h3 style="margin:14px 0 6px">${esc(first)}</h3>` : "";
      letter = first;
      return `${head}<div class="list-row" style="display:block"><b style="text-transform:capitalize">${esc(g.term)}</b>
        <div class="small">${text(g.definition)} ${text(g.loc || "")}</div></div>`;
    }).join("") : `<div class="empty">No matching terms.</div>`;
  };
  $("#gloss-q").oninput = (e) => draw(e.target.value);
  draw();
}

/** Fruchterman-Reingold layout, computed once (deterministic) and scaled to fit the drawing area. */
function layoutGraph(nodes, edges, width, height) {
  const n = nodes.length, index = Object.fromEntries(nodes.map((nd, i) => [nd.id, i]));
  const k = Math.sqrt(1 / Math.max(n, 1));             // ideal edge length in a unit square
  const pos = nodes.map((_, i) => ({ x: Math.cos(i * 2.399963) * Math.sqrt(i / n) * 0.5,   // sunflower seed start
                                     y: Math.sin(i * 2.399963) * Math.sqrt(i / n) * 0.5 }));
  let temp = 0.12;
  for (let step = 0; step < 500; step++) {
    const disp = pos.map(() => ({ x: 0, y: 0 }));
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const dx = pos[i].x - pos[j].x, dy = pos[i].y - pos[j].y, d = Math.max(Math.hypot(dx, dy), 1e-4);
      const f = (k * k) / d;                             // repulsion
      disp[i].x += (dx / d) * f; disp[i].y += (dy / d) * f; disp[j].x -= (dx / d) * f; disp[j].y -= (dy / d) * f;
    }
    for (const e of edges) {
      const a = index[e.source], b = index[e.target];
      const dx = pos[a].x - pos[b].x, dy = pos[a].y - pos[b].y, d = Math.max(Math.hypot(dx, dy), 1e-4);
      const f = (d * d) / k;                             // attraction along edges
      disp[a].x -= (dx / d) * f; disp[a].y -= (dy / d) * f; disp[b].x += (dx / d) * f; disp[b].y += (dy / d) * f;
    }
    for (let i = 0; i < n; i++) {
      disp[i].x -= pos[i].x * 0.05; disp[i].y -= pos[i].y * 0.05;   // gentle gravity keeps loose nodes near
      const d = Math.max(Math.hypot(disp[i].x, disp[i].y), 1e-6), m = Math.min(d, temp);
      pos[i].x += (disp[i].x / d) * m; pos[i].y += (disp[i].y / d) * m;
    }
    temp *= 0.992;
  }
  const xs = pos.map((p) => p.x), ys = pos.map((p) => p.y);
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const mx = 80, my = 34;                                 // room for labels
  return pos.map((p) => ({ x: mx + ((p.x - x0) / (x1 - x0 || 1)) * (width - 2 * mx),
                           y: my + ((p.y - y0) / (y1 - y0 || 1)) * (height - 2 * my) }));
}

function tabGraph(panel, L) {
  const a = L.analysis, relations = a.relations || [];
  if (!relations.length) { panel.innerHTML = `<div class="empty">No concept links were found in this material.</div>`; return; }
  const importance = Object.fromEntries(a.concepts.map((c) => [c.term.toLowerCase(), c.importance]));
  const info = Object.fromEntries([...(a.glossary || []), ...a.concepts].map((g) => [g.term.toLowerCase(), g]));
  const ids = [...new Set(relations.flatMap((r) => [r.source.toLowerCase(), r.target.toLowerCase()]))];
  const nodes = ids.map((id) => ({ id, label: info[id]?.term || id, weight: importance[id] || 0 }));
  const edges = relations.map((r) => ({ source: r.source.toLowerCase(), target: r.target.toLowerCase(), relation: r.relation }));
  const W = 760, H = Math.max(420, Math.min(720, 60 * Math.sqrt(nodes.length) * 4));
  const pos = layoutGraph(nodes, edges, W, H);
  const at = Object.fromEntries(nodes.map((nd, i) => [nd.id, pos[i]]));
  panel.innerHTML = `<p class="muted small">How the ideas in this material connect. Bigger, darker nodes are key concepts. Click a node for its definition.</p>
    <svg viewBox="0 0 ${W} ${H}" class="graph" role="img" aria-label="Knowledge graph of ${nodes.length} concepts">
      <defs><marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M0,0 L10,5 L0,10 z" class="graph-arrow"/></marker></defs>
      ${edges.map((e) => { const s = at[e.source], t = at[e.target];
        return `<g class="edge" data-a="${esc(e.source)}" data-b="${esc(e.target)}"><line x1="${s.x}" y1="${s.y}" x2="${t.x}" y2="${t.y}" ${e.relation === "related to" ? "" : 'marker-end="url(#arrow)"'} class="${e.relation === "related to" ? "soft" : ""}"/>
          <title>${esc(info[e.source]?.term || e.source)} — ${esc(e.relation)} → ${esc(info[e.target]?.term || e.target)}</title>
          ${e.relation === "related to" ? "" : `<text x="${(s.x + t.x) / 2}" y="${(s.y + t.y) / 2 - 3}" class="edge-label">${esc(e.relation)}</text>`}</g>`; }).join("")}
      ${nodes.map((nd) => { const p = at[nd.id], r = 7 + nd.weight * 2.2;
        return `<g class="node ${nd.weight ? "key" : ""}" data-id="${esc(nd.id)}" tabindex="0"><circle cx="${p.x}" cy="${p.y}" r="${r}"/>
          <text x="${p.x}" y="${p.y - r - 4}" text-anchor="middle">${esc(nd.label)}</text></g>`; }).join("")}
    </svg>
    <div id="graph-info" class="concept" style="margin-top:10px"><span class="muted small">Select a concept to see its definition and links.</span></div>`;
  const show = (id) => {
    $$(".graph .node").forEach((g) => g.classList.toggle("sel", g.dataset.id === id));
    $$(".graph .edge").forEach((g) => g.classList.toggle("hi", g.dataset.a === id || g.dataset.b === id));
    const g = info[id], links = edges.filter((e) => e.source === id || e.target === id);
    $("#graph-info").innerHTML = `<b style="text-transform:capitalize">${esc(g?.term || id)}</b>
      <div class="small">${g ? `${text(g.definition)} ${text(g.loc || "")}` : ""}</div>
      <ul class="small" style="margin:6px 0 0">${links.map((e) => `<li>${esc(info[e.source]?.term || e.source)} <i>${esc(e.relation)}</i> ${esc(info[e.target]?.term || e.target)}</li>`).join("")}</ul>`;
  };
  $$(".graph .node").forEach((g) => { g.onclick = () => show(g.dataset.id); g.onkeydown = (e) => { if (e.key === "Enter") show(g.dataset.id); }; });
}

async function tabReport(panel, L) {
  const r = await api(`/api/lessons/${L.id}/report`);
  const p = r.provenance || {}, me = r.learner;
  const hasTimes = L.segments.some((s) => s.start !== null && s.start !== undefined);
  panel.innerHTML = `
    <div class="row" style="margin-bottom:14px">
      <a class="btn primary" href="/api/lessons/${L.id}/report.pdf">⬇ Lecture report (PDF)</a>
      <a class="btn" href="/api/lessons/${L.id}/flashcards.apkg" title="Import into Anki: File → Import">⬇ Anki deck (${L.flashcard_count} cards)</a>
      <a class="btn" href="/api/lessons/${L.id}/notes.md">⬇ Notes (.md)</a>
      ${hasTimes ? `<a class="btn" href="/api/lessons/${L.id}/transcript.srt">⬇ Subtitles (.srt)</a>` : ""}
      <a class="btn" href="/api/lessons/${L.id}/transcript.txt">⬇ Transcript (.txt)</a>
    </div>
    <div class="kv" style="margin-bottom:14px">
      <div><span class="small muted">Length</span><b style="font-size:.95rem">${esc(r.meta.length)}</b></div>
      <div><span class="small muted">Your mastery</span><b>${me.mastery ?? "–"}${me.mastery != null ? "%" : ""}</b></div>
      <div><span class="small muted">Quiz accuracy</span><b>${me.quiz_accuracy ?? "–"}${me.quiz_accuracy != null ? "%" : ""}</b></div>
      <div><span class="small muted">Cards reviewed</span><b>${me.cards_reviewed}</b></div>
    </div>
    <h3>How this was generated</h3>
    <table class="small prov">
      <tr><td>Engine</td><td>${engineBadge(p.engine)} ${esc(p.model || "")}</td></tr>
      ${p.model_digest ? `<tr><td>Model version</td><td><code>${esc(p.model_digest.slice(0, 19))}</code></td></tr>` : ""}
      <tr><td>Settings</td><td><code>${esc(JSON.stringify(p.options || {}))}</code> · prompt ${esc(p.prompt_version || "")}</td></tr>
      <tr><td>Search index</td><td>${p.embedding_model ? `${esc(p.embedding_model)} · ${p.indexed_chunks} passages` : "keyword search (no embedding model)"}</td></tr>
      <tr><td>Generated</td><td>${p.generated_at ? new Date(p.generated_at * 1000).toLocaleString() : ""}${p.seconds ? ` in ${p.seconds}s` : ""}</td></tr>
      <tr><td>Input fingerprint</td><td><code title="SHA-256 of the transcript">${esc((p.input_sha256 || "").slice(0, 16))}…</code>
        ${L.source_sha256 ? ` · file <code title="SHA-256 of the uploaded file">${esc(L.source_sha256.slice(0, 16))}…</code>` : ""}</td></tr>
    </table>
    <p class="small muted">Same material + same model version + same settings reproduce the same study kit. Every bracketed reference points to where a statement comes from.</p>`;
}

function tabNotes(panel, L) {
  panel.innerHTML = `<div class="row spread" style="margin-bottom:8px"><span class="muted small">Generated report &amp; study notes — timestamps are clickable.</span>
    <a class="btn" href="/api/lessons/${L.id}/notes.md">⬇ Download</a></div><div class="md">${md(L.notes_md)}</div>`;
}

async function tabChat(panel, L) {
  const concepts = L.analysis.concepts.slice(0, 3).map((c) => c.term);
  const suggestions = ["Summarise this in 5 bullet points", ...concepts.map((c) => `Explain ${c} with a simple example`), "What should I revise first?"];
  panel.innerHTML = `<div class="chat">
      <div class="row spread"><span class="small muted">Ask anything about this material. Answers cite where it's covered.</span>
        <button class="ghost small" id="clear-chat">Clear</button></div>
      <div class="log" id="chat-log"></div>
      <div class="suggest">${suggestions.map((s) => `<button type="button">${esc(s)}</button>`).join("")}</div>
      <form id="chat-form"><input name="m" placeholder="Ask about the lecture…" autocomplete="off" required><button class="primary">Send</button></form>
    </div>`;
  const log = $("#chat-log");
  const add = (role, content, into = log) => {
    const div = document.createElement("div");
    div.className = `msg ${role === "user" ? "user" : "ai"}`;
    div.innerHTML = role === "user" ? text(content) : `<div class="md">${md(content)}</div>`;
    into.appendChild(div); log.scrollTop = log.scrollHeight; return div;
  };
  const send = async (message) => {
    add("user", message);
    const pending = add("assistant", "…");
    pending.innerHTML = `<span class="spinner"></span> Thinking…`;
    try {
      const r = await api(`/api/lessons/${L.id}/chat`, { json: { message } });
      pending.innerHTML = `<div class="md">${md(r.reply)}</div>`;
    } catch (err) { pending.innerHTML = `<span class="error">${esc(err.message)}</span>`; }
    log.scrollTop = log.scrollHeight;
  };
  // Handlers go on before the history loads, so an early Enter is handled rather than lost.
  $("#chat-form").onsubmit = (e) => { e.preventDefault(); const m = e.target.m.value.trim(); if (m) { e.target.reset(); send(m); } };
  $$(".suggest button", panel).forEach((b) => b.onclick = () => send(b.textContent));
  const earlier = document.createElement("div");   // history renders above anything sent meanwhile
  log.appendChild(earlier);
  const history = await api(`/api/lessons/${L.id}/chat`);
  if (!history.length) add("assistant", `Hi! I've studied **${L.title}**. Ask me to explain a concept, quiz you, or clarify something from the lecture.`, earlier);
  history.forEach((m) => add(m.role, m.content, earlier));
  $("#clear-chat").onclick = async () => { await api(`/api/lessons/${L.id}/chat`, { method: "DELETE" }); tabChat(panel, L); };
}

function tabQuiz(panel, L) {
  if (!L.quiz.length) { panel.innerHTML = `<div class="empty">No quiz questions could be generated for this material.</div>`; return; }
  let right = 0, answered = 0;
  panel.innerHTML = `<div class="row spread" style="margin-bottom:12px"><span class="muted small">Answer each question — you'll get instant feedback. Results feed your mastery score.</span>
      <b id="quiz-score">0 / ${L.quiz.length}</b></div>
    <div class="stack">${L.quiz.map((q, i) => `<div class="q" data-q="${q.id}">
      <div class="row spread"><b>Q${i + 1}.</b><span class="chip">${esc(q.bloom)}</span></div>
      <div>${text(q.question)}</div>
      <div class="opts">${q.options.map((o, j) => `<button data-j="${j}">${String.fromCharCode(65 + j)}. ${text(o)}</button>`).join("")}</div>
      <div class="why hidden"></div></div>`).join("")}</div>
    <div class="row" style="margin-top:14px"><button id="retake">↺ Retake</button></div>`;
  $$(".q", panel).forEach((box) => $$(".opts button", box).forEach((btn) => btn.onclick = async () => {
    if (box.dataset.done) return;
    box.dataset.done = 1;
    const r = await api(`/api/quiz/${box.dataset.q}/attempt`, { json: { chosen: +btn.dataset.j } });
    $$(".opts button", box).forEach((b) => { b.disabled = true; if (+b.dataset.j === r.answer_index) b.classList.add("right"); });
    if (!r.correct) btn.classList.add("wrong");
    const why = $(".why", box); why.innerHTML = `${r.correct ? "✅ Correct." : "❌ Not quite."} ${text(r.explanation)}`; why.classList.remove("hidden");
    answered++; if (r.correct) right++;
    $("#quiz-score").textContent = `${right} / ${L.quiz.length}`;
    if (answered === L.quiz.length) toast(`Quiz complete: ${right}/${L.quiz.length} (${Math.round(100 * right / L.quiz.length)}%)`);
  }));
  $("#retake").onclick = () => tabQuiz(panel, L);
}

async function tabCards(panel, L) {
  const data = await api(`/api/lessons/${L.id}/cards`);
  const queue = data.due;
  const draw = () => {
    if (!queue.length) {
      const next = data.next_due_at ? new Date(data.next_due_at * 1000).toLocaleString() : null;
      panel.innerHTML = `<div class="empty"><div style="font-size:2rem">🎉</div><b>All caught up.</b>
        <p>${data.total} cards in this deck.${next ? ` Next review: ${esc(next)}.` : ""}</p>
        <p class="small">Spaced repetition (SM-2) schedules each card just before you'd forget it.</p></div>`;
      return;
    }
    const c = queue[0];
    panel.innerHTML = `<div class="row spread" style="margin-bottom:10px"><span class="muted small">${queue.length} due · click the card to flip</span>
        <span class="chip">${esc(c.concept)}</span></div>
      <div class="flash" id="flash" tabindex="0"><div class="inner">
        <div class="face front">${text(c.front)}</div><div class="face back">${text(c.back)}</div></div></div>
      <div class="grades hidden" id="grades">
        <button data-g="again" class="danger">Again</button><button data-g="hard">Hard</button><button data-g="good" class="primary">Good</button><button data-g="easy">Easy</button></div>`;
    const flash = $("#flash");
    const flip = () => { flash.classList.toggle("flipped"); $("#grades").classList.remove("hidden"); };
    flash.onclick = (e) => { if (!e.target.closest(".ts")) flip(); };
    flash.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } };
    $$("#grades button").forEach((b) => b.onclick = async () => {
      const r = await api(`/api/cards/${c.id}/review`, { json: { grade: b.dataset.g } });
      queue.shift();
      if (b.dataset.g === "again") queue.push(c); // relearn in this session
      toast(r.interval_days < 1 ? "See it again soon" : `Next review in ${Math.round(r.interval_days)} day${Math.round(r.interval_days) === 1 ? "" : "s"}`);
      draw();
    });
  };
  draw();
}

function tabExplain(panel, L) {
  const seen = new Set(L.analysis.concepts.map((c) => c.term.toLowerCase()));
  const concepts = [...L.analysis.concepts, ...(L.analysis.glossary || []).filter((g) => !seen.has(g.term.toLowerCase()))];
  panel.innerHTML = `<p class="muted small">The Feynman technique: explain a concept in your own words, as if teaching a friend. The companion grades your explanation and shows what you missed.</p>
    <form id="explain-form" class="stack">
      <div><label for="ec">Concept</label><select id="ec" name="concept">${concepts.map((c) => `<option>${esc(c.term)}</option>`).join("")}</select></div>
      <div><label for="et">Your explanation</label><textarea id="et" name="text" required placeholder="In my own words…"></textarea></div>
      <button class="primary">Check my understanding</button></form>
    <div id="explain-result" style="margin-top:16px"></div>`;
  $("#explain-form").onsubmit = async (e) => {
    e.preventDefault();
    const btn = $("button", e.target); btn.disabled = true;
    const out = $("#explain-result"); out.innerHTML = `<span class="spinner"></span> Evaluating…`;
    try {
      const r = await api(`/api/lessons/${L.id}/explain`, { json: Object.fromEntries(new FormData(e.target)) });
      out.innerHTML = `<div class="card" style="box-shadow:none">
        <div class="row"><div class="ring" style="--v:${r.score}"><span>${r.score}</span></div>
          <div style="flex:1"><b>${r.score >= 75 ? "Great understanding" : r.score >= 45 ? "Getting there" : "Needs more work"}</b>
          <p style="margin:4px 0 0">${esc(r.feedback)}</p></div>${engineBadge(r.engine)}</div>
        ${r.strengths.length ? `<h4 style="margin-top:14px">What you covered</h4><div>${r.strengths.map((s) => `<span class="chip" style="background:var(--good-bg);color:var(--good)">${esc(s)}</span>`).join("")}</div>` : ""}
        ${r.gaps.length ? `<h4 style="margin-top:10px">What's missing</h4><div>${r.gaps.map((s) => `<span class="chip" style="background:var(--bad-bg);color:var(--bad)">${esc(s)}</span>`).join("")}</div>` : ""}
        <h4 style="margin-top:10px">Model answer</h4><p>${text(r.model_answer)}</p></div>`;
    } catch (err) { out.innerHTML = `<div class="error">${esc(err.message)}</div>`; }
    btn.disabled = false;
  };
}

async function tabShare(panel, L) {
  if (!canDo(L, "reshare")) {
    panel.innerHTML = `<div class="empty">You have <b>view-only</b> access to this lesson, so you can't share it on. Ask ${esc(L.owner)} for reshare access.</div>`;
    return;
  }
  const [groups, conns, access] = await Promise.all([api("/api/groups"), api("/api/connections"), api(`/api/lessons/${L.id}/access`)]);
  const joined = groups.filter((g) => g.joined), friends = conns.connected;
  const maxLevel = L.access === "owner" ? 3 : { view: 1, reshare: 2, edit: 3 }[L.access];
  const levels = [["view", "View — study only"], ["reshare", "Reshare — study and share on"], ["edit", "Edit — also rename & regenerate"]]
    .filter((_, i) => i < maxLevel);
  panel.innerHTML = `<p class="muted small">Share this lesson — notes, quiz, flashcards and chat — with a study group or a connection.
      Each person's progress stays their own.</p>
    <form id="share-form" class="stack">
      <div class="row">
        <div style="flex:2;min-width:200px"><label for="target">Share with</label><select id="target" name="target" required>
          ${joined.length ? `<optgroup label="Study groups">${joined.map((g) => `<option value="g${g.id}">👥 ${esc(g.name)}</option>`).join("")}</optgroup>` : ""}
          ${friends.length ? `<optgroup label="Connections">${friends.map((p) => `<option value="u${p.id}">👤 ${esc(p.display_name)} (@${esc(p.username)})</option>`).join("")}</optgroup>` : ""}
        </select></div>
        <div style="flex:1;min-width:180px"><label for="perm">Permission</label><select id="perm" name="permission">
          ${levels.map(([k, label]) => `<option value="${k}">${label}</option>`).join("")}</select></div>
      </div>
      <div><label for="note">Note (optional)</label><input id="note" name="note" maxlength="300" placeholder="e.g. Great for revising chapter 3"></div>
      <button class="primary" ${joined.length || friends.length ? "" : "disabled"}>Share</button>
      ${joined.length || friends.length ? "" : `<p class="small muted">Join a study group or connect with someone in <a href="#/community">Community</a> first.</p>`}
    </form>
    <h3 style="margin-top:20px">${L.access === "owner" ? "Who has access" : "People you've shared with"}</h3>
    <div id="access-list">${access.grants.length ? access.grants.map((g) => `<div class="list-row">
        <div>${g.group_id ? `👥 <b>${esc(g.group_name)}</b> <span class="small muted">group</span>` : `👤 <b>${esc(g.user_name)}</b> <span class="small muted">@${esc(g.username)}</span>`}
          <div class="small muted">shared by ${esc(g.granted_by)}${g.note ? ` — “${esc(g.note)}”` : ""}</div></div>
        <div class="row">${L.access === "owner"
          ? `<select data-share="${g.id}" aria-label="Permission">${["view", "reshare", "edit"].map((k) => `<option value="${k}" ${k === g.permission ? "selected" : ""}>${ACCESS_LABEL[k]}</option>`).join("")}</select>`
          : `<span class="chip">${ACCESS_LABEL[g.permission]}</span>`}
          <button class="danger small" data-revoke="${g.id}">Revoke</button></div></div>`).join("")
      : `<p class="muted small">Not shared with anyone yet.</p>`}</div>`;
  $("#share-form").onsubmit = async (e) => {
    e.preventDefault();
    const t = e.target.target.value, body = { note: e.target.note.value, permission: e.target.permission.value };
    body[t[0] === "g" ? "group_id" : "user_id"] = +t.slice(1);
    try { await api(`/api/lessons/${L.id}/share`, { json: body }); toast("Shared!"); tabShare(panel, L); }
    catch (err) { toast(err.message); }
  };
  $$("[data-share]", panel).forEach((sel) => sel.onchange = async () => {
    await api(`/api/shares/${sel.dataset.share}`, { method: "PUT", json: { permission: sel.value } }); toast("Permission updated");
  });
  $$("[data-revoke]", panel).forEach((b) => b.onclick = async () => {
    await api(`/api/shares/${b.dataset.revoke}`, { method: "DELETE" }); toast("Access revoked"); tabShare(panel, L);
  });
}

// ------------------------------------------------------------------ community

function personButton(p) {
  return { none: `<button class="primary" data-connect="${p.id}">Connect</button>`,
    outgoing: `<button data-cancel="${p.id}" title="Cancel request">Requested ✕</button>`,
    incoming: `<button class="primary" data-connect="${p.id}">Accept request</button>`,
    connected: `<a class="btn" href="#/messages/${p.id}">💬 Message</a>` }[p.status];
}

function personRow(p) {
  return `<div class="list-row"><div class="person">${avatar(p.display_name)}<div>
      <b>${esc(p.display_name)}</b> <span class="muted small">@${esc(p.username)} · ${p.lessons} lesson${p.lessons === 1 ? "" : "s"}</span>
      ${p.bio ? `<div class="small">${esc(p.bio)}</div>` : ""}
      <div>${p.shared_topics.length ? p.shared_topics.map((t) => `<span class="chip accent">${esc(t)}</span>`).join("") : `<span class="small muted">No shared topics yet</span>`}</div></div></div>
    <div style="text-align:right;min-width:120px"><div class="small muted">${p.match}% match</div>${personButton(p)}</div></div>`;
}

function wirePeople(root, refresh) {
  $$("[data-connect]", root).forEach((b) => b.onclick = async () => {
    const r = await api(`/api/people/${b.dataset.connect}/connect`, { method: "POST" });
    toast(r.status === "connected" ? "You're connected" : "Request sent"); refresh(); pollBadges();
  });
  $$("[data-cancel]", root).forEach((b) => b.onclick = async () => { await api(`/api/people/${b.dataset.cancel}/connect`, { method: "DELETE" }); refresh(); });
}

async function renderCommunity() {
  const [people, groups, conns] = await Promise.all([api("/api/people"), api("/api/groups"), api("/api/connections")]);
  onLive((e) => e.type === "connection" && location.hash.startsWith("#/community") && renderCommunity());
  app.innerHTML = `${flow("Connect", "Share", "Collaborate")}
    <div class="card" style="margin-bottom:16px">
      <form id="find-form" class="row"><input name="q" placeholder="Find people by @username or name" minlength="2" required style="flex:1;min-width:220px">
        <button class="primary">Search</button></form>
      <div id="find-results"></div>
    </div>
    ${conns.incoming.length ? `<div class="card" style="margin-bottom:16px"><h3>Connection requests</h3>${conns.incoming.map((r) => `<div class="list-row">
        <div class="person">${avatar(r.display_name)}<div><b>${esc(r.display_name)}</b> <span class="small muted">@${esc(r.username)} wants to connect</span></div></div>
        <div class="row"><button class="primary" data-accept="${r.request_id}">Accept</button><button data-decline="${r.request_id}">Decline</button></div></div>`).join("")}</div>` : ""}
    <div class="two">
      <div class="card"><h2>People</h2><p class="muted small">Suggested learners, ranked by how much their study topics overlap with yours.
          ${conns.connected.length ? `You have ${conns.connected.length} connection${conns.connected.length === 1 ? "" : "s"}.` : ""}</p>
        <div id="people">${people.length ? people.map(personRow).join("") : `<div class="empty">No other learners yet. Ask a classmate to create an account.</div>`}</div></div>
      <div class="card"><h2>Study groups</h2>
        <form id="group-form" class="stack" style="margin-bottom:14px">
          <div class="row"><input name="name" placeholder="New group name, e.g. ML Revision Squad" required minlength="2" style="flex:1"><button class="primary">Create</button></div>
          <input name="description" placeholder="What is this group for? (optional)"></form>
        <div>${groups.length ? groups.map((g) => `<div class="list-row"><div><b>${esc(g.name)}</b>
            <div class="small muted">${g.members} member${g.members === 1 ? "" : "s"} · ${g.shared} shared lesson${g.shared === 1 ? "" : "s"}</div>
            ${g.description ? `<div class="small">${esc(g.description)}</div>` : ""}</div>
            ${g.joined ? `<a class="btn primary" href="#/group/${g.id}">Open</a>` : `<button data-join="${g.id}">Join</button>`}</div>`).join("")
          : `<div class="empty">No groups yet — create the first one.</div>`}</div></div>
    </div>`;
  wirePeople($("#people"), renderCommunity);
  $$("[data-accept]").forEach((b) => b.onclick = async () => { await api(`/api/connections/${b.dataset.accept}/accept`, { method: "POST" }); toast("Connected"); pollBadges(); renderCommunity(); });
  $$("[data-decline]").forEach((b) => b.onclick = async () => { await api(`/api/connections/${b.dataset.decline}/decline`, { method: "POST" }); pollBadges(); renderCommunity(); });
  $("#find-form").onsubmit = async (e) => {
    e.preventDefault();
    const box = $("#find-results");
    try {
      const hits = await api(`/api/users/search?q=${encodeURIComponent(e.target.q.value)}`);
      box.innerHTML = hits.length ? hits.map(personRow).join("") : `<p class="muted small" style="margin-top:10px">Nobody matches “${esc(e.target.q.value)}”.</p>`;
      wirePeople(box, () => e.target.requestSubmit());
    } catch (err) { box.innerHTML = `<p class="error" style="margin-top:10px">${esc(err.message)}</p>`; }
  };
  $$("[data-join]").forEach((b) => b.onclick = async () => { await api(`/api/groups/${b.dataset.join}/join`, { method: "POST" }); location.hash = `#/group/${b.dataset.join}`; });
  $("#group-form").onsubmit = async (e) => {
    e.preventDefault();
    try { const r = await api("/api/groups", { json: Object.fromEntries(new FormData(e.target)) }); location.hash = `#/group/${r.id}`; }
    catch (err) { toast(err.message); }
  };
}

// ------------------------------------------------------------------ private messages

async function renderMessages(peerId) {
  const [convos, conns] = await Promise.all([api("/api/messages"), api("/api/connections")]);
  const known = new Set(convos.map((c) => c.peer_id));
  const others = conns.connected.filter((c) => !known.has(c.id));
  app.innerHTML = `${flow("Connect", "Collaborate")}
    <div class="lesson-layout" style="grid-template-columns:minmax(0,4fr) minmax(0,8fr)">
      <div class="card"><h2>Messages</h2><p class="small muted">Private conversations with your connections.</p>
        ${convos.map((c) => `<a class="list-row convo ${c.peer_id === peerId ? "active" : ""}" href="#/messages/${c.peer_id}">
          <div class="person">${avatar(c.display_name)}<div><b>${esc(c.display_name)}</b><div class="small muted">${esc((c.last_body || "").slice(0, 60))}</div></div></div>
          ${c.unread ? `<span class="count">${c.unread}</span>` : ""}</a>`).join("")}
        ${others.length ? `<h4 style="margin:14px 0 4px">Start a conversation</h4>${others.map((c) => `<a class="list-row convo" href="#/messages/${c.id}">
          <div class="person">${avatar(c.display_name)}<div><b>${esc(c.display_name)}</b><div class="small muted">@${esc(c.username)}</div></div></div></a>`).join("")}` : ""}
        ${!convos.length && !others.length ? `<div class="empty small">Connect with people in <a href="#/community">Community</a> to message them.</div>` : ""}
      </div>
      <div class="card chat" id="dm-pane">${peerId ? "" : `<div class="empty">Choose a conversation.</div>`}</div>
    </div>`;
  if (!peerId) return;
  const pane = $("#dm-pane");
  const first = await api(`/api/messages/${peerId}`);
  pane.innerHTML = `<h3>💬 ${esc(first.peer.display_name)} <span class="small muted">@${esc(first.peer.username)}</span></h3>
    <div class="log" id="dm-log"></div>
    ${first.can_send ? `<form id="dm-form"><input name="m" placeholder="Write a private message…" autocomplete="off" required><button class="primary">Send</button></form>`
      : `<p class="small muted">You're no longer connected with ${esc(first.peer.display_name)}, so you can't send new messages.</p>`}`;
  const log = $("#dm-log");
  let last = 0;
  const add = (msgs) => {
    for (const m of msgs) {
      last = m.id;
      const div = document.createElement("div");
      div.className = `msg ${m.sender_id === state.me.id ? "mine" : ""}`;
      div.innerHTML = `<div class="who">${new Date(m.created_at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</div>${text(m.body)}`;
      log.appendChild(div);
    }
    if (msgs.length) log.scrollTop = log.scrollHeight;
  };
  add(first.messages);
  if (!last) log.innerHTML = `<div class="empty small">No messages yet. Say hello 👋</div>`;
  $("a.convo.active .count")?.remove();
  pollBadges();
  const fetchNew = async () => { const r = await api(`/api/messages/${peerId}?after=${last}`); if (r.messages.length && !last) log.innerHTML = ""; add(r.messages); };
  onLive((e) => e.type === "dm" && e.from === peerId && fetchNew());
  every(30000, fetchNew);
  $("#dm-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const content = e.target.m.value.trim(); if (!content) return;
    e.target.reset();
    try {
      await api(`/api/messages/${peerId}`, { json: { content } });
      if (!last) log.innerHTML = "";
      add((await api(`/api/messages/${peerId}?after=${last}`)).messages);
    } catch (err) { toast(err.message); }
  });
}

async function renderGroup(id) {
  const [info, shared] = await Promise.all([api(`/api/groups/${id}`), api(`/api/groups/${id}/lessons`)]);
  const g = { ...info, lessons: shared.lessons, members: shared.members };
  app.innerHTML = `${flow("Share", "Collaborate", "Evaluate")}
    <div class="row spread" style="margin-bottom:14px"><div><a href="#/community" class="small">← Community</a><h1 style="margin:4px 0">👥 ${esc(g.name)}</h1>
      <div class="muted">${esc(g.description)}</div></div><button id="leave">Leave group</button></div>
    <div class="lesson-layout" style="grid-template-columns:minmax(0,7fr) minmax(0,5fr)">
      <div class="card chat"><h3>Group chat</h3>
        <div class="log" id="group-log"></div>
        <p class="small muted" style="margin:0 0 6px">Tip: start a message with <code>/ask</code> and the AI companion answers from this group's shared material.</p>
        <form id="group-form"><input name="m" placeholder="Message the group… or /ask what is overfitting?" autocomplete="off" required><button class="primary">Send</button></form></div>
      <div class="stack">
        <div class="card"><h3>Shared material</h3>${g.lessons.length ? g.lessons.map((l) => `<div class="list-row"><div>
            <a href="#/lesson/${l.id}">${SOURCE_ICON[l.source_type] || ""} ${esc(l.title)}</a>
            <div class="small muted">by ${esc(l.shared_by)}${l.note ? ` — “${esc(l.note)}”` : ""}</div></div></div>`).join("")
          : `<p class="muted small">Nothing shared yet. Open a lesson and use its Share tab.</p>`}</div>
        <div class="card"><h3>Members' progress</h3><p class="small muted">Average mastery on this group's shared lessons.</p>
          ${g.members.map((m) => `<div class="list-row"><div class="person">${avatar(m.display_name)}<div><b>${esc(m.display_name)}</b>
            <div class="small muted">@${esc(m.username)}</div></div></div><div style="width:40%">${meter(m.mastery)}
            <div class="small muted" style="text-align:right">${m.mastery ?? "–"}${m.mastery != null ? "%" : ""}</div></div></div>`).join("")}</div>
      </div>
    </div>`;
  const log = $("#group-log");
  let last = 0;
  const load = async () => {
    const msgs = await api(`/api/groups/${id}/messages?after=${last}`);
    for (const m of msgs) {
      last = m.id;
      const mine = m.user_id === state.me.id, ai = m.user_id === null;
      const div = document.createElement("div");
      div.className = `msg ${mine ? "mine" : ai ? "ai" : ""}`;
      div.innerHTML = `<div class="who">${ai ? "🧠 " : ""}${esc(m.author)} · ${new Date(m.created_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>
        ${ai ? `<div class="md">${md(m.content)}</div>` : text(m.content)}`;
      log.appendChild(div);
    }
    if (msgs.length) log.scrollTop = log.scrollHeight;
  };
  $("#group-form").onsubmit = async (e) => {
    e.preventDefault();
    const content = e.target.m.value.trim(); if (!content) return;
    e.target.reset();
    if (!last) log.innerHTML = "";
    const btn = $("button", e.target); btn.disabled = true;
    try { await api(`/api/groups/${id}/messages`, { json: { content } }); await load(); }
    catch (err) { toast(err.message); }
    btn.disabled = false;
  };
  await load();
  if (!last && !log.children.length) log.innerHTML = `<div class="empty small">No messages yet. Say hello 👋</div>`;
  onLive((e) => e.type === "group_message" && e.group_id === id && load());
  every(30000, load);
  $("#leave").onclick = async () => { await api(`/api/groups/${id}/leave`, { method: "POST" }); location.hash = "#/community"; };
}

// ------------------------------------------------------------------ evaluate

const PROFILE_LABELS = { remember: "Remember (recall facts)", understand: "Understand (meaning)", apply: "Apply", analyze: "Analyze",
  explain: "Explain (Feynman)", recall: "Flashcard recall" };

async function renderProgress() {
  const p = await api("/api/progress");
  const maxAct = Math.max(1, ...p.activity.map((a) => a.count));
  const profile = Object.entries(p.cognitive_profile);
  app.innerHTML = `${flow("Evaluate")}
    <h1>Your progress</h1>
    <div class="tiles">
      <div class="card tile"><div class="v">${p.lessons.length}</div><div class="l">Lessons</div></div>
      <div class="card tile"><div class="v">${p.quiz_accuracy ?? "–"}${p.quiz_accuracy != null ? "%" : ""}</div><div class="l">Quiz accuracy (${p.quiz_attempts} answers)</div></div>
      <div class="card tile"><div class="v">${p.streak} 🔥</div><div class="l">Day streak</div></div>
      <div class="card tile"><div class="v">${p.due_cards}</div><div class="l">Flashcards due</div></div>
      <div class="card tile"><div class="v">${p.explanations}</div><div class="l">Explanations graded</div></div>
    </div>
    <div class="two" style="margin-bottom:16px">
      <div class="card"><h3>Cognitive profile</h3><p class="small muted">How well you do at each level of understanding (Bloom's taxonomy).</p>
        <div class="bars">${profile.length ? profile.map(([k, v]) => `<div class="bar"><span>${esc(PROFILE_LABELS[k] || k)}</span>${meter(v)}<b>${v}%</b></div>`).join("")
          : `<div class="empty">Take a quiz, review flashcards or explain a concept to build your profile.</div>`}</div></div>
      <div class="card"><h3>Activity · last 14 days</h3>
        <div class="spark">${p.activity.map((a) => `<div style="height:${(100 * a.count) / maxAct}%" title="${esc(a.day)}: ${a.count}"></div>`).join("")}</div>
        <div class="row spread small muted"><span>${esc(p.activity[0].day)}</span><span>today</span></div></div>
    </div>
    <div class="two">
      <div class="card"><h3>Concept mastery</h3><p class="small muted">Weakest first. Combines quiz answers (40%), explanations (40%) and flashcard recall (20%).</p>
        ${p.concepts.length ? p.concepts.map((c) => `<div class="list-row"><div><b style="text-transform:capitalize">${esc(c.term)}</b>
          <div class="small muted"><a href="#/lesson/${c.lesson_id}">${esc(c.lesson)}</a></div></div>
          <div style="width:45%">${meter(c.mastery)}<div class="small muted" style="text-align:right">${c.mastery}%</div></div></div>`).join("")
        : `<div class="empty">No practice yet.</div>`}</div>
      <div class="stack">
        <div class="card"><div class="row spread"><h3 style="margin:0">AI learning report</h3><button class="primary" id="report-btn">Generate</button></div>
          <div id="report" style="margin-top:10px" class="muted small">A coach's summary of your strengths, gaps and what to study next.</div></div>
        <div class="card"><h3>Lessons</h3>${p.lessons.length ? p.lessons.map((l) => `<div class="list-row"><a href="#/lesson/${l.id}">${esc(l.title)}</a>
          <div style="width:40%">${meter(l.mastery)}</div></div>`).join("") : `<div class="empty">No lessons yet.</div>`}</div>
      </div>
    </div>`;
  $("#report-btn").onclick = async (e) => {
    e.target.disabled = true;
    const out = $("#report"); out.innerHTML = `<span class="spinner"></span> Writing your report…`;
    try {
      const r = await api("/api/progress/report", { method: "POST" });
      const list = (title, items) => items.length ? `<h4 style="margin:12px 0 4px">${title}</h4><ul>${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : "";
      out.className = "";
      out.innerHTML = `<div class="row spread"><b>${esc(r.headline)}</b>${engineBadge(r.engine)}</div>
        ${list("Strengths", r.strengths)}${list("Needs work", r.weak_areas)}${list("Next steps", r.recommendations)}`;
    } catch (err) { out.innerHTML = `<div class="error">${esc(err.message)}</div>`; }
    e.target.disabled = false;
  };
}

// ------------------------------------------------------------------ administration

const ago = (t) => { if (!t) return "never"; const s = Math.round(Date.now() / 1000 - t); return s < 90 ? `${s}s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`; };

async function renderAdmin(section = "status") {
  if (!state.me.permissions.includes("admin:system")) { app.innerHTML = `<div class="error">Administrators only.</div>`; return; }
  const tabs = [["status", "System status"], ["queue", "Job queue"], ["users", "Users & roles"], ["audit", "Audit log"], ["logs", "Logs"]];
  app.innerHTML = `<h1>Administration</h1>
    <div class="tabs">${tabs.map(([k, l]) => `<a href="#" data-admin="${k}" class="${k === section ? "active" : ""}">${l}</a>`).join("")}</div>
    <div id="admin-panel"><span class="spinner"></span></div>`;
  $$("[data-admin]").forEach((a) => a.onclick = (e) => { e.preventDefault(); clearTimers(); renderAdmin(a.dataset.admin); });
  const panel = $("#admin-panel");
  const draw = { status: adminStatus, queue: adminQueue, users: adminUsers, audit: adminAudit, logs: adminLogs }[section];
  await draw(panel);
  if (section === "status" || section === "queue") every(10000, () => draw(panel).catch(() => {}));
}

async function adminStatus(panel) {
  const s = await api("/api/admin/status");
  const row = ([name, svc]) => {
    const state = !svc.up ? ["bad", "down"] : svc.ready ? ["good", "ready"] : ["warn", "degraded"];
    const checks = Object.entries(svc.checks || {}).map(([k, c]) => `<span class="chip" style="background:var(--${c.ok ? "good" : c.critical ? "bad" : "warn"}-bg);color:var(--${c.ok ? "good" : c.critical ? "bad" : "warn"})" title="${esc(c.detail)}">${esc(k)}: ${esc(c.detail)}</span>`).join("");
    return `<tr><td><b>${esc(name)}</b><div class="small muted">${esc(svc.url)}</div></td><td><span class="badge ${state[0] === "good" ? "ready" : state[0] === "bad" ? "failed" : "working"}">${state[1]}</span></td><td>${checks}</td></tr>`;
  };
  const q = s.queue.counts || {};
  panel.innerHTML = `<div class="tiles">
      <div class="card tile"><div class="v">${Object.values(s.services).filter((x) => x.ready).length}/${Object.keys(s.services).length}</div><div class="l">Services ready</div></div>
      <div class="card tile"><div class="v">${q.queued ?? 0} · ${q.running ?? 0}</div><div class="l">Jobs queued · running</div></div>
      <div class="card tile"><div class="v">${q.dead ?? 0}</div><div class="l">Dead jobs</div></div>
      <div class="card tile"><div class="v">${s.ollama.running ? "● on" : "○ off"}</div><div class="l">Local AI (${esc(s.ollama.models.join(", ") || "no models")})</div></div>
      <div class="card tile"><div class="v">${s.tls ? "HTTPS" : "HTTP"}</div><div class="l">Gateway transport</div></div>
    </div>
    <div class="card"><h3>Services</h3><table class="prov">${Object.entries(s.services).map(row).join("")}</table></div>
    ${s.running_jobs.length ? `<div class="card" style="margin-top:14px"><h3>Running now</h3>${s.running_jobs.map((j) => `<div class="list-row"><span>#${j.id} ${esc(j.type)} <span class="small muted">attempt ${j.attempts} · ${esc(j.worker || "")}</span></span><span class="small">${esc(j.progress || "working…")}</span></div>`).join("")}</div>` : ""}
    <p class="small muted">Refreshes every 10 s. Metrics for Prometheus: <code>/metrics</code> on each service (ports 8100–8105).</p>`;
}

async function adminQueue(panel) {
  const [all, dead] = await Promise.all([api("/api/admin/queue"), api("/api/admin/queue?status=dead")]);
  const job = (j) => `<div class="list-row"><div><b>#${j.id} ${esc(j.type)}</b> <span class="chip">${esc(j.status)}</span>
      <span class="small muted">lesson ${esc(j.payload.lesson_id ?? "–")} · attempt ${j.attempts}/${j.max_attempts} · ${ago(j.updated_at)}</span>
      ${j.last_error ? `<div class="small error" style="margin-top:4px">${esc(j.last_error.slice(0, 300))}</div>` : ""}</div>
      ${j.status === "dead" ? `<button data-retry="${j.id}">Retry</button>` : ""}</div>`;
  panel.innerHTML = `<div class="card" style="margin-bottom:14px"><h3>Dead jobs (${dead.jobs.length})</h3>${dead.jobs.map(job).join("") || `<p class="muted small">None — every job either succeeded or is still being retried.</p>`}</div>
    <div class="card"><h3>Recent jobs</h3>${all.jobs.map(job).join("") || `<p class="muted small">No jobs yet.</p>`}</div>`;
  $$("[data-retry]", panel).forEach((b) => b.onclick = async () => { await api(`/api/admin/queue/${b.dataset.retry}/retry`, { method: "POST" }); toast("Queued for retry"); adminQueue(panel); });
}

async function adminUsers(panel) {
  const users = await api("/api/admin/users");
  panel.innerHTML = `<div class="card"><table class="prov"><tr><td>User</td><td>Role</td><td>Last sign-in</td><td></td></tr>
    ${users.map((u) => `<tr><td><b>${esc(u.display_name)}</b> <span class="small muted">@${esc(u.username)}</span>${u.disabled ? ' <span class="badge failed">disabled</span>' : ""}</td>
      <td><select data-role="${u.id}">${["learner", "instructor", "admin"].map((r) => `<option ${u.roles.includes(r) ? "selected" : ""}>${r}</option>`).join("")}</select></td>
      <td class="small">${ago(u.last_login_at)}</td>
      <td>${u.id === state.me.id ? "" : `<button class="small ${u.disabled ? "" : "danger"}" data-disable="${u.id}" data-to="${u.disabled ? 0 : 1}">${u.disabled ? "Enable" : "Disable"}</button>`}</td></tr>`).join("")}</table>
    <p class="small muted">Learner: study and share. Instructor: also moderate groups and see group analytics. Admin: also this console.</p></div>`;
  $$("[data-role]", panel).forEach((sel) => sel.onchange = async () => {
    try { await api(`/api/admin/users/${sel.dataset.role}/roles`, { method: "PUT", json: { roles: [sel.value] } }); toast("Role updated — takes effect at their next token refresh"); }
    catch (err) { toast(err.message); adminUsers(panel); }
  });
  $$("[data-disable]", panel).forEach((b) => b.onclick = async () => {
    await api(`/api/admin/users/${b.dataset.disable}/disabled`, { method: "PUT", json: { disabled: b.dataset.to === "1" } });
    adminUsers(panel);
  });
}

async function adminAudit(panel, filter = "") {
  const a = await api(`/api/admin/audit?limit=200${filter ? `&action=${encodeURIComponent(filter)}` : ""}`);
  panel.innerHTML = `<div class="row" style="margin-bottom:12px">${Object.entries(a.integrity).map(([svc, r]) => `<span class="chip" style="background:var(--${r.ok ? "good" : "bad"}-bg);color:var(--${r.ok ? "good" : "bad"})">${esc(svc)}: ${r.ok ? `chain intact (${r.entries})` : `TAMPERED at entry ${r.broken_at}`}</span>`).join("")}</div>
    <form id="audit-filter" class="row" style="margin-bottom:12px"><input name="q" value="${esc(filter)}" placeholder="Filter by action, e.g. auth.* or share.*" style="flex:1"><button>Filter</button></form>
    <div class="card"><table class="prov">${a.entries.map((e) => `<tr><td class="small">${new Date(e.ts * 1000).toLocaleString()}</td>
      <td><b>${esc(e.action)}</b><div class="small muted">${esc(e.service)}${e.target_type ? ` · ${esc(e.target_type)} ${esc(e.target_id)}` : ""}</div></td>
      <td class="small">${esc(e.actor || "—")}<div class="muted">${esc(e.ip || "")}</div></td>
      <td class="small"><code>${esc(JSON.stringify(e.details))}</code></td></tr>`).join("") || `<tr><td>No entries.</td></tr>`}</table></div>`;
  $("#audit-filter").onsubmit = (e) => { e.preventDefault(); adminAudit(panel, e.target.q.value.trim()); };
}

async function adminLogs(panel, q = {}) {
  const params = new URLSearchParams(Object.entries({ limit: 200, ...q }).filter(([, v]) => v));
  const entries = await api(`/api/admin/logs?${params}`);
  panel.innerHTML = `<form id="log-filter" class="row" style="margin-bottom:12px">
      <select name="service"><option value="">all services</option>${["gateway", "users", "learning", "chat", "rag", "worker"].map((s) => `<option ${q.service === s ? "selected" : ""}>${s}</option>`).join("")}</select>
      <select name="level"><option value="">any level</option>${["INFO", "WARNING", "ERROR"].map((l) => `<option ${q.level === l ? "selected" : ""}>${l}</option>`).join("")}</select>
      <input name="request_id" value="${esc(q.request_id || "")}" placeholder="Request ID (follows one action across services)" style="flex:1"><button>Show</button></form>
    <div class="card" style="font-family:ui-monospace,Consolas,monospace;font-size:.8rem">${entries.map((e) => `<div class="list-row" style="display:block;padding:4px 0">
      <span class="muted">${new Date(e.ts * 1000).toLocaleTimeString()}</span> <b style="color:var(--${e.level === "ERROR" ? "bad" : e.level === "WARNING" ? "warn" : "accent"})">${esc(e.level)}</b>
      [${esc(e.service)}] ${esc(e.msg)} ${e.request_id && e.request_id !== "-" ? `<a href="#" data-rid="${esc(e.request_id)}" class="muted">req ${esc(e.request_id.slice(0, 8))}</a>` : ""}</div>`).join("") || "No log lines."}</div>`;
  $("#log-filter").onsubmit = (e) => { e.preventDefault(); adminLogs(panel, Object.fromEntries(new FormData(e.target))); };
  $$("[data-rid]", panel).forEach((a) => a.onclick = (e) => { e.preventDefault(); adminLogs(panel, { request_id: a.dataset.rid }); });
}

async function renderProfile() {
  app.innerHTML = `<div class="card" style="max-width:520px"><h2>Your profile</h2>
    <form id="profile-form" class="stack">
      <div><label for="dn">Display name</label><input id="dn" name="display_name" value="${esc(state.me.display_name)}" required></div>
      <div><label for="bio">About you</label><textarea id="bio" name="bio" maxlength="300" placeholder="What are you studying? What would you like help with?">${esc(state.me.bio)}</textarea></div>
      <button class="primary">Save</button></form></div>`;
  $("#profile-form").onsubmit = async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.target));
    await api("/api/me", { method: "PUT", json: body });
    Object.assign(state.me, body); $("#me-name").textContent = body.display_name; toast("Saved");
  };
}

boot().then(() => { if (!state.me) renderAuth(); });
