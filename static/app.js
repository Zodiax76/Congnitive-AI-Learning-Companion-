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

// Server-Sent Events over POST (EventSource can only GET): each event goes to onEvent(name, data). Aborting
// `signal` closes the connection, which stops the model on the server.
async function streamApi(path, json, onEvent, signal, retried = false) {
  const res = await fetch(path, { method: "POST", credentials: "same-origin", signal,
                                  headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
                                  body: JSON.stringify(json) });
  if (res.status === 401 && !retried) {
    if (await refreshSession()) return streamApi(path, json, onEvent, signal, true);
    signedOut();
    throw new Error("Please sign in");
  }
  if (!res.ok) {
    const data = res.headers.get("content-type")?.includes("json") ? await res.json() : {};
    const d = data.detail;
    throw new Error(Array.isArray(d) ? d.map((e) => `${e.loc?.slice(-1)[0]}: ${e.msg}`).join("; ") : d || `Request failed (${res.status})`);
  }
  const reader = res.body.getReader(), decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      let name = "message", data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (data) onEvent(name, JSON.parse(data));          // comment lines (keep-alives) carry no data
    }
  }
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

// Study time (brief section 11): while a lesson or the review page is open, visible and in use (some input in the
// last two minutes, or its media playing), report the time every 30 s. The server never credits more than elapsed.
const STUDY_BEAT = 30;
let lastInput = Date.now();
["pointerdown", "keydown", "scroll", "pointermove"].forEach((e) => addEventListener(e, () => { lastInput = Date.now(); }, { passive: true, capture: true }));
function studyBeat() {
  const [view, id] = location.hash.replace(/^#\/?/, "").split("/");
  if (!state.me || document.visibilityState !== "visible" || !(view === "lesson" || view === "review")) return;
  const playing = state.player?.kind === "media" && !state.player.el.paused;
  if (!playing && Date.now() - lastInput > 120000) return;
  api("/api/study-time", { json: { lesson_id: view === "lesson" ? +id : null, seconds: STUDY_BEAT } }).catch(() => {});
}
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
  } else if (p?.kind === "youtube-link") {        // no player here: the button opens YouTube at this moment
    const a = $("#yt-open", p.el), t = Math.max(0, Math.floor(seconds));
    a.href = a.href.replace(/&t=\d+s$/, "") + `&t=${t}s`; a.textContent = `▶ Watch on YouTube from ${fmtTime(t)}`;
    p.el.classList.remove("yt-pulse"); void p.el.offsetWidth; p.el.classList.add("yt-pulse");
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

// The YouTube embed reports to the page over postMessage once told someone is listening (YouTube's own script
// isn't loaded: the app's CSP allows scripts from itself only). That's how the page learns the player failed, or
// never loaded at all, and swaps in a card that opens the video on YouTube, so no YouTube error screen is left.
const YT_ERRORS = { 2: "the video link is invalid", 5: "this browser can't play it", 100: "it has been removed or made private",
  // YouTube sends 101/150 both when the owner forbids embedding and, in practice, when the video is gone
  101: "YouTube won't play it on other sites: its owner doesn't allow it, or it's no longer available",
  150: "YouTube won't play it on other sites: its owner doesn't allow it, or it's no longer available",
  152: "YouTube refused to play it here", 153: "YouTube refused to play it here" };

function watchYouTube(p) {
  const ping = () => p.el.contentWindow?.postMessage(JSON.stringify({ event: "listening", id: "yt-player", channel: "widget" }), "https://www.youtube.com");
  p.el.addEventListener("load", ping);
  const tries = setInterval(() => (p.heard || state.player !== p ? clearInterval(tries) : ping()), 1000);
  setTimeout(() => {
    if (!p.heard && state.player === p) ytFallback(p, navigator.onLine === false ? "you're offline"
      : "YouTube's player didn't start: YouTube may be blocked on this network or by a browser extension, or the video may no longer be available");
  }, 15000);
}

window.addEventListener("message", (e) => {
  const p = state.player;
  if (p?.kind !== "youtube" || e.source !== p.el.contentWindow) return;
  let d;
  try { d = typeof e.data === "string" ? JSON.parse(e.data) : e.data; } catch { return; }
  p.heard = true;
  if (d?.event === "onError") ytFallback(p, YT_ERRORS[d.info] || `YouTube reported error ${d.info}`);
});

function ytCard(id, reason) {
  const watch = `https://www.youtube.com/watch?v=${encodeURIComponent(id)}`;
  return `<div id="yt-card" class="yt-card">
      <a class="yt-thumb" href="${watch}" target="_blank" rel="noopener" aria-label="Watch on YouTube">
        <img class="thumb" src="https://i.ytimg.com/vi/${encodeURIComponent(id)}/hqdefault.jpg" alt=""><span aria-hidden="true">▶</span></a>
      <div class="stack" style="gap:6px"><b>The video can't play inside the app</b>
        <div class="small muted">Because ${esc(reason)}.</div>
        <div><a class="btn primary" id="yt-open" href="${watch}" target="_blank" rel="noopener">▶ Watch on YouTube</a></div>
        <div class="small muted">The transcript, timestamps and study kit below work without it; a timestamp sets this button to that moment.</div></div></div>`;
}

function ytFallback(p, reason) {
  const id = new URL(p.el.src).pathname.split("/").pop();
  p.el.insertAdjacentHTML("beforebegin", ytCard(decodeURIComponent(id), reason));
  $$(".yt-fallback, .yt-fallback + .small", p.el.parentElement).forEach((n) => n.remove());
  const card = $("#yt-card"); p.el.remove();
  state.player = { kind: "youtube-link", el: card };
}

// A thumbnail that can't load (offline, or YouTube blocked) disappears instead of showing a broken image.
document.addEventListener("error", (e) => { if (e.target.classList?.contains("thumb")) e.target.remove(); }, true);

// A lesson reference in a message opens the lesson at its moment or page.
function jumpTo(j) {
  if (j.t !== undefined) setTimeout(() => seek(j.t), state.player?.kind === "youtube" ? 1500 : 0);   // the embed needs a moment
  else if (j.page && $("#pdf-frame")) $("#pdf-frame").src = `/api/lessons/${state.lesson.id}/media#page=${j.page}`;
}

document.addEventListener("click", (e) => {
  const ref = e.target.closest("[data-jump-t], [data-jump-page]");
  if (ref) state.pendingJump = ref.dataset.jumpT !== undefined ? { t: +ref.dataset.jumpT } : { page: ref.dataset.jumpPage };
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
          ${mode === "register" ? `<div><label for="org">Organisation code <span class="muted small">(optional)</span></label>
            <input id="org" name="org_code" placeholder="From your university, e.g. 4F2A-91C0-7B3E" autocomplete="off">
            <div class="small muted">Without one you join as an independent learner.</div></div>` : ""}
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
  if (!state.studyTimer) state.studyTimer = setInterval(studyBeat, STUDY_BEAT * 1000);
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
  $$("nav.main a, .me a[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === ({ group: "community", person: "community", progress: "dashboard" }[view] || view || "library")));
  if (view !== "lesson") { state.lesson = null; state.player = null; }
  const views = { lesson: () => renderLesson(+id, tab || "overview"), community: renderCommunity, group: () => renderGroup(+id), person: () => renderPerson(+id),
    messages: () => renderMessages(id ? +id : null), progress: renderDashboard, dashboard: renderDashboard, review: renderReview, graph: renderGraph, profile: renderProfile, privacy: renderPrivacy, admin: renderAdmin };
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
        accept=".mp3,.wav,.m4a,.aac,.ogg,.flac,.opus,.wma,.mp4,.mkv,.webm,.mov,.avi,.m4v,.wmv,.wrf,.arf,.pdf,.txt,.md,.srt,.vtt">
        <input name="title" placeholder="Title (optional)" style="flex:1;min-width:180px"><button class="primary">Upload</button></div>
      <p class="small muted">Audio &amp; video (mp3, wav, m4a, mp4, mkv, webm, wmv…) are transcribed locally. PDFs, text and subtitle files (.srt/.vtt) are read directly. Max 500 MB. Webex recordings (.wrf/.arf) need converting in Webex's player first.</p>
      <p class="small" id="up-advice" role="alert" hidden></p></form>`;
    $("#up-form").file.onchange = () => { $("#up-advice").hidden = true; };
    $("#up-form").onsubmit = (e) => {
      // Same advice as ingest.CONVERT_FIRST, given before a recording of hundreds of MB is sent only to be refused.
      const ext = (e.target.file.files[0]?.name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
      const convert = {
        ".wrf": "This is a Webex Recorder recording (.wrf), which only Webex's own player can read. Open it in Webex Recorder and Player, choose File > Save As > Windows Video File (*.wmv), then upload the .wmv file.",
        ".arf": "This is a Webex network recording (.arf), which only Webex's own player can read. Open it in Webex Network Recording Player, choose File > Convert Format > MP4, then upload the .mp4 file.",
      }[ext];
      if (convert) { e.preventDefault(); Object.assign($("#up-advice"), { textContent: convert, hidden: false }); return; }
      submitLesson(e, () => api("/api/lessons/upload", { method: "POST", body: new FormData(e.target) }));
    };
  } else {
    panel.innerHTML = `<div class="row"><p style="flex:1;margin:0">A 7-minute <b>Introduction to Machine Learning</b> lecture transcript with timestamps. Works fully offline, which makes it a good way to try every feature.</p>
      <button class="primary" id="sample-btn">Add sample lecture</button></div>`;
    $("#sample-btn").onclick = (e) => submitLesson(e, () => api("/api/lessons/sample", { method: "POST" }));
  }
}

// YouTube names auto-generated tracks "English (auto-generated)"; the sentence around it says so already
const langName = (l) => (l || "").replace(/\s*\(auto-generated\)$/i, "");

function captionPlan(p) {
  const c = p.captions || {};
  if (c.chosen) {
    const kind = c.chosen.generated ? "auto-generated" : "human-made";
    return `✅ ${esc(kind)} ${esc(langName(c.chosen.language))} captions${c.chosen.translated_to ? " (translated to English)" : ""} will be used`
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
          ${p.duration > 2 * 3600 ? `<div class="small">⏳ A long video (${Math.floor(p.duration / 3600)} h ${Math.round(p.duration % 3600 / 60)} min): the study kit is built part by part, which with the local AI on a CPU can take an hour or more. The lesson shows its progress, and you can keep using the app meanwhile</div>` : ""}
          ${p.embeddable === false ? `<div class="small">ℹ️ Its owner doesn't allow it to play on other sites, so the lesson links to YouTube to watch it; everything else works as usual</div>` : ""}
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

const LESSON_TABS = [["overview", "Overview", "Analyze"], ["chapters", "Chapters", "Analyze"], ["structure", "Structure", "Extract / Transcribe"],
  ["notes", "Notes", "Reports & Notes"],
  ["glossary", "Glossary", "Reports & Notes"], ["graph", "Knowledge graph", "Analyze"], ["chat", "Chat", "Chat with lecture"],
  ["quiz", "Quiz", "Practice & Review"], ["adaptive", "Adaptive", "Practice & Review"], ["cards", "Flashcards", "Practice & Review"], ["explain", "Explain it back", "Practice & Review"],
  ["report", "Report & export", "Reports & Notes"], ["share", "Share", "Share"]];
const ACCESS_LABEL = { owner: "Owner", edit: "Can edit", reshare: "Can reshare", view: "View only" };
const PERM_LABEL = { view: "View", interact: "Interact", copy: "Copy", download: "Download", reshare: "Reshare", edit: "Edit" };
const ITEM_LABEL = { lecture: "Lecture", summary: "Summaries", notes: "Notes", report: "Report", flashcards: "Flashcards", quiz: "Quiz", graph: "Knowledge graph" };
const can = (L, perm) => L.access === "owner" || (L.perms || []).includes(perm);
const has = (L, item) => L.access === "owner" || (L.items || []).includes(item);
// What each tab needs: an item that's shared, and for practice, the interact permission.
const TAB_NEEDS = { overview: [], chapters: ["summary"], structure: ["lecture"], notes: ["notes"], glossary: ["summary"], graph: ["graph"],
  chat: ["lecture", "interact"], quiz: ["quiz", "interact"], adaptive: ["quiz", "interact"], cards: ["flashcards", "interact"],
  explain: ["summary", "interact"], report: ["report"], share: ["reshare"] };
const tabAllowed = (L, tab) => (TAB_NEEDS[tab] || []).every((n) => (PERM_LABEL[n] ? can(L, n) : has(L, n)));
const shareSummary = (g) => `${g.items.length === Object.keys(ITEM_LABEL).length ? "Everything" : g.items.map((i) => ITEM_LABEL[i]).join(", ")}
  · ${g.perms.map((p) => PERM_LABEL[p]).join(", ")}`;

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
  if (state.pendingJump) { jumpTo(state.pendingJump); state.pendingJump = null; }
}

function drawLessonShell() {
  const L = state.lesson;
  const ready = L.status === "ready";
  const a = L.analysis || {};
  app.innerHTML = `<div id="lesson-flow"></div>
    <div class="row spread" style="margin-bottom:14px">
      <div><a href="#/library" class="small">← Library</a>
        <h1 style="margin:4px 0">${esc(L.title)}</h1>
        <div class="row small muted">${SOURCE_ICON[L.source_type] || ""} ${esc(L.source_type)}${L.mine ? "" : ` · shared by ${esc(L.owner)} ·
          <span class="chip" title="${esc(shareSummary(L))}">${ACCESS_LABEL[L.access]}</span>`}
          ${ready ? ` · ${esc(a.difficulty)} · ~${a.study_minutes} min ${engineBadge(L.engine)}` : ""}</div></div>
      <div class="row">
        ${ready && can(L, "download") && has(L, "summary") ? `<a class="btn" href="/api/lessons/${L.id}/study-guide.pdf">⬇ Study guide</a>` : ""}
        ${ready && can(L, "download") && has(L, "report") ? `<a class="btn" href="/api/lessons/${L.id}/report.pdf">⬇ PDF report</a>` : ""}
        ${ready && !L.mine && can(L, "copy") ? `<button id="copy" title="Copy what's shared with you into your own library">⧉ Copy to my library</button>` : ""}
        ${can(L, "edit") ? `<button id="rename">✎ Rename</button><button id="regen" title="Run extraction and analysis again">↻ Regenerate</button>` : ""}
        ${L.access === "owner" ? `<button class="danger" id="del">Delete</button>` : ""}
      </div>
    </div>
    ${ready ? `<div class="lesson-layout">
        <div class="card" id="source-card">${has(L, "lecture") ? `${playerHtml(L)}${sourceDetails(L)}<div class="transcript" id="transcript">${transcriptHtml(L)}</div>`
          : `<div class="empty">The ${L.source_type === "pdf" ? "document" : "lecture"} itself isn't shared with you — only ${esc((L.items || []).map((i) => ITEM_LABEL[i]).join(", "))}.</div>`}</div>
        <div class="card"><div class="tabs">${LESSON_TABS.filter(([k]) => tabAllowed(L, k)).map(([k, label]) => `<a href="#/lesson/${L.id}/${k}" data-tab="${k}">${label}</a>`).join("")}</div>
          <div id="lesson-panel"></div></div>
      </div>`
    : `<div class="card"><div id="lesson-panel">${L.status === "failed"
        ? `<div class="error"><b>Processing failed.</b> ${esc(L.status_detail)}</div>`
        : `<div class="row"><span class="spinner"></span><div><b>${esc(L.status)}…</b><div class="muted small">${esc(L.status_detail || "Queued")}</div></div></div>`}</div>
        ${sourceDetails(L, true)}</div>`}`;
  const el = $("#yt-player") || $("#media-player");
  state.player = el ? { kind: el.id === "yt-player" ? "youtube" : "media", el } : $("#yt-card") ? { kind: "youtube-link", el: $("#yt-card") } : null;
  if (state.player?.kind === "youtube") watchYouTube(state.player);
  $("#regen")?.addEventListener("click", async () => {
    await api(`/api/lessons/${L.id}/regenerate`, { method: "POST" });
    toast("Regenerating…"); state.lesson = null; route();
  });
  $("#copy")?.addEventListener("click", async () => {
    try { const r = await api(`/api/lessons/${L.id}/copy`, { method: "POST" }); toast("Copied to your library"); location.hash = `#/lesson/${r.id}`; }
    catch (err) { toast(err.message); }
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
  if (L.source_type === "youtube" && L.source_meta?.embeddable === false)
    return ytCard(L.source_ref, "its owner doesn't allow it to be played on other sites");
  if (L.source_type === "youtube")
    // YouTube's player refuses to play without a referrer naming the embedding site (error 153), and the app's
    // Referrer-Policy is same-origin, so this frame alone sends the origin (never the page's path).
    return `<iframe id="yt-player" class="player" referrerpolicy="strict-origin-when-cross-origin"
      src="https://www.youtube.com/embed/${encodeURIComponent(L.source_ref)}?enablejsapi=1&rel=0&origin=${encodeURIComponent(location.origin)}"
      title="Lecture video" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>
      <a class="small yt-fallback" href="https://www.youtube.com/watch?v=${encodeURIComponent(L.source_ref)}" target="_blank" rel="noopener">Open on YouTube ↗</a>
      <span class="small muted">· the transcript below works even where YouTube is blocked</span>`;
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
    return `${c.generated ? "Auto-generated" : "Human-made"} ${esc(langName(c.language))} captions${c.translated_to ? ", translated to English" : ""}`;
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
    add("Speakers", speakerInfo(m.speech));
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
    add("Speakers", speakerInfo(m.speech));
  } else if (L.source_type === "pdf") {
    add("File", m.filename && esc(m.filename));
    add("Title", m.title && esc(m.title));
    add("Author", m.author && esc(m.author));
    add("Pages", m.pages);
    const ocr = m.ocr_pages || [];
    add("Text", m.text_pages !== undefined && `${m.text_pages} page${m.text_pages === 1 ? "" : "s"} with a text layer` +
      (ocr.length ? `, ${ocr.length} scanned page${ocr.length === 1 ? "" : "s"} read with OCR (${Math.round((m.ocr_confidence || 0) * 100)}% confidence)` : ""));
    const blocks = m.structure?.blocks || {};
    add("Structure", Object.keys(blocks).length && ["heading", "paragraph", "list", "table", "figure", "reference"]
      .filter((k) => blocks[k]).map((k) => `${blocks[k]} ${k}${blocks[k] > 1 ? "s" : ""}`).join(" · "));
    add("Removed", m.structure?.running_headers_removed?.length && `running header “${esc(m.structure.running_headers_removed[0])}” and page numbers`);
    add("Size", m.size_bytes && bytes(m.size_bytes));
  } else {
    add("File", m.filename && esc(m.filename));
    add("Words", m.words);
  }
  return rows.length ? `<details class="source-info"${open ? " open" : ""}><summary>Source details</summary><dl>${rows.join("")}</dl></details>` : "";
}

function speakerInfo(sp) {
  if (!sp) return "";
  if (sp.speakers?.length) return sp.speakers.map(esc).join(", ");
  if (sp.speaker_turns) return `${sp.speaker_turns} speaker changes marked in the captions (no names)`;
  return `<span class="muted">${esc(sp.speaker_source || "")}</span>`;
}

const timeRange = (a, b) => (b !== null && b !== undefined && b !== a ? `${fmtTime(a)}–${fmtTime(b)}` : fmtTime(a));

// One PDF block as what it is: a heading, list, table, figure or reference, not just a paragraph.
function blockHtml(s) {
  switch (s.kind) {
    case "heading": return `<div class="doc-h lvl${Math.min(s.level || 1, 3)}">${esc(s.text)}</div>`;
    case "list": {
      const tag = s.ordered ? "ol" : "ul";
      return `<${tag} class="para">${(s.items || [s.text]).map((i) => `<li>${esc(i)}</li>`).join("")}</${tag}>`;
    }
    case "table": return `<div class="doc-table"><table>${(s.rows || []).map((r, i) =>
        `<tr>${r.map((c) => i ? `<td>${esc(c ?? "")}</td>` : `<th>${esc(c ?? "")}</th>`).join("")}</tr>`).join("")}</table>
        ${s.caption ? `<div class="small muted">${esc(s.caption)}</div>` : ""}</div>`;
    case "figure": return `<div class="doc-fig">🖼 ${s.caption ? esc(s.caption) : `<span class="muted">Figure without a caption</span>`}</div>`;
    case "reference": return `<p class="doc-ref">${esc(s.text)}</p>`;
    default: return `<p class="para">${esc(s.text)}</p>`;
  }
}

function transcriptHtml(L) {
  if (L.source_type === "pdf") {
    const pages = new Map();
    for (const s of L.segments) { if (!pages.has(s.page)) pages.set(s.page, []); pages.get(s.page).push(s); }
    return `<p class="small muted">${L.segments.length} blocks from ${pages.size} page${pages.size === 1 ? "" : "s"}. Click a page number to open it.</p>` +
      [...pages].map(([page, segs]) => {
        const ocr = segs.filter((s) => s.method === "ocr");
        const conf = ocr.length ? Math.round(ocr.reduce((a, s) => a + (s.confidence || 0), 0) / ocr.length * 100) : 0;
        const label = segs.find((s) => s.page_label)?.page_label;
        return `<div class="page-group"><div class="page-head"><span class="ts" data-page="${page}">p. ${page}</span>
            ${label && label !== String(page) ? `<span class="small muted">printed page ${esc(label)}</span>` : ""}
            ${ocr.length ? `<span class="badge ocr" title="This page is a scanned image; its text was read with OCR">OCR ${conf}%</span>` : ""}</div>
          ${segs.map(blockHtml).join("")}</div>`;
      }).join("");
  }
  // Lectures: the topics found in the content head their part of the transcript.
  const topics = (L.structure?.segmentation === "topic" ? L.structure.sections : []).filter((t) => t.start !== null && t.start !== undefined);
  let t = 0, speaker = null, turn = 0;
  return L.segments.map((s) => {
    let head = "";
    while (t < topics.length && s.start !== null && s.start !== undefined && s.start >= topics[t].start - 0.01) {
      head += `<div class="topic-head"><span class="ts" data-t="${topics[t].start}">${timeRange(topics[t].start, topics[t].end)}</span> ${esc(topics[t].title)}</div>`;
      t++;
    }
    if (s.speaker && s.speaker !== speaker) head += `<div class="speaker">${esc(s.speaker)}</div>`;
    else if (!s.speaker && (s.turn || 0) !== turn) head += `<div class="speaker muted">— another speaker —</div>`;
    speaker = s.speaker || null; turn = s.turn || 0;
    return head + (s.start !== null && s.start !== undefined
      ? `<div class="seg" data-t="${s.start}"><span class="ts" data-t="${s.start}">${fmtTime(s.start)}</span><span>${esc(s.text)}</span></div>`
      : `<div class="seg"><span>${esc(s.text)}</span></div>`);
  }).join("");
}

async function tabStructure(panel, L) {
  panel.innerHTML = `<div class="empty"><span class="spinner"></span></div>`;
  const data = await api(`/api/lessons/${L.id}/passages`);
  const st = data.structure || {};
  const how = st.segmentation === "heading" ? "by the document's headings" : st.segmentation === "topic"
    ? `into topics where the content changes (${st.method === "embedding" ? "embedding similarity" : "word similarity"})` : "";
  const where = (x) => x.timestamp_start !== null && x.timestamp_start !== undefined ? timeRange(x.timestamp_start, x.timestamp_end)
    : x.page_number ? (x.page_end && x.page_end !== x.page_number ? `pp. ${x.page_number}–${x.page_end}` : `p. ${x.page_number}`) : "";
  const span = (s) => s.start !== null && s.start !== undefined ? timeRange(s.start, s.end)
    : s.page_start ? (s.page_end && s.page_end !== s.page_start ? `pp. ${s.page_start}–${s.page_end}` : `p. ${s.page_start}`) : "";
  panel.innerHTML = `<p class="muted small">How the material was divided for chapters and search: structural segmentation ${how},
      then semantic segmentation into passages that never cross a section${L.source_type === "pdf" ? " or a page" : ""}.
      ${data.indexed ? "" : "<b>Not in the search index yet</b> (no embedding model): this is how it would be divided."}</p>
    <h3>${st.segmentation === "topic" ? "Topics" : "Sections"}</h3>
    <div class="stack" style="margin-bottom:16px">${(st.sections || []).map((s) => `<div class="concept" style="margin-left:${Math.max(0, (s.level || 1) - 1) * 14}px">
        <div class="row spread"><b>${esc(s.title)}</b><span class="small">${s.start !== null && s.start !== undefined
          ? `<span class="ts" data-t="${s.start}">${span(s)}</span>` : s.page_start ? `<span class="ts" data-page="${s.page_start}">${span(s)}</span>` : ""}</span></div>
        <div class="small muted">${s.words} words${s.keywords?.length ? ` · ${s.keywords.slice(0, 5).map(esc).join(", ")}` : ""}</div></div>`).join("")}</div>
    <h3>Search passages <span class="small muted">${data.passages.length} · about ${st.avg_chunk_words || "?"} words each</span></h3>
    <div class="table-wrap"><table class="passages"><thead><tr><th>Chunk</th><th>Chapter</th><th>Topic</th><th>Where</th><th>Words</th><th>Text</th></tr></thead>
      <tbody>${data.passages.map((p) => `<tr><td>${esc(p.chunk_id || p.idx)}</td><td>${esc(p.chapter_id || "")}</td><td>${esc(p.topic || "")}</td>
        <td>${where(p)}</td><td>${p.words || ""}</td><td><details><summary>${esc((p.text || "").slice(0, 70))}…</summary>${esc(p.text)}</details></td></tr>`).join("")}</tbody></table></div>`;
}

function drawTab(tab) {
  const L = state.lesson;
  const entry = LESSON_TABS.find(([k]) => k === tab && tabAllowed(L, k)) || LESSON_TABS[0];
  $("#lesson-flow").innerHTML = flow(entry[2]);
  $$(".tabs a[data-tab]").forEach((a) => a.classList.toggle("active", a.dataset.tab === entry[0]));
  const panel = $("#lesson-panel");
  ({ overview: tabOverview, chapters: tabChapters, structure: tabStructure, notes: tabNotes, glossary: tabGlossary, graph: tabGraph, chat: tabChat,
     quiz: tabQuiz, adaptive: tabAdaptive, cards: tabCards, explain: tabExplain, report: tabReport, share: tabShare }[entry[0]])(panel, L);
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
    ${a.executive_summary ? `<div class="brief"><span class="small muted">In brief</span><p>${text(a.executive_summary)}</p></div>` : ""}
    ${has(L, "summary") ? `<h3>Summary</h3><p>${text(a.summary)}</p>` : `<p class="muted">The summaries aren't shared with you; see the tabs for what is.</p>`}
    ${a.detailed_summary?.length ? `<details class="detailed"><summary><b>Detailed summary</b> <span class="small muted">· ${a.detailed_summary.length} concepts explained</span></summary>
      ${a.detailed_summary.map((d) => `<p><b>${esc(d.concept)}.</b> ${text(d.text)}</p>`).join("")}</details>` : ""}
    <p class="small muted">${esc(a.difficulty_reason)}</p>
    <h3>Topics</h3><div style="margin-bottom:14px">${(a.topics || []).map((t) => `<span class="chip accent">${esc(t)}</span>`).join("")}</div>
    ${a.prerequisites?.length ? `<h3>Before you start</h3><ul>${a.prerequisites.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
    <h3>Key concepts</h3>
    <div class="stack" style="margin-bottom:16px">${a.concepts.map((c) => `
      <div class="concept"><div class="row spread"><span class="term">${esc(c.term)}</span>
        <span class="dots" title="Importance ${c.importance}/5">${"●".repeat(c.importance)}${"○".repeat(Math.max(0, 5 - c.importance))}</span></div>
        <div class="small">${text(c.definition)} ${text(c.loc || "")}</div>
        <div style="margin-top:6px">${meter(mastery[c.term.toLowerCase()])}</div></div>`).join("")}</div>
    ${a.key_takeaways?.length ? `<h3>Key points</h3><ul>${a.key_takeaways.map((t) => `<li>${text(t)}</li>`).join("")}</ul>` : ""}
    <p class="small muted">${a.sections.length} chapters · ${(a.glossary || []).length} glossary terms · ${(a.relations || []).length} concept links —
      see the Chapters, Glossary and Knowledge graph tabs.</p>`;
}

function tabChapters(panel, L) {
  const chapters = L.analysis.sections;
  const span = (c) => `${text(c.loc || "")}${c.end_loc && c.end_loc !== c.loc ? ` – ${text(c.end_loc)}` : ""}`;
  panel.innerHTML = `<p class="muted small">Chapters follow where the material changes topic${L.structure?.segmentation === "heading" ? " (its own headings)" : ""}.
      Each links to its part of the ${L.source_type === "pdf" ? "document" : "lecture"}, its concepts, and the practice that tests it.</p>
    <div class="stack">${chapters.map((c, i) => `<div class="concept chapter">
      <div class="row spread"><b>${i + 1}. ${esc(c.title)}</b><span class="small">${span(c)}</span></div>
      ${c.summary ? `<p class="small" style="margin:4px 0">${text(c.summary)}</p>` : ""}
      <ul class="small" style="margin:4px 0 0">${c.points.map((p) => `<li>${text(p)}</li>`).join("")}</ul>
      ${c.concepts?.length ? `<div style="margin-top:6px">${c.concepts.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}
      ${c.id ? `<div class="row" style="margin-top:8px">
        ${c.question_count ? `<button class="small-btn" data-practice="${esc(c.id)}">✍️ ${c.question_count} question${c.question_count === 1 ? "" : "s"}</button>` : ""}
        ${c.card_count ? `<button class="small-btn" data-cards="${esc(c.id)}">🃏 ${c.card_count} flashcard${c.card_count === 1 ? "" : "s"}</button>` : ""}</div>` : ""}
      </div>`).join("")}</div>`;
  $$("[data-practice]", panel).forEach((b) => b.onclick = () => { state.practice = { chapter: b.dataset.practice }; location.hash = `#/lesson/${L.id}/quiz`; });
  $$("[data-cards]", panel).forEach((b) => b.onclick = () => { state.practice = { chapter: b.dataset.cards }; location.hash = `#/lesson/${L.id}/cards`; });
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
      const meta = [g.first_mention ? `first mentioned ${text(g.first_mention)}` : "",
                    g.related?.length ? `related: ${g.related.map((r) => `<span class="chip">${esc(r)}</span>`).join("")}` : ""].filter(Boolean);
      return `${head}<div class="list-row" style="display:block"><b style="text-transform:capitalize">${esc(g.term)}</b>
        <div class="small">${text(g.definition)} ${text(g.loc || "")}</div>
        ${meta.length ? `<div class="small muted" style="margin-top:3px">${meta.join(" · ")}</div>` : ""}</div>`;
    }).join("") : `<div class="empty">No matching terms.</div>`;
  };
  $("#gloss-q").oninput = (e) => draw(e.target.value);
  draw();
}

/** Force layout in graph units (a link is about one unit long). Each connected group of ideas is laid out on its
 *  own and the groups are packed in rows, so separate lessons don't push each other into the corners. */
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
function legacyGraph(a) {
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
    <div class="graph-area"><svg class="graph net" tabindex="0" role="img" aria-label="Knowledge graph of ${nodes.length} ideas">
      <defs><marker id="net-arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
        <path d="M0,0 L10,5 L0,10 z" class="graph-arrow"/></marker></defs>
      <g class="edges">${edges.map((e) => { const soft = e.relation === "related to";
        return `<g class="edge rel-${esc(e.relation.replace(/ /g, "-"))}"><line ${soft ? 'class="soft"' : 'marker-end="url(#net-arrow)"'}/>
          <text class="edge-label">${esc(e.relation)}</text><title>${esc(nodes[at.get(e.source)].label)} — ${esc(e.relation)} → ${esc(nodes[at.get(e.target)].label)}</title></g>`; }).join("")}</g>
      <g class="nodes">${nodes.map((nd, i) => `<g class="node kind-${esc(nd.kind)}${nd.lessons?.length > 1 ? " shared" : ""}" data-i="${i}" data-id="${esc(nd.id)}" tabindex="0">
        <circle r="${R[i]}"/><text y="${-R[i] - 5}" text-anchor="middle">${esc(nd.label)}</text><title>${esc(nd.label)}</title></g>`).join("")}</g></svg>
      <div class="empty net-empty" hidden>No links of the selected types.</div></div>
    <div class="graph-info concept" style="margin-top:10px"><span class="muted small">Select an idea to see its definition and links.</span></div>`;

  const svg = $("svg.graph", box), level = $(".pz-level", box);
  const nodeEls = $$(".node", svg), edgeEls = $$(".edge", svg);
  const lines = edgeEls.map((g) => g.querySelector("line")), elabels = edgeEls.map((g) => g.querySelector("text"));
  let TW = null;                                             // label widths, measured once the SVG is on screen
  const shown = new Set(EDGE_TYPES), edgeOn = edges.map(() => true), nodeOn = nodes.map(() => true);
  const view = { k: 1, x: 0, y: 0 };                         // screen = graph × k + (x, y)
  let fitK = 1, sel = -1, hover = -1, queued = false, anim = 0;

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
    const info = $(".graph-info", box);
    if (i < 0) { info.innerHTML = `<span class="muted small">Select an idea to see its definition and links.</span>`; return; }
    const n = nodes[i], links = edges.map((e, j) => j).filter((j) => edgeOn[j] && (EA[j] === i || EB[j] === i));
    const name = (j) => j === i ? esc(nodes[j].label) : `<a href="#" data-goto="${j}">${esc(nodes[j].label)}</a>`;
    info.innerHTML = `<b>${esc(n.label)}</b> <span class="chip">${esc(KIND_LABEL[n.kind] || n.kind)}</span>
      <div class="small">${text(n.definition || "")} ${text(n.loc || "")}</div>
      ${lessonLinks && n.lessons ? `<div class="small muted">In: ${n.lessons.map((l) => `<a href="#/lesson/${l.id}/graph">${esc(l.title)}</a>`).join(", ")}</div>` : ""}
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
  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = svg.getBoundingClientRect();
    zoomAt(Math.exp(-Math.max(-120, Math.min(120, e.deltaY)) * 0.0015), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  svg.addEventListener("keydown", (e) => {
    const { W, H } = size(), el = e.target.closest(".node");
    if (el && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); select(+el.dataset.i); return; }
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
      <div class="kmap-canvas" tabindex="0" aria-label="Knowledge map. Arrow keys move between ideas, Enter opens or closes a branch.">
        <svg><defs><marker id="km-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z"/></marker></defs><g class="vp"><g class="km-links"></g><g class="km-x"></g><g class="km-nodes"></g></g></svg>
      </div>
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
      return `<a class="btn" href="#/lesson/${lid}" ${t} ${p}>▶ Open ${page ? "at " + esc(bare) : "at " + esc(bare)}</a>`;
    };
    const label = (id) => idx.get(id)?.node.label || id;
    const rels = tree.links.filter((l) => l.source === n.id || l.target === n.id);
    const shared = (data.shared || {})[n.label.toLowerCase()];
    panel.innerHTML = `<span class="chip kind-chip kind-${n.kind}">${KM_KIND[n.kind] || n.kind}</span>
      <h3 style="margin:6px 0">${esc(n.label)}</h3>
      ${n.kind === "lesson" ? `<p class="small muted">${tree.topics} topics · ${tree.ideas} ideas · ${tree.links.length} cross-links.
          Open a topic to see its key concepts; select an idea for its definition and links.</p>`
        : n.definition ? `<p>${esc(n.definition)}</p>` : `<p class="small muted">No definition was found in the material.</p>`}
      <div class="row">${jump(n.loc)}${n.kind === "lesson" ? `<a class="btn" href="#/lesson/${lid}">Open the lesson</a>` : ""}</div>
      ${parent ? `<h4>Part of</h4><a href="#" data-goto="${esc(parent.id)}">${esc(parent.label)}</a>` : ""}
      ${n.children.length ? `<h4>${n.kind === "lesson" ? "Topics" : "Includes"} (${n.children.length})</h4>
        <div class="kmap-chips">${n.children.map((c) => `<a href="#" class="chip" data-goto="${esc(c.id)}">${esc(c.label)}</a>`).join("")}</div>` : ""}
      ${rels.length ? `<h4>Linked ideas</h4><ul class="kmap-rels small">${rels.map((l) => {
          const out = l.source === n.id, other = out ? l.target : l.source;
          return `<li>${out ? "" : `<a href="#" data-goto="${esc(other)}">${esc(label(other))}</a> `}<i>${esc(l.relation)}</i>${out ? ` <a href="#" data-goto="${esc(other)}">${esc(label(other))}</a>` : ` ${esc(n.label)}`}</li>`;
        }).join("")}</ul>` : ""}
      ${shared ? `<h4>Also in</h4>${shared.filter((s) => s.id !== lid).map((s) => `<a href="#" data-also="${s.id}" data-label="${esc(n.label)}">${esc(s.title)}</a>`).join("<br>")}` : ""}
      ${n.kind !== "lesson" && n.kind !== "group" ? `<div class="row" style="margin-top:12px">
        <a class="btn small-btn" href="#/lesson/${lid}/adaptive">Practise</a><a class="btn small-btn" href="#/lesson/${lid}/cards">Flashcards</a>
        <a class="btn small-btn" href="#/lesson/${lid}/chat">Ask about it</a></div>` : ""}`;
  }

  function select(id, { center = true } = {}) {
    if (!idx.has(id)) return;
    for (let p = idx.get(id).parent; p; p = idx.get(p.id).parent) openSet().add(p.id);   // open the way to it
    st.sel = id;
    draw(); info();
    if (center) focusOn(id);
  }

  function toggle(id) {
    const s = openSet();
    if (s.has(id)) {                  // closing also closes what's inside, so reopening starts tidy
      const close = (n) => { s.delete(n.id); n.children.forEach(close); };
      close(idx.get(id).node);
    } else s.add(id);
    draw();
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

function graphViews(box, mapData, network, intro) {
  box.innerHTML = `<div class="row spread" style="margin-bottom:10px"><p class="muted small" style="margin:0;flex:1">${intro}</p>
      <div class="seg" role="tablist"><button class="active" data-view="map" role="tab">Map</button><button data-view="net" role="tab">Network</button></div></div>
    <div class="graph-view"></div>`;
  const area = $(".graph-view", box);
  const show = async (v) => {
    $$("[data-view]", box).forEach((b) => b.classList.toggle("active", b.dataset.view === v));
    if (v === "map") knowledgeMap(area, mapData, { single: mapData.lessons.length === 1 && !!mapData.single });
    else { const g = await network(); g.edges.length ? drawGraph(area, g, { lessonLinks: !mapData.single }) : (area.innerHTML = `<div class="empty">No concept links were found.</div>`); }
  };
  $$("[data-view]", box).forEach((b) => b.onclick = () => show(b.dataset.view));
  show("map");
}

async function tabGraph(panel, L) {
  const data = await api(`/api/graph/tree?lesson_id=${L.id}`);
  data.single = true;
  graphViews(panel, data, async () => (L.analysis.graph?.nodes?.length ? L.analysis.graph : legacyGraph(L.analysis)),
    "The ideas in this material as a tree: topics, their key concepts, and the terms that belong to them. " +
    "Select an idea for its definition, the moment it's explained, and how it links to the rest.");
}

async function renderGraph() {
  app.innerHTML = `<h1>Knowledge map</h1><div class="card" id="kg"><div class="empty"><span class="spinner"></span></div></div>`;
  const data = await api("/api/graph/tree");
  const box = $("#kg");
  if (!data.lessons.length) { box.innerHTML = `<div class="empty">The map fills in as your lessons are analysed.</div>`; return; }
  graphViews(box, data, () => api("/api/graph"),
    `${data.lessons.length} main topic${data.lessons.length === 1 ? "" : "s"}: one per lesson. Choose one, then open its branches; ` +
    `the Network view shows every idea at once.`);
}

async function tabReport(panel, L) {
  const r = await api(`/api/lessons/${L.id}/report`);
  const p = r.provenance || {}, me = r.learner;
  const hasTimes = L.segments.some((s) => s.start !== null && s.start !== undefined);
  panel.innerHTML = `
    <div class="row" style="margin-bottom:14px">
      ${!can(L, "download") ? `<span class="small muted">Downloads aren't part of what's shared with you.</span>` : `
      ${has(L, "summary") ? `<a class="btn primary" href="/api/lessons/${L.id}/study-guide.pdf" title="Title, summary, chapters, key concepts, glossary, questions and references">⬇ Study guide (PDF)</a>` : ""}
      <a class="btn" href="/api/lessons/${L.id}/report.pdf">⬇ Lecture report (PDF)</a>
      ${has(L, "flashcards") ? `<a class="btn" href="/api/lessons/${L.id}/flashcards.apkg" title="Import into Anki: File → Import. Fields: front, back, source, chapter, difficulty; tags for concept, Bloom level, chapter and difficulty">⬇ Anki deck (${L.flashcard_count} cards)</a>
        <a class="btn" href="/api/lessons/${L.id}/flashcards.txt" title="The same cards as a tab-separated file: Anki imports it, and it opens in a spreadsheet">⬇ Cards (.txt)</a>` : ""}
      ${has(L, "notes") ? `<a class="btn" href="/api/lessons/${L.id}/notes.md">⬇ Notes (.md)</a>` : ""}
      ${hasTimes && has(L, "lecture") ? `<a class="btn" href="/api/lessons/${L.id}/transcript.srt">⬇ Subtitles (.srt)</a>` : ""}
      ${has(L, "lecture") ? `<a class="btn" href="/api/lessons/${L.id}/transcript.txt">⬇ Transcript (.txt)</a>` : ""}`}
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
    ${can(L, "download") ? `<a class="btn" href="/api/lessons/${L.id}/notes.md">⬇ Download</a>` : ""}</div><div class="md">${md(L.notes_md)}</div>`;
}

async function tabChat(panel, L) {
  const concepts = L.analysis.concepts.slice(0, 3).map((c) => c.term);
  const suggestions = ["Summarise this in 5 bullet points", ...concepts.map((c) => `Explain ${c} with a simple example`), "What should I revise first?"];
  panel.innerHTML = `<div class="chat">
      <div class="row spread"><span class="small muted">Ask anything about this material. Answers come from the passages retrieved for your question, and cite them.</span>
        <button class="ghost small" id="clear-chat">Clear</button></div>
      <div class="log" id="chat-log"></div>
      <div class="suggest">${suggestions.map((s) => `<button type="button">${esc(s)}</button>`).join("")}</div>
      <div class="row chat-modes small" role="radiogroup" aria-label="How to answer">
        ${[["", "Auto"], ["explain", "Explain"], ["socratic", "Guide me"], ["quiz", "Quiz me"]].map(([v, l]) =>
          `<label class="check"><input type="radio" name="chat-mode" value="${v}" ${v ? "" : "checked"}> ${l}</label>`).join("")}
        <span class="muted">Guide me asks you questions instead of telling you; Quiz me writes practice questions.</span></div>
      <form id="chat-form"><input name="m" placeholder="Ask about the lecture…" autocomplete="off" required><button class="primary">Send</button></form>
    </div>`;
  const log = $("#chat-log");
  // "Sources: ▶ 12:32–13:40 · ▶ 15:12" for a lecture, "Sources: Page 14 · Page 16" for a document.
  const sourcesHtml = (sources, covered) => {
    if (covered === false) return `<div class="sources small muted">Not covered by the material: nothing retrieved was close to the question.</div>`;
    if (!sources?.length) return "";
    return `<div class="sources small"><b>Sources:</b> ${sources.map((src) => {
      const timed = src.timestamp_start !== null && src.timestamp_start !== undefined;
      const label = timed ? `▶ ${esc(src.span)}` : esc(src.span.replace(/^p\. /, "Page ").replace(/^pp\. /, "Pages "));
      const attrs = timed ? `data-t="${src.timestamp_start}"` : src.page ? `data-page="${src.page}"` : "";
      return `<span class="ts src" ${attrs} title="${esc(src.topic || "")}">${label}</span>`;
    }).join(" · ")}</div>`;
  };
  const relatedHtml = (related) => related?.length
    ? `<div class="sources small"><b>Related concepts:</b> ${related.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : "";
  // What the hook pipeline did: the intent it chose, specifics to check, actions to confirm, and every hook's trace.
  const INTENT_LABEL = { socratic: "Guided", quiz: "Practice questions", review: "Review", refused: "Refused", smalltalk: "" };
  const extrasHtml = (r) => {
    const parts = [];
    if (INTENT_LABEL[r.intent]) parts.push(`<span class="chip">${esc(INTENT_LABEL[r.intent])}</span>`);
    (r.flags || []).forEach((f) => parts.push(`<div class="small warn-line">⚠ ${esc(f)}</div>`));
    (r.proposed_actions || []).filter((a) => a.tool === "schedule_review").forEach((a) =>
      parts.push(`<button class="small-btn" data-review-concept="${esc(a.args.concept)}">Confirm: review ${esc(a.args.concept)} now</button>`));
    if (r.hooks?.length) parts.push(`<details class="hook-trace small"><summary>How this answer was made</summary><ol>${r.hooks.map((h) =>
      `<li><span class="muted">${esc(h.stage)}</span> <b>${esc(h.hook)}</b> <span class="muted">${h.ms} ms</span>${h.note ? ` — ${esc(h.note)}` : ""}${h.error ? ` <span class="error">${esc(h.error)}</span>` : ""}</li>`).join("")}</ol></details>`);
    return parts.length ? `<div class="answer-extras">${parts.join("")}</div>` : "";
  };
  const add = (role, content, into = log, sources = null, covered = null, related = null, extra = {}) => {
    const div = document.createElement("div");
    div.className = `msg ${role === "user" ? "user" : "ai"}`;
    div.innerHTML = role === "user" ? text(content) : `<div class="md">${md(content)}</div>${sourcesHtml(sources, covered)}${relatedHtml(related)}${extrasHtml(extra)}`;
    into.appendChild(div); log.scrollTop = log.scrollHeight; return div;
  };
  log.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-review-concept]");
    if (!b) return;
    b.disabled = true;
    try {
      const r = await api(`/api/lessons/${L.id}/review-concept`, { json: { concept: b.dataset.reviewConcept } });
      b.outerHTML = `<span class="small">✓ ${r.cards_due} card${r.cards_due === 1 ? "" : "s"} on ${esc(r.concept)} due now, in Flashcards and Review.</span>`;
    } catch (err) { toast(err.message); b.disabled = false; }
  });
  // The answer streams in as the model writes it; Send becomes Stop meanwhile. The final event replaces the raw
  // text with the checked answer (citations resolved, sources, what the pipeline did).
  const sendBtn = $("#chat-form button.primary");
  let running = null;
  const setRunning = (ctrl) => {
    running = ctrl;
    sendBtn.textContent = ctrl ? "Stop" : "Send";
    sendBtn.classList.toggle("danger", !!ctrl);
    sendBtn.type = ctrl ? "button" : "submit";
    // preventDefault: the abort settles before the click's default action, by which time the button is a submit
    // button again, and the browser would "send" the empty box ("Please fill out this field").
    sendBtn.onclick = ctrl ? (e) => { e.preventDefault(); ctrl.abort(); } : null;
  };
  const send = async (message) => {
    if (running) return;
    add("user", message);
    const pending = add("assistant", "…");
    pending.innerHTML = `<span class="spinner"></span> Finding the passages…`;
    const ctrl = new AbortController();
    setRunning(ctrl);
    let raw = "";
    const stopped = () => `${raw ? `<div class="md">${md(raw)}</div>` : ""}<div class="small muted">⏹ Stopped. This answer wasn't saved.</div>`;
    try {
      const mode = $("input[name=chat-mode]:checked", panel)?.value || null;
      await streamApi(`/api/lessons/${L.id}/chat/stream`, { message, mode }, (event, d) => {
        if (event === "status" && d.stage === "generating") pending.innerHTML = `<span class="spinner"></span> Writing the answer…`;
        else if (event === "token") {
          raw += d.text;
          pending.innerHTML = `<div class="md streaming">${md(raw)}</div>`;
          log.scrollTop = log.scrollHeight;
        } else if (event === "final") {
          pending.innerHTML = `<div class="md">${md(d.reply)}</div>${sourcesHtml(d.sources, d.covered)}${relatedHtml(d.related)}${extrasHtml(d)}`;
        } else if (event === "cancelled") pending.innerHTML = stopped();
        else if (event === "error") pending.innerHTML = `<span class="error">${esc(d.detail)}</span>`;
      }, ctrl.signal);
    } catch (err) {
      pending.innerHTML = err.name === "AbortError" ? stopped() : `<span class="error">${esc(err.message)}</span>`;
    } finally { setRunning(null); }
    log.scrollTop = log.scrollHeight;
  };
  // Handlers go on before the history loads, so an early Enter is handled rather than lost.
  $("#chat-form").onsubmit = (e) => { e.preventDefault(); const m = e.target.m.value.trim(); if (m) { e.target.reset(); send(m); } };
  $$(".suggest button", panel).forEach((b) => b.onclick = () => send(b.textContent));
  const earlier = document.createElement("div");   // history renders above anything sent meanwhile
  log.appendChild(earlier);
  const history = await api(`/api/lessons/${L.id}/chat`);
  if (!history.length) add("assistant", `Hi! I've studied **${L.title}**. Ask me to explain a concept, quiz you, or clarify something from the lecture.`, earlier);
  history.forEach((m) => add(m.role, m.content, earlier, m.sources, m.covered, m.related, m));
  $("#clear-chat").onclick = async () => { await api(`/api/lessons/${L.id}/chat`, { method: "DELETE" }); tabChat(panel, L); };
}

const QTYPE_LABEL = { mcq: "Multiple choice", true_false: "True / false", fill_blank: "Fill in the blank", short_answer: "Short answer",
  scenario: "Scenario", conceptual: "Conceptual", application: "Application" };
const DIFF_ORDER = ["easy", "medium", "hard", "expert"];

function tabQuiz(panel, L) {
  if (!L.quiz.length) { panel.innerHTML = `<div class="empty">No quiz questions could be generated for this material.</div>`; return; }
  const f = { type: "", difficulty: "", chapter: state.practice?.chapter || "" };
  state.practice = null;
  const chapters = L.analysis.sections.filter((c) => c.id);
  const opt = (v, label, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(label)}</option>`;
  const draw = () => {
    const qs = L.quiz.filter((q) => (!f.type || q.qtype === f.type) && (!f.difficulty || q.difficulty === f.difficulty) && (!f.chapter || q.chapter_id === f.chapter));
    let right = 0, answered = 0;
    panel.innerHTML = `<div class="row quiz-filters" style="margin-bottom:10px">
        <select id="f-type">${opt("", "All question types", f.type)}${Object.keys(QTYPE_LABEL).filter((t) => L.quiz.some((q) => q.qtype === t)).map((t) => opt(t, QTYPE_LABEL[t], f.type)).join("")}</select>
        <select id="f-diff">${opt("", "Any difficulty", f.difficulty)}${DIFF_ORDER.filter((d) => L.quiz.some((q) => q.difficulty === d)).map((d) => opt(d, d[0].toUpperCase() + d.slice(1), f.difficulty)).join("")}</select>
        ${chapters.length > 1 ? `<select id="f-chap">${opt("", "All chapters", f.chapter)}${chapters.map((c, i) => opt(c.id, `${i + 1}. ${c.title}`, f.chapter)).join("")}</select>` : ""}
        <b id="quiz-score" style="margin-left:auto">0 / ${qs.length}</b></div>
      <p class="muted small" style="margin-top:0">Instant feedback; results feed your mastery score.</p>
      <div class="stack">${qs.length ? qs.map((q, i) => `<div class="q" data-q="${q.id}" data-type="${q.qtype}">
        <div class="row spread"><b>Q${i + 1}.</b><span><span class="chip">${esc(QTYPE_LABEL[q.qtype] || q.qtype)}</span><span class="chip">${esc(q.bloom)}</span><span class="chip diff-${esc(q.difficulty)}">${esc(q.difficulty)}</span></span></div>
        <div>${text(q.question)}</div>
        ${q.options.length ? `<div class="opts">${q.options.map((o, j) => `<button data-j="${j}">${q.qtype === "true_false" ? "" : `${String.fromCharCode(65 + j)}. `}${text(o)}</button>`).join("")}</div>`
          : q.qtype === "fill_blank" ? `<form class="row typed"><input name="a" placeholder="Type the missing term" autocomplete="off" required style="flex:1"><button class="primary">Check</button></form>`
          : `<form class="stack typed"><textarea name="a" rows="3" placeholder="Answer in one or two sentences" required></textarea><div><button class="primary">Submit for grading</button></div></form>`}
        <div class="why hidden"></div></div>`).join("") : `<div class="empty">No questions match these filters.</div>`}</div>
      <div class="row" style="margin-top:14px"><button id="retake">↺ Retake</button></div>`;
    const done = (box, r) => {
      const why = $(".why", box);
      const typed = box.dataset.type === "fill_blank" || box.dataset.type === "short_answer";
      why.innerHTML = `${r.correct ? "✅ Correct." : "❌ Not quite."}${typed && r.score !== undefined && box.dataset.type === "short_answer" ? ` <b>${r.score}/100</b>` : ""}
        ${r.feedback ? `<div>${esc(r.feedback)}</div>` : ""}
        ${typed ? `<div class="small"><b>${box.dataset.type === "fill_blank" ? "Answer" : "Model answer"}:</b> ${text(r.answer_text)}</div>` : ""}
        <div class="small">${text(r.explanation)}</div>`;
      why.classList.remove("hidden");
      answered++; if (r.correct) right++;
      $("#quiz-score").textContent = `${right} / ${qs.length}`;
      if (answered === qs.length) toast(`Quiz complete: ${right}/${qs.length} (${Math.round(100 * right / qs.length)}%)`);
    };
    $$(".q", panel).forEach((box) => {
      $$(".opts button", box).forEach((btn) => btn.onclick = async () => {
        if (box.dataset.done) return;
        box.dataset.done = 1;
        const r = await api(`/api/quiz/${box.dataset.q}/attempt`, { json: { chosen: +btn.dataset.j } });
        $$(".opts button", box).forEach((b) => { b.disabled = true; if (+b.dataset.j === r.answer_index) b.classList.add("right"); });
        if (!r.correct) btn.classList.add("wrong");
        done(box, r);
      });
      const form = $("form.typed", box);
      if (form) form.onsubmit = async (e) => {
        e.preventDefault();
        if (box.dataset.done) return;
        const btn = $("button", form); btn.disabled = true; btn.innerHTML = `<span class="spinner"></span>`;
        try {
          const r = await api(`/api/quiz/${box.dataset.q}/attempt`, { json: { answer: form.a.value } });
          box.dataset.done = 1; form.a.disabled = true; btn.remove();
          form.a.classList.add(r.correct ? "right" : "wrong");
          done(box, r);
        } catch (err) { toast(err.message); btn.disabled = false; btn.textContent = "Check"; }
      };
    });
    $("#retake").onclick = draw;
    $("#f-type").onchange = (e) => { f.type = e.target.value; draw(); };
    $("#f-diff").onchange = (e) => { f.difficulty = e.target.value; draw(); };
    if ($("#f-chap")) $("#f-chap").onchange = (e) => { f.chapter = e.target.value; draw(); };
  };
  draw();
}

const CARD_LEVELS = ["remember", "understand", "apply", "analyze", "evaluate"];

async function tabCards(panel, L, filter = null) {
  const f = filter || { chapter: state.practice?.chapter || "", bloom: "" };
  state.practice = null;
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v)).toString();
  const data = await api(`/api/lessons/${L.id}/cards${qs ? `?${qs}` : ""}`);
  const queue = data.due;
  const chapters = L.analysis.sections.filter((c) => c.id);
  const opt = (v, label, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(label)}</option>`;
  let deck = await api(`/api/lessons/${L.id}/cards/stats`).catch(() => null);
  const filters = () => `${deck ? deckSummary(deck) : ""}<div class="row quiz-filters" style="margin-bottom:10px">
      <select id="c-level">${opt("", "All levels", f.bloom)}${CARD_LEVELS.map((b) => opt(b, b[0].toUpperCase() + b.slice(1), f.bloom)).join("")}</select>
      ${chapters.length > 1 ? `<select id="c-chap">${opt("", "All chapters", f.chapter)}${chapters.map((c, i) => opt(c.id, `${i + 1}. ${c.title}`, f.chapter)).join("")}</select>` : ""}</div>`;
  const wire = () => {
    $("#c-level").onchange = (e) => tabCards(panel, L, { ...f, bloom: e.target.value });
    if ($("#c-chap")) $("#c-chap").onchange = (e) => tabCards(panel, L, { ...f, chapter: e.target.value });
  };
  const draw = () => {
    if (!queue.length) {
      const next = data.next_due_at ? new Date(data.next_due_at * 1000).toLocaleString() : null;
      panel.innerHTML = `${filters()}<div class="empty"><div style="font-size:2rem">🎉</div><b>All caught up${f.bloom || f.chapter ? " with these cards" : ""}.</b>
        <p>${data.total} cards in this deck.${next ? ` Next review: ${esc(next)}.` : ""}</p>
        <p class="small">Spaced repetition (SM-2) schedules each card just before you'd forget it.</p></div>`;
      wire();
      return;
    }
    const c = queue[0];
    panel.innerHTML = `${filters()}<div class="row spread" style="margin-bottom:10px"><span class="muted small">${queue.length} due · click the card to flip</span>
        <span><span class="chip accent" title="Cognitive level">${esc(c.bloom || "remember")}</span><span class="chip">${esc(c.concept)}</span></span></div>
      <div class="flash" id="flash" tabindex="0"><div class="inner">
        <div class="face front">${text(c.front)}</div><div class="face back">${text(c.back)}</div></div></div>
      <div class="grades hidden" id="grades">
        <button data-g="again" class="danger">Again</button><button data-g="hard">Hard</button><button data-g="good" class="primary">Good</button><button data-g="easy">Easy</button></div>`;
    wire();
    const flash = $("#flash");
    const flip = () => { flash.classList.toggle("flipped"); $("#grades").classList.remove("hidden"); };
    flash.onclick = (e) => { if (!e.target.closest(".ts")) flip(); };
    flash.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } };
    $$("#grades button").forEach((b) => b.onclick = async () => {
      const r = await api(`/api/cards/${c.id}/review`, { json: { grade: b.dataset.g } });
      queue.shift();
      if (b.dataset.g === "again") queue.push(c); // relearn in this session
      toast(r.interval_days < 1 ? "See it again soon" : `Next review in ${Math.round(r.interval_days)} day${Math.round(r.interval_days) === 1 ? "" : "s"}`);
      deck = await api(`/api/lessons/${L.id}/cards/stats`).catch(() => deck);   // the tiles follow each grade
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

function checkboxes(name, labels, help, allowed, checked, locked = []) {
  return Object.keys(labels).filter((k) => allowed.includes(k)).map((k) => `<label class="check" title="${esc(help[k] || "")}">
    <input type="checkbox" name="${name}" value="${k}" ${checked.includes(k) ? "checked" : ""} ${locked.includes(k) ? "disabled" : ""}> ${labels[k]}</label>`).join("");
}

const picked = (root, name) => $$(`input[name="${name}"]`, root).filter((i) => i.checked || i.disabled).map((i) => i.value);

async function tabShare(panel, L) {
  const [groups, conns, access] = await Promise.all([api("/api/groups"), api("/api/connections"), api(`/api/lessons/${L.id}/access`)]);
  const joined = groups.filter((g) => g.joined), friends = conns.connected;
  const yours = { perms: access.your_perms, items: access.your_items };
  panel.innerHTML = `<p class="muted small">Share this lesson with a study group or a connection, and choose what they get and what they may do.
      Each person's progress stays their own.${L.mine ? "" : " You can pass on at most what you were given."}</p>
    <form id="share-form" class="stack">
      <div><label for="target">Share with</label><select id="target" name="target" required>
        ${joined.length ? `<optgroup label="Study groups">${joined.map((g) => `<option value="g${g.id}">👥 ${esc(g.name)}</option>`).join("")}</optgroup>` : ""}
        ${friends.length ? `<optgroup label="Connections">${friends.map((p) => `<option value="u${p.id}">👤 ${esc(p.display_name)} (@${esc(p.username)})</option>`).join("")}</optgroup>` : ""}
      </select></div>
      <fieldset><legend>What they get</legend><div class="checks">${checkboxes("item", ITEM_LABEL, access.items, yours.items, yours.items)}</div></fieldset>
      <fieldset><legend>What they may do</legend><div class="checks">${checkboxes("perm", PERM_LABEL, access.perms, yours.perms,
        ["view", "interact"].filter((k) => yours.perms.includes(k)), ["view"])}</div></fieldset>
      <div><label for="note">Note (optional)</label><input id="note" name="note" maxlength="300" placeholder="e.g. Great for revising chapter 3"></div>
      <button class="primary" ${joined.length || friends.length ? "" : "disabled"}>Share</button>
      ${joined.length || friends.length ? "" : `<p class="small muted">Join a study group or connect with someone in <a href="#/community">Community</a> first.</p>`}
    </form>
    <h3 style="margin-top:20px">${L.mine ? "Who has access" : "People you've shared with"}</h3>
    <div id="access-list">${access.grants.length ? access.grants.map((g) => `<div class="list-row share-row">
        <div>${g.group_id ? `👥 <b>${esc(g.group_name)}</b> <span class="small muted">group</span>` : `👤 <b>${esc(g.user_name)}</b> <span class="small muted">@${esc(g.username)}</span>`}
          <div class="small">${esc(shareSummary(g))}</div>
          <div class="small muted">shared by ${esc(g.granted_by)}${g.note ? ` — “${esc(g.note)}”` : ""}</div>
          ${L.mine ? `<details class="small"><summary>Change</summary><form class="stack" data-share="${g.id}">
            <div class="checks">${checkboxes("item", ITEM_LABEL, access.items, Object.keys(ITEM_LABEL), g.items)}</div>
            <div class="checks">${checkboxes("perm", PERM_LABEL, access.perms, Object.keys(PERM_LABEL), g.perms, ["view"])}</div>
            <button class="small-btn primary">Save</button></form></details>` : ""}</div>
        <button class="danger small" data-revoke="${g.id}">Revoke</button></div>`).join("")
      : `<p class="muted small">Not shared with anyone yet.</p>`}</div>`;
  $("#share-form").onsubmit = async (e) => {
    e.preventDefault();
    const t = e.target.target.value, body = { note: e.target.note.value, perms: picked(e.target, "perm"), items: picked(e.target, "item") };
    if (!body.items.length) return toast("Choose at least one thing to share");
    body[t[0] === "g" ? "group_id" : "user_id"] = +t.slice(1);
    try { await api(`/api/lessons/${L.id}/share`, { json: body }); toast("Shared!"); tabShare(panel, L); }
    catch (err) { toast(err.message); }
  };
  $$("form[data-share]", panel).forEach((f) => f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api(`/api/shares/${f.dataset.share}`, { method: "PUT", json: { perms: picked(f, "perm"), items: picked(f, "item") } });
      toast("Share updated"); tabShare(panel, L);
    } catch (err) { toast(err.message); }
  });
  $$("[data-revoke]", panel).forEach((b) => b.onclick = async () => {
    await api(`/api/shares/${b.dataset.revoke}`, { method: "DELETE" }); toast("Access revoked"); tabShare(panel, L);
  });
}

// ------------------------------------------------------------------ adaptive practice (Bloom's taxonomy)

const LEVEL_SHORT = { remember: "Rem", understand: "Und", apply: "App", analyze: "Ana", evaluate: "Eva", create: "Cre" };
const STATE_MARK = { none: "", new: "○", learning: "◐", mastered: "●" };

function ladderHtml(data) {
  return `<div class="table-wrap"><table class="ladder"><thead><tr><th>Concept</th>${data.levels.map((l) =>
      `<th title="${esc(l)}">${LEVEL_SHORT[l]}</th>`).join("")}<th>Progress</th></tr></thead>
    <tbody>${data.ladder.map((r) => `<tr><td>${esc(r.concept)}</td>${data.levels.map((l) =>
      `<td class="lv ${r.levels[l]}${r.current === l ? " current" : ""}" title="${esc(l)}: ${esc(r.levels[l] === "none" ? "no questions" : r.levels[l])}">${STATE_MARK[r.levels[l]]}</td>`).join("")}
      <td>${meter(r.progress)}</td></tr>`).join("")}</tbody></table></div>
    <p class="small muted">● mastered (two right in a row) · ◐ in progress · ○ not tried · blank: no question at that level.
      Levels climb from Remember to Create.</p>`;
}

async function tabAdaptive(panel, L, last = null) {
  const data = await api(`/api/lessons/${L.id}/adaptive${last ? `?last=${last}` : ""}`);
  const q = data.question;
  const body = q ? `<div class="q" data-q="${q.id}" data-type="${q.qtype}">
      <div class="row spread"><b>${esc(q.concept)}</b><span><span class="chip accent">${esc(q.bloom)}</span><span class="chip">${esc(QTYPE_LABEL[q.qtype] || q.qtype)}</span><span class="chip diff-${esc(q.difficulty)}">${esc(q.difficulty)}</span></span></div>
      <div>${text(q.question)}</div>
      ${q.options.length ? `<div class="opts">${q.options.map((o, j) => `<button data-j="${j}">${q.qtype === "true_false" ? "" : `${String.fromCharCode(65 + j)}. `}${text(o)}</button>`).join("")}</div>`
        : `<form class="stack typed"><textarea name="a" rows="${q.qtype === "fill_blank" ? 1 : 3}" required placeholder="${q.qtype === "fill_blank" ? "Type the missing term" : "Write your answer"}"></textarea><div><button class="primary">Check</button></div></form>`}
      <div class="why hidden"></div>
      <div class="row hidden" id="next-row" style="margin-top:8px"><button class="primary" id="next-q">Next question →</button></div></div>`
    : `<div class="empty"><div style="font-size:2rem">🏔️</div>${esc(data.reason)}</div>`;
  panel.innerHTML = `<p class="muted small">Adaptive practice picks the next question for you: the concept you most need, at the lowest
      cognitive level you haven't mastered yet, from recalling it up to creating with it.</p>
    ${q ? `<div class="reason">💡 ${esc(data.reason)}</div>` : ""}${body}
    <h3 style="margin-top:18px">Your Bloom ladder</h3>${ladderHtml(data)}`;
  if (!q) return;
  const box = $(".q", panel);
  const finish = (r) => {
    const why = $(".why", box);
    why.innerHTML = `${r.correct ? "✅ Correct." : "❌ Not quite."}${r.feedback ? ` ${esc(r.feedback)}` : ""}
      ${r.answer_text ? `<div class="small"><b>Answer:</b> ${text(r.answer_text)}</div>` : ""}<div class="small">${text(r.explanation)}</div>`;
    why.classList.remove("hidden");
    $("#next-row").classList.remove("hidden");
    $("#next-q").onclick = () => tabAdaptive(panel, L, q.id);
  };
  $$(".opts button", box).forEach((btn) => btn.onclick = async () => {
    if (box.dataset.done) return;
    box.dataset.done = 1;
    const r = await api(`/api/quiz/${q.id}/attempt`, { json: { chosen: +btn.dataset.j } });
    $$(".opts button", box).forEach((b) => { b.disabled = true; if (+b.dataset.j === r.answer_index) b.classList.add("right"); });
    if (!r.correct) btn.classList.add("wrong");
    finish(r);
  });
  const form = $("form.typed", box);
  if (form) form.onsubmit = async (e) => {
    e.preventDefault();
    if (box.dataset.done) return;
    const btn = $("button", form); btn.disabled = true; btn.innerHTML = `<span class="spinner"></span>`;
    try {
      const r = await api(`/api/quiz/${q.id}/attempt`, { json: { answer: form.a.value } });
      box.dataset.done = 1; form.a.disabled = true; btn.remove();
      finish(r);
    } catch (err) { toast(err.message); btn.disabled = false; btn.textContent = "Check"; }
  };
}

// ------------------------------------------------------------------ spaced repetition: deck and today's review

function deckSummary(d) {
  const tile = (label, value, hint) => `<div title="${esc(hint)}"><span class="small muted">${label}</span><b>${value ?? "–"}</b></div>`;
  return `<div class="kv deck">${tile("Due", d.due_reviews, "reviews due now")}${tile("New", d.new, "never reviewed")}
      ${tile("Learning", d.learning, "in their first steps")}${tile("Young", d.young, "interval under 21 days")}
      ${tile("Mastered", d.mastered, "interval of 21 days or more")}
      ${tile("Retention", d.retention != null ? `${d.retention}%` : "–", `scheduled reviews remembered, last ${d.window_days} days`)}</div>`;
}

function forecastHtml(f) {
  const max = Math.max(1, ...f);
  const day = (i) => i === 0 ? "Today" : new Date(Date.now() + i * 864e5).toLocaleDateString(undefined, { weekday: "short" });
  return `<div class="forecast">${f.map((n, i) => `<div class="bar"><div style="height:${Math.round(60 * n / max)}px" title="${n} due"></div>
    <span class="small">${n}</span><span class="small muted">${day(i)}</span></div>`).join("")}</div>`;
}

async function renderReview() {
  app.innerHTML = `<h1>Today's review</h1><div id="review"><div class="empty"><span class="spinner"></span></div></div>`;
  const d = await api("/api/reviews/today");
  const box = $("#review");
  if (!d.cards) { box.innerHTML = `<div class="empty card">No flashcards yet. Add a lesson and its cards appear here.</div>`; return; }
  const queue = d.queue;
  const stats = (s) => `${deckSummary(s)}
      <p class="small muted">${s.reviews} reviews in the last ${s.window_days} days · ${s.success_rate ?? "–"}% remembered overall ·
        across ${s.lessons} lesson${s.lessons === 1 ? "" : "s"}. Scheduling is SM-2: each card comes back just before you'd forget it.</p>
      <h3>Next 7 days</h3>${forecastHtml(s.forecast)}`;
  box.innerHTML = `<div class="card" id="review-stats">${stats(d)}</div>
    <div class="card" style="margin-top:16px" id="review-card"></div>`;
  // The tiles and the forecast follow each grade, as the queue below does (they used to need a page refresh).
  const refreshStats = () => api("/api/reviews/today?limit=1").then((s) => { const el = $("#review-stats"); if (el) el.innerHTML = stats(s); }).catch(() => {});
  const draw = () => {
    const panel = $("#review-card");
    if (!queue.length) { panel.innerHTML = `<div class="empty"><div style="font-size:2rem">🎉</div><b>All caught up for today.</b></div>`; return; }
    const c = queue[0];
    panel.innerHTML = `<div class="row spread" style="margin-bottom:10px"><span class="small muted">${queue.length} to go · <a href="#/lesson/${c.lesson_id}/cards">${esc(c.lesson_title)}</a></span>
        <span><span class="chip accent">${esc(c.bloom || "remember")}</span><span class="chip">${esc(c.state)}</span></span></div>
      <div class="flash" id="flash" tabindex="0"><div class="inner"><div class="face front">${text(c.front)}</div><div class="face back">${text(c.back)}</div></div></div>
      <div class="grades hidden" id="grades"><button data-g="again" class="danger">Again</button><button data-g="hard">Hard</button><button data-g="good" class="primary">Good</button><button data-g="easy">Easy</button></div>`;
    const flash = $("#flash");
    const flip = () => { flash.classList.toggle("flipped"); $("#grades").classList.remove("hidden"); };
    flash.onclick = (e) => { if (!e.target.closest(".ts")) flip(); };
    flash.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } };
    $$("#grades button").forEach((b) => b.onclick = async () => {
      const r = await api(`/api/cards/${c.id}/review`, { json: { grade: b.dataset.g } });
      queue.shift();
      if (b.dataset.g === "again") queue.push(c);
      toast(r.interval_days < 1 ? "See it again soon" : `Next review in ${Math.round(r.interval_days)} day${Math.round(r.interval_days) === 1 ? "" : "s"}`);
      draw();
      refreshStats();
    });
  };
  draw();
}

// ------------------------------------------------------------------ community

function personButton(p) {
  return { none: `<button class="primary" data-connect="${p.id}">Connect</button>`,
    outgoing: `<button data-cancel="${p.id}" title="Cancel request">Requested ✕</button>`,
    incoming: `<button class="primary" data-connect="${p.id}">Accept request</button>`,
    connected: `<a class="btn" href="#/messages/${p.id}">💬 Message</a>`,
    rejected: `<span class="chip" title="They declined your request. They can still connect with you.">Declined</span>`,
    blocked: `<button data-unblock="${p.id}">Unblock</button>` }[p.status] || "";
}

function personRow(p) {
  return `<div class="list-row"><div class="person">${avatar(p.display_name)}<div>
      <a href="#/person/${p.id}"><b>${esc(p.display_name)}</b></a> <span class="muted small">@${esc(p.username)} · ${p.lessons} lesson${p.lessons === 1 ? "" : "s"}</span>
      ${p.course || p.institution ? `<div class="small muted">${esc([p.course, p.institution].filter(Boolean).join(" · "))}</div>` : ""}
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
  $$("[data-unblock]", root).forEach((b) => b.onclick = async () => { await api(`/api/people/${b.dataset.unblock}/block`, { method: "DELETE" }); toast("Unblocked"); refresh(); });
  $$("[data-block]", root).forEach((b) => b.onclick = async () => {
    if (!confirm("Block this person? They won't be able to find you, connect, message you or share with you, and your connection ends.")) return;
    await api(`/api/people/${b.dataset.block}/block`, { method: "POST" }); toast("Blocked"); refresh();
  });
}

async function renderPerson(id) {
  const p = await api(`/api/people/${id}`);
  const status = { none: "Not connected", outgoing: "Request sent", incoming: "Wants to connect with you", connected: "Connected",
    rejected: "Declined your request", blocked: "Blocked by you" }[p.status];
  app.innerHTML = `${flow("Connect", "Share", "Collaborate")}
    <div class="card" style="max-width:640px"><a href="#/community" class="small">← Community</a>
      <div class="person" style="margin:10px 0">${avatar(p.display_name)}<div><h2 style="margin:0">${esc(p.display_name)}</h2>
        <span class="muted small">@${esc(p.username)} · ${status}${p.mutual_connections ? ` · ${p.mutual_connections} mutual connection${p.mutual_connections === 1 ? "" : "s"}` : ""}</span></div></div>
      ${p.profile_hidden ? `<p class="muted small">${esc(p.display_name)} shows their profile to connections only.</p>` : `
        <div class="kv" style="margin-bottom:12px">
          ${p.institution ? `<div><span class="small muted">Institution</span><b style="font-size:.95rem">${esc(p.institution)}</b></div>` : ""}
          ${p.course ? `<div><span class="small muted">Course</span><b style="font-size:.95rem">${esc(p.course)}</b></div>` : ""}
          <div><span class="small muted">Lessons</span><b>${p.lessons}</b></div>
          <div><span class="small muted">Topic match</span><b>${p.match}%</b></div></div>
        ${p.bio ? `<p>${esc(p.bio)}</p>` : ""}
        ${p.interests?.length ? `<h4>Interests</h4><div>${p.interests.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}`}
      ${p.shared_topics.length ? `<h4>Topics you both study</h4><div>${p.shared_topics.map((t) => `<span class="chip accent">${esc(t)}</span>`).join("")}</div>` : ""}
      <div class="row" id="person-actions" style="margin-top:16px">${personButton(p)}
        ${p.status === "connected" ? `<button data-cancel="${p.id}">Remove connection</button>` : ""}
        ${p.status !== "blocked" ? `<button class="danger" data-block="${p.id}">Block</button>` : ""}</div>
    </div>`;
  wirePeople($("#person-actions"), () => renderPerson(id));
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
        <div class="row"><button class="primary" data-accept="${r.request_id}">Accept</button><button data-decline="${r.request_id}">Reject</button>
          <button class="danger" data-block="${r.id}">Block</button></div></div>`).join("")}</div>` : ""}
    <div class="two">
      <div class="card"><h2>People</h2><p class="muted small">Suggested learners, ranked by how much their study topics overlap with yours.
          ${conns.connected.length ? `You have ${conns.connected.length} connection${conns.connected.length === 1 ? "" : "s"}.` : ""}</p>
        <div id="people">${people.length ? people.map(personRow).join("") : `<div class="empty">No other learners yet. Ask a classmate to create an account.</div>`}</div>
        ${conns.blocked.length ? `<details style="margin-top:12px"><summary class="small">Blocked (${conns.blocked.length})</summary><div id="blocked">${conns.blocked.map((b) => `<div class="list-row">
          <div><b>${esc(b.display_name)}</b> <span class="small muted">@${esc(b.username)}</span></div><button data-unblock="${b.id}">Unblock</button></div>`).join("")}</div></details>` : ""}</div>
      <div class="card"><h2>Study groups</h2>
        <form id="group-form" class="stack" style="margin-bottom:14px">
          <div class="row"><input name="name" placeholder="New group name, e.g. ML Revision Squad" required minlength="2" style="flex:1"><button class="primary">Create</button></div>
          <input name="description" placeholder="What is this group for? (optional)">
          ${state.me.permissions.includes("course:create") ? `<label class="check"><input type="checkbox" name="kind" value="course"> A course (instructors): listed first for everyone in ${esc(state.me.tenant?.name || "your organisation")}</label>` : ""}</form>
        <div>${groups.length ? groups.map((g) => `<div class="list-row"><div><b>${esc(g.name)}</b>${g.kind === "course" ? ' <span class="chip accent">course</span>' : ""}
            <div class="small muted">${g.members} member${g.members === 1 ? "" : "s"} · ${g.shared} shared lesson${g.shared === 1 ? "" : "s"}</div>
            ${g.description ? `<div class="small">${esc(g.description)}</div>` : ""}</div>
            ${g.joined ? `<a class="btn primary" href="#/group/${g.id}">Open</a>` : `<button data-join="${g.id}">Join</button>`}</div>`).join("")
          : `<div class="empty">No groups yet — create the first one.</div>`}</div></div>
    </div>`;
  wirePeople(app, renderCommunity);
  $$("[data-accept]").forEach((b) => b.onclick = async () => { await api(`/api/connections/${b.dataset.accept}/accept`, { method: "POST" }); toast("Connected"); pollBadges(); renderCommunity(); });
  $$("[data-decline]").forEach((b) => b.onclick = async () => { await api(`/api/connections/${b.dataset.decline}/reject`, { method: "POST" }); pollBadges(); renderCommunity(); });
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
    const body = Object.fromEntries(new FormData(e.target)); body.kind = body.kind || "group";
    try { const r = await api("/api/groups", { json: body }); location.hash = `#/group/${r.id}`; }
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
    ${first.can_send ? `<div id="ref-picker" class="ref-picker" hidden>
        <select name="lesson" aria-label="Lesson"><option value="">Choose a lesson…</option></select>
        <input name="loc" placeholder="18:42 or p. 14" maxlength="20" aria-label="Time or page" style="width:120px">
        <select name="concept" aria-label="Concept"><option value="">Any concept</option></select>
        <button type="button" id="ref-clear" class="small-btn" title="Remove the reference">✕</button>
        <p class="small muted ref-help">Point at a lesson: <b>Lesson</b> is required; a <b>time</b> (1:23) or <b>page</b> (p. 4) and a
          <b>concept</b> are optional, and a concept brings its own moment. ${esc(first.peer.display_name)} gets a card that opens the lesson there.</p>
        <span class="small" id="ref-preview"></span>
        <label class="check small hidden" id="ref-share"><input type="checkbox" checked>
          Also share this lesson with ${esc(first.peer.display_name)} (they can't open it yet)</label></div>
      <form id="dm-form"><button type="button" id="ref-toggle" title="Attach a lesson reference">📎</button>
        <input name="m" placeholder="Write a private message…" autocomplete="off"><button class="primary">Send</button></form>`
      : `<p class="small muted">You're no longer connected with ${esc(first.peer.display_name)}, so you can't send new messages.</p>`}`;
  const log = $("#dm-log");
  let last = 0;
  const add = (msgs) => {
    for (const m of msgs) {
      last = m.id;
      const div = document.createElement("div");
      div.className = `msg ${m.sender_id === state.me.id ? "mine" : ""}`;
      div.innerHTML = `<div class="who">${new Date(m.created_at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</div>${text(m.body)}${refCard(m.ref, m.sender_id === state.me.id, first.peer)}`;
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
  const picker = $("#ref-picker");
  const refOf = () => picker && !picker.hidden && picker.lesson.value
    ? { lesson_id: +picker.lesson.value, loc: picker.loc.value.trim(), concept: picker.concept.value } : null;
  const preview = async () => {
    const ref = refOf(); const box = $("#ref-preview");
    if (!ref) { box.textContent = ""; return; }
    const q = new URLSearchParams({ lesson_id: ref.lesson_id, loc: ref.loc, concept: ref.concept, text: $("#dm-form").m.value });
    q.set("peer_id", peerId);
    try {
      const r = await api(`/api/messages/reference?${q}`);
      box.innerHTML = `📎 ${esc(r.title)}${r.concept ? ` · ${esc(r.concept)}` : ""}${r.loc ? ` · ${esc(r.loc)}` : ""}`;
      $("#ref-share").classList.toggle("hidden", r.peer_can_open !== false);
    } catch (err) { box.textContent = err.message; $("#ref-share").classList.add("hidden"); }
  };
  if (picker) {
    for (const el of ["lesson", "loc", "concept"]) picker[el] = $(`[name=${el}]`, picker);
    $("#ref-toggle").onclick = async () => {
      picker.hidden = !picker.hidden;
      if (!picker.hidden && picker.lesson.options.length === 1) {
        const lessons = (await api("/api/lessons")).filter((l) => l.status === "ready");
        picker.lesson.insertAdjacentHTML("beforeend", lessons.map((l) => `<option value="${l.id}">${esc(l.title)}</option>`).join(""));
      }
    };
    picker.lesson.onchange = async () => {
      picker.concept.innerHTML = `<option value="">Any concept</option>`;
      if (picker.lesson.value) {
        const L = await api(`/api/lessons/${picker.lesson.value}`);
        picker.concept.insertAdjacentHTML("beforeend", (L.analysis.concepts || []).map((c, i) => `<option value="${esc(c.term)}">${i + 1}. ${esc(c.term)}</option>`).join(""));
      }
      preview();
    };
    picker.loc.onchange = preview; picker.concept.onchange = preview;
    $("#ref-clear").onclick = () => { picker.hidden = true; picker.lesson.value = ""; preview(); };
  }
  // Share a referenced lesson with the other person, or ask them for it, from the message itself
  log.addEventListener("click", async (e) => {
    const share = e.target.closest("[data-share-lesson]"), ask = e.target.closest("[data-ask-lesson]");
    if (share) {
      share.disabled = true;
      try {
        await api(`/api/lessons/${share.dataset.shareLesson}/share`, { json: { user_id: peerId, permission: "view" } });
        toast(`Shared with ${first.peer.display_name}`); renderMessages(peerId);
      } catch (err) { toast(err.message); share.disabled = false; }
    } else if (ask) {
      ask.disabled = true;
      try {
        // plain text: a reference needs its sender to be able to open the lesson, which is the point here
        await api(`/api/messages/${peerId}`, { json: { content: `Could you share “${ask.dataset.title}” with me? I can't open it yet.` } });
        toast("Asked"); renderMessages(peerId);
      } catch (err) { toast(err.message); ask.disabled = false; }
    }
  });
  $("#dm-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const content = e.target.m.value.trim(), ref = refOf(); if (!content && !ref) return;
    try {
      if (ref && !$("#ref-share").classList.contains("hidden") && $("#ref-share input").checked) {
        await api(`/api/lessons/${ref.lesson_id}/share`, { json: { user_id: peerId, permission: "view" } });   // share, then point at it
      }
      await api(`/api/messages/${peerId}`, { json: { content, ref } });
      $("#ref-share").classList.add("hidden");
      e.target.reset(); if (picker) { picker.hidden = true; picker.lesson.value = ""; $("#ref-preview").textContent = ""; }
      if (!last) log.innerHTML = "";
      add((await api(`/api/messages/${peerId}?after=${last}`)).messages);
    } catch (err) { toast(err.message); }
  });
}

function refCard(ref, mine = false, peer = null) {
  if (!ref) return "";
  const bare = (ref.loc || "").replace(/^\[|\]$/g, "");
  const where = bare ? `${ref.kind === "page" ? "Page" : "Timestamp"}: ${esc(bare)}` : "";
  const jump = ref.kind === "timestamp" ? `data-jump-t="${parseTime(bare)}"` : ref.kind === "page" ? `data-jump-page="${esc(bare.replace(/\D/g, ""))}"` : "";
  return `<div class="ref-card"><div>📎 <b>Lecture:</b> ${esc(ref.title)}</div>${where ? `<div>${where}</div>` : ""}
    ${ref.concept ? `<div>Concept: ${esc(ref.concept)}</div>` : ""}
    ${ref.available ? `<a class="small" href="#/lesson/${ref.lesson_id}" ${jump}>Open in the lesson →</a>`
      : `<div class="small muted">Not shared with you yet.</div>
         ${peer ? `<button class="small-btn" data-ask-lesson="${ref.lesson_id}" data-title="${esc(ref.title)}">Ask ${esc(peer.display_name)} to share it</button>` : ""}`}
    ${mine && peer && ref.peer_can_open === false ? `<div class="ref-warn small">${esc(peer.display_name)} can't open this lesson yet.
        <button class="small-btn" data-share-lesson="${ref.lesson_id}">Share it with ${esc(peer.display_name)}</button></div>` : ""}</div>`;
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


const LEVEL_NAME = { remember: "Remember", understand: "Understand", apply: "Apply", analyze: "Analyze", evaluate: "Evaluate", create: "Create" };
const pct = (v) => (v === null || v === undefined ? "–" : `${v}%`);
const dayLabel = (d) => new Date(d + "T12:00:00").toLocaleDateString([], { weekday: "short", day: "numeric" });

function barChart(rows, value, label, { unit = "", max = null } = {}) {
  const top = max ?? Math.max(1, ...rows.map((r) => value(r) || 0));
  return `<div class="spark labelled">${rows.map((r) => `<div class="col" title="${esc(label(r))}: ${value(r) ?? "–"}${unit}">
    <div style="height:${(100 * (value(r) || 0)) / top}%"></div></div>`).join("")}</div>`;
}

async function renderDashboard() {
  const [d, p] = await Promise.all([api("/api/dashboard"), api("/api/progress")]);
  const t = d.tiles, a = d.analytics, c = a.consistency;
  const tile = (v, l, sub = "") => `<div class="card tile"><div class="v">${v}</div><div class="l">${l}</div>${sub ? `<div class="small muted">${sub}</div>` : ""}</div>`;
  const list = (rows, row, none) => rows.length ? rows.map(row).join("") : `<div class="empty small">${none}</div>`;
  const levelRows = (rows, key, names) => rows.length ? `<div class="bars">${rows.map((r) => `<div class="bar"><span>${esc(names[r[key]] || r[key])}
      <span class="small muted">· ${r.answered}</span></span>${meter(r.accuracy)}<b>${r.accuracy}%</b></div>`).join("")}</div>`
    : `<div class="empty small">Answer some quiz questions to see this.</div>`;
  app.innerHTML = `${flow("Evaluate")}
    <h1>Dashboard</h1>
    <div class="tiles">
      ${tile(t.lectures, "Lectures")}
      ${tile(t.study_hours, "Study hours", `${a.learning_time.reduce((s, x) => s + x.minutes, 0).toFixed(0)} min in 30 days`)}
      ${tile(pct(t.quiz_accuracy), "Quiz accuracy", `${t.quiz_answers} answers`)}
      ${tile(pct(t.flashcard_retention), "Flashcard retention", `${a.retention.scheduled_reviews} scheduled reviews`)}
      ${tile(`${t.topics_completed}<span class="small muted"> / ${t.topics_total}</span>`, "Topics completed")}
      ${tile(t.reviews_due, "Reviews due", `<a href="#/review">Review now →</a>`)}
    </div>
    <div class="two" style="margin-bottom:16px">
      <div class="card"><h3>Recommended revision</h3>
        ${list(d.recommended, (r) => `<div class="list-row rec ${r.kind}">${r.href ? `<a href="${r.href}">${esc(r.text)}</a>` : `<span>${esc(r.text)}</span>`}</div>`,
          "Nothing to revise right now. Add a lesson or take a quiz.")}</div>
      <div class="card"><h3>Weak concepts</h3><p class="small muted">Under 60% mastery, weakest first.</p>
        ${list(d.weak_concepts, (w) => `<div class="list-row"><div><b>${esc(w.term)}</b>
            <div class="small muted"><a href="#/lesson/${w.lesson_id}">${esc(w.lesson)}</a>${w.weakest ? ` · weakest in ${esc(w.weakest)}` : ""}${w.days_since != null ? ` · ${w.days_since ? `${w.days_since} d ago` : "today"}` : ""}</div></div>
            <div style="width:40%">${meter(w.mastery)}<div class="small muted" style="text-align:right">${w.mastery}%</div></div></div>`, "No weak concepts.")}</div>
    </div>
    <div class="three" style="margin-bottom:16px">
      <div class="card"><h3>Recent lectures</h3>${list(d.recent_lectures, (l) => `<div class="list-row"><div><a href="#/lesson/${l.id}">${esc(l.title)}</a>
          <div class="small muted">${l.last_active ? `studied ${ago(l.last_active)}` : "not studied yet"}</div></div><div style="width:30%">${meter(l.mastery)}</div></div>`, "No lectures yet.")}</div>
      <div class="card"><h3>Recent quizzes</h3>${list(d.recent_quizzes, (q) => `<div class="list-row"><div><a href="#/lesson/${q.lesson_id}/quiz">${esc(q.title)}</a>
          <div class="small muted">${dayLabel(q.day)} · ${q.correct}/${q.answered} right</div></div><b>${q.accuracy}%</b></div>`, "No quizzes taken yet.")}</div>
      <div class="card"><h3>Upcoming reviews</h3><p class="small muted">${d.upcoming_reviews.due_now} due now (new cards included); reviewed cards coming due:</p>
        <div class="forecast">${d.upcoming_reviews.forecast.map((f, i) => `<div class="bar"><span class="small">${f.count}</span>
          <div style="height:${(60 * f.count) / Math.max(1, ...d.upcoming_reviews.forecast.map((x) => x.count))}px"></div>
          <span class="small muted">${i ? `+${i + 1} d` : "24 h"}</span></div>`).join("")}</div></div>
    </div>
    <div class="card" style="margin-bottom:16px"><h3>Learning progress</h3>
      ${list(d.learning_progress, (l) => `<div class="list-row"><a href="#/lesson/${l.id}">${esc(l.title)}</a>
        <div class="row" style="width:50%;flex-wrap:nowrap"><span class="small muted" style="white-space:nowrap">${l.topics_completed}/${l.topics} topics</span><div style="flex:1">${meter(l.mastery)}</div></div></div>`, "No lessons yet.")}</div>

    <h2>Analytics</h2>
    <div class="two" style="margin-bottom:16px">
      <div class="card"><h3>Learning time · 30 days</h3>${barChart(a.learning_time, (x) => x.minutes, (x) => x.day, { unit: " min" })}
        <div class="row spread small muted"><span>${dayLabel(a.learning_time[0].day)}</span><span>today</span></div></div>
      <div class="card"><h3>Learning consistency</h3>
        <div class="kv"><div><span class="small muted">Active days</span><b>${c.active_days}/${c.window_days}</b></div>
          <div><span class="small muted">Streak</span><b>${c.streak} 🔥</b></div><div><span class="small muted">Longest</span><b>${c.longest_streak}</b></div>
          <div><span class="small muted">Consistency</span><b>${c.score}%</b></div></div>
        <div class="days">${c.days.map((x) => `<span class="${x.active ? "on" : ""}" title="${esc(x.day)}"></span>`).join("")}</div></div>
    </div>
    <div class="three" style="margin-bottom:16px">
      <div class="card"><h3>Quiz accuracy · by week</h3>${barChart(a.quiz_accuracy, (x) => x.accuracy, (x) => `${x.week} (${x.answered})`, { unit: "%", max: 100 })}
        <div class="row spread small muted"><span>${esc(a.quiz_accuracy[0].week)}</span><span>this week</span></div></div>
      <div class="card"><h3>Question difficulty</h3><p class="small muted">Your latest answer to each question.</p>
        ${levelRows(a.difficulty, "difficulty", { easy: "Easy", medium: "Medium", hard: "Hard", expert: "Expert" })}</div>
      <div class="card"><h3>Cognitive level</h3><p class="small muted">Bloom's taxonomy, latest answers.</p>${levelRows(a.cognitive, "bloom", LEVEL_NAME)}</div>
    </div>
    <div class="three" style="margin-bottom:16px">
      <div class="card"><h3>Flashcard retention</h3>
        <div class="kv"><div><span class="small muted">Retention</span><b>${pct(a.retention.retention)}</b></div><div><span class="small muted">All reviews</span><b>${pct(a.retention.success_rate)}</b></div></div>
        ${barChart(a.retention.weekly, (x) => x.retention, (x) => `${x.week} (${x.reviews})`, { unit: "%", max: 100 })}
        <p class="small muted">${Object.entries(a.retention.states).map(([k, v]) => `${v} ${k}`).join(" · ")}</p></div>
      <div class="card"><h3>Revision frequency</h3>
        <div class="kv"><div><span class="small muted">Reviews · 30 d</span><b>${a.revision.reviews}</b></div><div><span class="small muted">Review days</span><b>${a.revision.review_days}</b></div>
          <div><span class="small muted">Per review day</span><b>${a.revision.per_review_day}</b></div><div><span class="small muted">Per card</span><b>${a.revision.reviews_per_card}</b></div></div></div>
      <div class="card"><h3>Topic completion</h3><p class="small muted">A topic (chapter) is complete when all its key concepts are at 80%.</p>
        <div class="big-meter">${meter(a.topic_completion.total ? Math.round((100 * a.topic_completion.completed) / a.topic_completion.total) : null)}</div>
        <p><b>${a.topic_completion.completed}</b> of ${a.topic_completion.total} topics</p></div>
    </div>
    <div class="two">
      <div class="card"><h3>Concept mastery</h3><p class="small muted">Weakest first. Combines quiz answers (40%), explanations (40%) and flashcard recall (20%).</p>
        ${p.concepts.length ? p.concepts.map((c) => `<div class="list-row"><div><b style="text-transform:capitalize">${esc(c.term)}</b>
          <div class="small muted"><a href="#/lesson/${c.lesson_id}">${esc(c.lesson)}</a></div></div>
          <div style="width:45%">${meter(c.mastery)}<div class="small muted" style="text-align:right">${c.mastery}%</div></div></div>`).join("")
        : `<div class="empty">No practice yet.</div>`}</div>
      <div class="card"><div class="row spread"><h3 style="margin:0">AI learning report</h3><button class="primary" id="report-btn">Generate</button></div>
        <div id="report" style="margin-top:10px" class="muted small">A coach's summary of your strengths, gaps and what to study next.</div></div>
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
  const tabs = [["status", "System status"], ["monitoring", "Monitoring"], ["queue", "Job queue"], ["users", "Users & roles"],
    ["tenants", "Organisations"], ["audit", "Audit log"], ["logs", "Logs"], ["trace", "Trace"]];
  app.innerHTML = `<h1>Administration</h1>
    <div class="tabs">${tabs.map(([k, l]) => `<a href="#" data-admin="${k}" class="${k === section ? "active" : ""}">${l}</a>`).join("")}</div>
    <div id="admin-panel"><span class="spinner"></span></div>`;
  $$("[data-admin]").forEach((a) => a.onclick = (e) => { e.preventDefault(); clearTimers(); renderAdmin(a.dataset.admin); });
  const panel = $("#admin-panel");
  const draw = { status: adminStatus, monitoring: adminMonitoring, queue: adminQueue, users: adminUsers, tenants: adminTenants,
    audit: adminAudit, logs: adminLogs, trace: adminTrace }[section];
  await draw(panel, ...(section === "trace" && state.traceId ? [state.traceId] : []));
  if (["status", "queue", "monitoring"].includes(section)) every(10000, () => draw(panel).catch(() => {}));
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
  const [users, tenants] = await Promise.all([api("/api/admin/users"), api("/api/admin/tenants")]);
  panel.innerHTML = `<div class="card"><table class="prov"><tr><td>User</td><td>Role</td><td>Organisation</td><td>Last sign-in</td><td></td></tr>
    ${users.map((u) => `<tr><td><b>${esc(u.display_name)}</b> <span class="small muted">@${esc(u.username)}</span>${u.disabled ? ' <span class="badge failed">disabled</span>' : ""}</td>
      <td><select data-role="${u.id}">${["learner", "instructor", "admin"].map((r) => `<option ${u.roles.includes(r) ? "selected" : ""}>${r}</option>`).join("")}</select></td>
      <td><select data-tenant="${u.id}" aria-label="Organisation">${tenants.map((t) => `<option value="${t.id}" ${t.id === u.tenant_id ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></td>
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
  $$("[data-tenant]", panel).forEach((sel) => sel.onchange = async () => {
    if (!confirm("Move this account? It leaves its groups and connections, its lessons move with it, and it is signed out.")) return adminUsers(panel);
    await api(`/api/admin/users/${sel.dataset.tenant}/tenant`, { method: "PUT", json: { tenant_id: +sel.value } }); toast("Moved"); adminUsers(panel);
  });
}

async function adminTenants(panel) {
  const tenants = await api("/api/admin/tenants");
  panel.innerHTML = `<div class="card"><p class="small muted">Each organisation (a university, say) has its own learners, courses and content:
      nobody finds, connects with or shares with anyone outside their own. Learners join one with its code when they sign up.</p>
    <table class="prov"><tr><td>Organisation</td><td>Learners</td><td>Courses</td><td>Join code</td></tr>
    ${tenants.map((t) => `<tr><td><b>${esc(t.name)}</b> <span class="small muted">${esc(t.slug)}</span></td><td>${t.users}</td><td>${t.courses}</td>
      <td>${t.id === 1 ? '<span class="small muted">no code: the default</span>' : `<button class="small" data-code="${t.id}">New code</button>`}</td></tr>`).join("")}</table>
    <form id="tenant-form" class="row" style="margin-top:14px"><input name="name" placeholder="e.g. University of Mumbai" required minlength="2" style="flex:2">
      <input name="slug" placeholder="short-name" required pattern="[a-z0-9]+(-[a-z0-9]+)*" title="Lower-case letters, digits and hyphens" style="flex:1"><button class="primary">Add organisation</button></form>
    <div id="tenant-code" class="brief hidden" style="margin-top:12px"></div></div>`;
  const show = (name, code) => { const box = $("#tenant-code"); box.classList.remove("hidden");
    box.innerHTML = `Join code for <b>${esc(name)}</b>: <code style="font-size:1.1rem">${esc(code)}</code>
      <div class="small muted">Shown once: only its fingerprint is stored. Give it to the organisation's learners.</div>`; };
  $("#tenant-form").onsubmit = async (e) => {
    e.preventDefault();
    try { const r = await api("/api/admin/tenants", { json: Object.fromEntries(new FormData(e.target)) }); const name = e.target.name.value;
      await adminTenants(panel); show(name, r.code); } catch (err) { toast(err.message); }
  };
  $$("[data-code]", panel).forEach((b) => b.onclick = async () => {
    if (!confirm("Make a new join code? The old one stops working.")) return;
    const r = await api(`/api/admin/tenants/${b.dataset.code}/code`, { method: "POST" });
    show(tenants.find((t) => t.id === +b.dataset.code).name, r.code);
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
      [${esc(e.service)}] ${esc(e.msg)} ${e.request_id && e.request_id !== "-" ? `<a href="#" data-rid="${esc(e.request_id)}" class="muted">${esc(e.request_id)}</a>
        <a href="#" data-trace="${esc(e.request_id)}" class="small">trace →</a>` : ""}</div>`).join("") || "No log lines."}</div>`;
  $("#log-filter").onsubmit = (e) => { e.preventDefault(); adminLogs(panel, Object.fromEntries(new FormData(e.target))); };
  $$("[data-rid]", panel).forEach((a) => a.onclick = (e) => { e.preventDefault(); adminLogs(panel, { request_id: a.dataset.rid }); });
  wireTraceLinks(panel);
}

function wireTraceLinks(root) {
  $$("[data-trace]", root).forEach((a) => a.onclick = (e) => { e.preventDefault(); state.traceId = a.dataset.trace; clearTimers(); renderAdmin("trace"); });
}

// ------------------------------------------------------------------ monitoring and tracing (brief section 15)

const mb = (v) => (v == null ? "–" : v >= 1024 ? `${(v / 1024).toFixed(1)} GB` : v >= 10 ? `${Math.round(v)} MB` : `${v.toFixed(1)} MB`);
const num = (v, unit = "") => (v == null ? "–" : `${v}${unit}`);

async function adminMonitoring(panel) {
  const m = await api("/api/admin/monitoring");
  const s = m.system, q = m.queue.counts || {};
  const tile = (v, l, sub = "") => `<div class="card tile"><div class="v">${v}</div><div class="l">${l}</div>${sub ? `<div class="small muted">${sub}</div>` : ""}</div>`;
  panel.innerHTML = `<p class="small muted">The last ${m.window_minutes} minutes, from every service's structured logs, and the machine right now.
      The same numbers are exported to Prometheus at <code>/metrics</code>.</p>
    <h3>Platform</h3><div class="tiles">
      ${tile(m.api_requests.count, "API requests", `${m.api_requests.errors_5xx} errors · ${m.api_requests.refused_4xx} refused · p50 ${num(m.api_requests.p50_ms, " ms")} · p95 ${num(m.api_requests.p95_ms, " ms")}`)}
      ${tile(m.jobs.finished, "AI processing jobs", `${Object.entries(m.jobs.by_type).map(([k, v]) => `${v} ${k.replace("lesson.", "")}`).join(" · ") || "none"} · p50 ${num(m.jobs.p50_s, " s")}`)}
      ${tile(m.jobs.failed, "Failed jobs", `${q.dead ?? 0} dead in the queue`)}
      ${tile(`${q.queued ?? 0} · ${q.running ?? 0}`, "Queue: waiting · running")}
      ${tile(m.rag_queries.count, "RAG queries", `p50 ${num(m.rag_queries.p50_ms, " ms")}`)}
      ${tile(num(m.llm.p50_s, " s"), "LLM latency (p50)", `${m.llm.requests} requests · ${m.llm.errors} failed · p95 ${num(m.llm.p95_s, " s")} · ${num(m.llm.tokens_per_s, " tok/s")} · first token ${num(m.llm.ttft_p50_s, " s")}`)}
      ${tile(m.embeddings.requests, "Embedding requests", `p50 ${num(m.embeddings.p50_ms, " ms")}`)}
      ${tile(num(m.vector_db.passages), "Vector DB passages", `${m.vector_db.upserts} indexed · ${m.vector_db.searches} searches · ${mb(s.vector_db_mb)}`)}
    </div>
    <h3>Machine</h3><div class="tiles">
      ${tile(`${Math.round(s.cpu_percent)}%`, "CPU", `${s.cpu_count} threads`)}
      ${tile(mb(s.ram_used_mb), "RAM in use", `of ${mb(s.ram_total_mb)} · Ollama ${mb(s.ollama_mb)} · this service ${mb(s.process_mb)}`)}
      ${tile(s.gpu ? (s.gpu.util_percent == null ? "n/a" : `${s.gpu.util_percent}%`) : "none", "GPU", s.gpu ? `${esc(s.gpu.name)} · VRAM ${mb(s.gpu.vram_used_mb)} of ${mb(s.gpu.vram_total_mb)}` : "no NVIDIA GPU")}
      ${tile(`${s.disk_free_gb} GB`, "Storage free", `of ${s.disk_total_gb} GB · uploads ${mb(s.uploads_mb)} · logs ${mb(s.logs_mb)}`)}
      ${tile(mb(Object.values(s.databases_mb).reduce((a, b) => a + b, 0)), "Databases", Object.entries(s.databases_mb).map(([k, v]) => `${k} ${mb(v)}`).join(" · "))}
    </div>
    <div class="card"><h3>Recent warnings and errors</h3>${m.errors.length ? m.errors.map((e) => `<div class="list-row"><span class="small">
        <span class="muted">${new Date(e.ts * 1000).toLocaleTimeString()}</span> [${esc(e.service)}] ${esc(e.msg)}</span>
        ${e.request_id && e.request_id !== "-" ? `<a href="#" data-trace="${esc(e.request_id)}" class="small">trace →</a>` : ""}</div>`).join("")
      : `<p class="small muted">None in this window.</p>`}</div>`;
  wireTraceLinks(panel);
}

const SERVICE_HUE = { gateway: 250, users: 200, learning: 150, chat: 30, rag: 320, worker: 0 };

async function adminTrace(panel, requestId = null) {
  if (!requestId) {
    const recent = await api("/api/admin/requests?limit=40");
    panel.innerHTML = `<form id="trace-form" class="row" style="margin-bottom:12px"><input name="rid" placeholder="Request ID, e.g. REQ-20261005-3f9a1c0b2e" style="flex:1" required>
        <button class="primary">Trace</button></form>
      <div class="card"><h3>Recent requests</h3><p class="small muted">Pick one to see its path through the services, the queue, the models and the vector database.</p>
      <table class="prov small">${recent.map((r) => `<tr><td class="muted">${new Date(r.ts * 1000).toLocaleTimeString()}</td>
        <td>${esc(r.method)} ${esc(r.path)}</td><td>${r.status}</td><td>${Math.round(r.latency_ms)} ms</td>
        <td><a href="#" data-trace="${esc(r.request_id)}">${esc(r.request_id)}</a></td></tr>`).join("")}</table></div>`;
    $("#trace-form").onsubmit = (e) => { e.preventDefault(); state.traceId = e.target.rid.value.trim(); adminTrace(panel, state.traceId); };
    wireTraceLinks(panel);
    return;
  }
  let t;
  try { t = await api(`/api/admin/trace/${encodeURIComponent(requestId)}`); }
  catch (err) { panel.innerHTML = `<div class="error">${esc(err.message)}</div><p><a href="#" id="trace-back">← Recent requests</a></p>`;
    $("#trace-back").onclick = (e) => { e.preventDefault(); state.traceId = null; adminTrace(panel); }; return; }
  const total = Math.max(1, t.duration_ms);
  panel.innerHTML = `<p><a href="#" id="trace-back">← Recent requests</a></p>
    <div class="card"><h3 style="margin-bottom:2px">${esc(t.request_id)}</h3>
      <p class="small muted">${new Date(t.started * 1000).toLocaleString()} · ${(t.duration_ms / 1000).toFixed(1)} s from first to last line ·
        ${t.services.map((s) => `<span class="chip" style="background:hsl(${SERVICE_HUE[s] ?? 90} 60% 92%)">${esc(s)}</span>`).join("")}</p>
      <div class="trace">${t.steps.map((s) => {
        const left = (100 * s.t_ms) / total, dur = s.latency_ms ? (100 * s.latency_ms) / total : 0;
        const start = Math.max(0, left - dur);       // a line is written when the operation ends
        return `<div class="trace-row ${s.status === "error" || s.level === "ERROR" ? "bad" : ""}">
          <div class="trace-label"><span class="small muted">+${(s.t_ms / 1000).toFixed(2)} s</span> <b>${esc(s.service || "")}</b> ${esc(s.operation)}
            ${s.latency_ms != null ? `<span class="small muted">${s.latency_ms >= 1000 ? (s.latency_ms / 1000).toFixed(1) + " s" : Math.round(s.latency_ms) + " ms"}</span>` : ""}
            ${s.error ? `<span class="small" style="color:var(--bad)">${esc(s.error)}</span>` : ""}
            ${Object.keys(s.detail).length ? `<span class="small muted">${esc(Object.entries(s.detail).filter(([k]) => k !== "path").map(([k, v]) => `${k} ${v}`).join(" · "))}</span>` : ""}</div>
          <div class="trace-bar"><div style="left:${start}%;width:${Math.max(dur, 0.6)}%;background:hsl(${SERVICE_HUE[s.service] ?? 90} 65% 55%)"></div></div></div>`;
      }).join("")}</div></div>`;
  $("#trace-back").onclick = (e) => { e.preventDefault(); state.traceId = null; adminTrace(panel); };
}

const CLASS_ICON = { user: "👤", lecture: "🎓", generated: "✨", shared: "🤝", system: "⚙️", audit: "🧾" };

async function renderPrivacy() {
  const p = await api("/api/system/privacy");
  const rows = [...p.inventory.map((t) => ({ ...t, where: `${t.store} · ${t.table}` })), ...p.stores.map((s) => ({ ...s, where: s.store }))];
  app.innerHTML = `<h1>Privacy</h1>
    <div class="card" style="margin-bottom:16px"><h3>Where your material is processed</h3>
      <p class="small muted">${p.all_local ? "Every step runs on this server. No lecture, transcript or question is sent to an outside AI provider."
        : "<b>Warning:</b> a processing step is configured outside this server."}</p>
      <div class="chain">${p.ai.map((s) => `<div class="step ${s.local ? "local" : "remote"}"><b>${esc(s.stage)}</b><span class="small">${esc(s.where)}</span>
        <span class="small">${s.local ? "✓ local" : "✗ not local"}</span></div>`).join('<span class="arrow">→</span>')}</div>
      <p class="small muted">Connection: ${p.tls ? "encrypted (TLS)" : "plain HTTP on this machine; turn on TLS (COMPANION_TLS=1) when others connect over a network"}.</p></div>
    <div class="card"><h3>What is stored, and how it's protected</h3>
      <p class="small muted">The six classes of data are kept apart. You can <a href="/api/me/export">download everything about you</a> or delete your account from your <a href="#/profile">profile</a>.</p>
      ${Object.entries(p.classes).map(([k, label]) => `<h4>${CLASS_ICON[k]} ${esc(label)}</h4>
        <table class="prov small privacy"><tr><td>Where</td><td>What</td><td>Protection</td><td>Deleted with</td></tr>
        ${rows.filter((r) => r.class === k).map((r) => `<tr><td><code>${esc(r.where)}</code></td><td>${esc(r.holds)}</td><td>${esc(r.protection)}</td><td>${esc(r.deleted_with)}</td></tr>`).join("")}</table>`).join("")}</div>`;
}

async function renderProfile() {
  app.innerHTML = `<div class="card" style="max-width:520px"><h2>Your profile</h2>
    <form id="profile-form" class="stack">
      <div><label for="dn">Display name</label><input id="dn" name="display_name" value="${esc(state.me.display_name)}" required></div>
      <div class="small muted">Username <b>@${esc(state.me.username)}</b> · unique, and how people find you ·
        organisation <b>${esc(state.me.tenant?.name || "Independent learners")}</b></div>
      <div><label for="bio">About you</label><textarea id="bio" name="bio" maxlength="300" placeholder="What are you studying? What would you like help with?">${esc(state.me.bio)}</textarea></div>
      <div class="row"><div style="flex:1;min-width:180px"><label for="inst">Institution</label><input id="inst" name="institution" maxlength="120" value="${esc(state.me.institution)}"></div>
        <div style="flex:1;min-width:180px"><label for="course">Course</label><input id="course" name="course" maxlength="120" value="${esc(state.me.course)}" placeholder="e.g. MSc IT"></div></div>
      <div><label for="interests">Interests</label><input id="interests" name="interests" value="${esc((state.me.interests || []).join(", "))}" placeholder="Comma-separated, e.g. networking, machine learning"></div>
      <div><label for="vis">Who sees your profile</label><select id="vis" name="profile_visibility">
        <option value="everyone" ${state.me.profile_visibility !== "connections" ? "selected" : ""}>Everyone signed in</option>
        <option value="connections" ${state.me.profile_visibility === "connections" ? "selected" : ""}>Only my connections</option></select>
        <div class="small muted">Your name and @username are always visible so people can find you.</div></div>
      <button class="primary">Save</button></form></div>
    <div class="card" style="max-width:520px;margin-top:16px"><h2>Your data</h2>
      <p class="small muted">Everything the Companion holds about you, and where it's processed, is listed on the <a href="#/privacy">privacy page</a>.</p>
      <div class="row"><a class="btn" href="/api/me/export">⬇ Download all my data (JSON)</a></div>
      <details style="margin-top:14px"><summary class="small">Delete my account</summary>
        <form id="delete-form" class="stack" style="margin-top:8px">
          <p class="small">This deletes your account and everything you own or wrote: your lessons (for everyone you shared them with),
            your progress, your messages and your groups. It can't be undone. Download your data first if you want a copy.</p>
          <div><label for="del-pw">Your password</label><input id="del-pw" name="password" type="password" autocomplete="current-password" required></div>
          <button class="danger">Delete my account for good</button></form></details></div>`;
  $("#delete-form").onsubmit = async (e) => {
    e.preventDefault();
    if (!confirm("Delete your account and all your data? This can't be undone.")) return;
    try { await api("/api/me", { method: "DELETE", json: { password: e.target.password.value } }); state.me = null; renderAuth(); toast("Your account was deleted"); }
    catch (err) { toast(err.message); }
  };
  $("#profile-form").onsubmit = async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(e.target));
    body.interests = body.interests.split(",").map((t) => t.trim()).filter(Boolean).slice(0, 12);
    await api("/api/me", { method: "PUT", json: body });
    Object.assign(state.me, body); $("#me-name").textContent = body.display_name; toast("Saved");
  };
}

boot().then(() => { if (!state.me) renderAuth(); });
