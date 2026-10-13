"""Chat service: conversations with lectures, group chat, private messages, and live events.

Message bodies and lecture-chat history are encrypted at rest. A WebSocket hub pushes events
(new messages, lesson processing status, connection requests) to the user's open browser tabs;
other services publish through POST /internal/events.
"""
import asyncio
import contextvars
import json
import logging
import queue
import re
import threading

import jwt
from fastapi import Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from companion import ai, rag
from platform_core import audit, auth, config, crypto, db, http, logs, metrics, security
from platform_core.service import client_ip, create_app

log = logging.getLogger("companion.chat")
DB = config.db_path("chat")

SCHEMA = audit.SCHEMA + """
CREATE TABLE IF NOT EXISTS lesson_chat (
    id INTEGER PRIMARY KEY,
    lesson_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,                 -- user | assistant
    content TEXT NOT NULL,              -- encrypted
    created_at REAL NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'     -- an answer's sources and retrieval details
);
CREATE INDEX IF NOT EXISTS idx_lesson_chat ON lesson_chat(lesson_id, user_id, id);
CREATE TABLE IF NOT EXISTS group_messages (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL,
    user_id INTEGER,                    -- NULL means the AI companion
    author TEXT NOT NULL,
    content TEXT NOT NULL,              -- encrypted
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_group_messages ON group_messages(group_id, id);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    user_low INTEGER NOT NULL,
    user_high INTEGER NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE (user_low, user_high)
);
CREATE TABLE IF NOT EXISTS direct_messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    sender_id INTEGER NOT NULL,
    body TEXT NOT NULL,                 -- encrypted
    created_at REAL NOT NULL,
    read_at REAL,
    attachment TEXT                     -- encrypted JSON: a reference to learning material, or NULL
);
CREATE INDEX IF NOT EXISTS idx_dm ON direct_messages(conversation_id, id);
"""


def _check_db():
    with db.connect(DB) as conn:
        return True, f"{db.one(conn, 'SELECT COUNT(*) AS n FROM direct_messages')['n']} private messages"


db.init(DB, SCHEMA, [("lesson_chat", "meta", "TEXT NOT NULL DEFAULT '{}'"),    # sources: brief section 6
                     ("direct_messages", "attachment", "TEXT")])                 # material references: section 10.2
app = create_app("chat", "Cognitive Companion — chat service", {"database": (_check_db, True)})


# ================================================================ live events (WebSocket hub)

class Hub:
    """Open WebSockets per user. Safe to publish from worker threads (sync endpoints)."""

    def __init__(self):
        self.sockets: dict[int, set[WebSocket]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    async def add(self, user_id: int, ws: WebSocket):
        self.loop = asyncio.get_running_loop()
        self.sockets.setdefault(user_id, set()).add(ws)
        metrics.WS_CONNECTIONS.inc()

    def remove(self, user_id: int, ws: WebSocket):
        self.sockets.get(user_id, set()).discard(ws)
        metrics.WS_CONNECTIONS.dec()

    async def send(self, user_ids: list[int], event: dict):
        for uid in set(user_ids):
            for ws in list(self.sockets.get(uid, ())):
                try:
                    await ws.send_json(event)
                except Exception:
                    self.sockets[uid].discard(ws)

    def publish(self, user_ids: list[int], event: dict):
        """Fire-and-forget from any thread."""
        if self.loop and self.loop.is_running() and any(self.sockets.get(u) for u in user_ids):
            asyncio.run_coroutine_threadsafe(self.send(user_ids, event), self.loop)


hub = Hub()


@app.websocket("/ws")
async def websocket(ws: WebSocket):
    token = ws.cookies.get("cc_access") or (ws.headers.get("authorization", "")[7:] or None)
    try:
        claims = security.verify_access_token(token or "")
    except jwt.InvalidTokenError:
        await ws.close(code=4401)
        return
    user_id = int(claims["sub"])
    await ws.accept()
    await hub.add(user_id, ws)
    await ws.send_json({"type": "hello", "user_id": user_id})
    try:
        while True:
            message = await ws.receive_text()   # clients only send keep-alive pings
            if message == "ping":
                await ws.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        hub.remove(user_id, ws)


class EventIn(BaseModel):
    user_ids: list[int]
    event: dict


@app.post("/internal/events", dependencies=[Depends(auth.require_service)])
async def publish_event(body: EventIn):
    await hub.send(body.user_ids, body.event)
    return {"ok": True}


# ================================================================ chat with a lecture

def ground_citations(reply: str, segments: list[dict]) -> tuple[str, int]:
    """Remove locators the source doesn't contain (now the pipeline's verify_locators hook; kept for callers)."""
    return rag.verify_locators(reply, segments)


def _retriever(sources: list[dict]):
    def retrieve(question: str, k: int, lexical_query: str | None = None) -> list[dict]:
        try:
            return http.post_json("rag", "/internal/search", {"question": question, "k": k, "sources": sources,
                                                               "lexical_query": lexical_query})["hits"]
        except Exception as exc:
            log.warning("retrieval failed, falling back to keyword search: %s", exc)
            return ai._keyword_retrieve(question, sources, k, lexical_query)
    return retrieve


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    # explain (default), socratic (guide me with questions) or quiz; None lets the intent router decide
    mode: str | None = Field(None, pattern="^(explain|socratic|quiz)$")


def _material(lesson_id: int, user: auth.User) -> dict:
    response = http.call("learning", "GET", f"/internal/lessons/{lesson_id}/material", params={"user_id": user.id}, check=False)
    if response.status_code in (403, 404):
        raise HTTPException(response.status_code, response.json().get("detail", "Lesson not found"))
    response.raise_for_status()
    return response.json()


@app.get("/api/lessons/{lesson_id}/chat")
def get_chat(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    _material(lesson_id, user)
    with db.connect(DB) as conn:
        rows = db.all_(conn, "SELECT role, content, created_at, meta FROM lesson_chat WHERE lesson_id=? AND user_id=? ORDER BY id",
                       lesson_id, user.id)
    out = []
    for r in rows:
        meta = db.loads(r.pop("meta"), {})
        out.append({**r, "content": crypto.decrypt_text(r["content"]), "sources": meta.get("sources", []),
                    "covered": meta.get("covered"), "related": meta.get("related", []), "intent": meta.get("intent"),
                    "hooks": meta.get("hooks", []), "flags": meta.get("flags", []),
                    "proposed_actions": meta.get("proposed_actions", [])})
    return out


def _chat_inputs(lesson_id: int, user: auth.User) -> tuple[dict, list[dict], list[dict]]:
    """(lesson, the last 10 messages, sources) for a chat turn; access is checked by learning."""
    lesson = _material(lesson_id, user)
    with db.connect(DB) as conn:
        history = [{"role": r["role"], "content": crypto.decrypt_text(r["content"])} for r in db.all_(
            conn, "SELECT role, content FROM lesson_chat WHERE lesson_id=? AND user_id=? ORDER BY id DESC LIMIT 10",
            lesson_id, user.id)][::-1]
    return lesson, history, [{"lesson_id": lesson_id, "title": lesson["title"], "segments": lesson["segments"]}]


def _chat_result(lesson_id: int, user: auth.User, message: str, result: dict) -> dict:
    """Store the turn (both messages encrypted, the answer with what the pipeline did) and return the response."""
    reply, removed = result["reply"], result["citations_removed"]
    if removed:
        log.info("removed %s citation(s) not found in lesson %s", removed, lesson_id)
    meta = {"sources": result["sources"], "covered": result["covered"], "engine": result["engine"],
            "retrieved": len(result["retrieved"]), "seconds": result["seconds"], "graph_terms": result["graph_terms"],
            "related": result["related"], "intent": result["intent"], "hooks": result["hooks"],
            "flags": result["flags"], "unsupported": result["unsupported"],
            "proposed_actions": result["proposed_actions"], "metrics": result["metrics"]}
    with db.connect(DB, immediate=True) as conn:
        for role, content, extra in (("user", message, {}), ("assistant", reply, meta)):
            db.insert(conn, "INSERT INTO lesson_chat (lesson_id, user_id, role, content, created_at, meta) VALUES (?,?,?,?,?,?)",
                      lesson_id, user.id, role, crypto.encrypt_text(content), db.now(), json.dumps(extra))
    return {"reply": reply, "engine": result["engine"], "citations_removed": removed, "sources": result["sources"],
            "covered": result["covered"], "retrieved": result["retrieved"], "seconds": result["seconds"],
            "graph_terms": result["graph_terms"], "related": result["related"], "intent": result["intent"],
            "hooks": result["hooks"], "flags": result["flags"], "unsupported": result["unsupported"],
            "proposed_actions": result["proposed_actions"], "metrics": result["metrics"], "rerank": result["rerank"]}


@app.post("/api/lessons/{lesson_id}/chat")
def post_chat(lesson_id: int, body: ChatIn, user: auth.User = Depends(auth.require("chat:use"))):
    lesson, history, sources = _chat_inputs(lesson_id, user)
    # The lesson_chat hook pipeline (companion/hooks.py) also verifies every locator against the lesson.
    result = ai.answer_question(body.message, sources, history, retrieve=_retriever(sources), graph=lesson.get("graph"),
                                mode=body.mode, mastery=lesson.get("mastery"))
    return _chat_result(lesson_id, user, body.message, result)


KEEP_ALIVE_S = 5   # a comment line this often: it keeps proxies open and lets a closed page be noticed
POLL_S = 0.05      # how often the stream checks for the next event and for a closed connection


async def event_stream(events: queue.Queue, cancel: threading.Event, is_disconnected):
    """The SSE body: events from the worker as they come, a keep-alive comment when it's quiet, and the cancel
    event set the moment the browser goes away (Stop, or leaving the page), which stops the model. Checking
    is_disconnected() explicitly matters: the server doesn't promise to close a stream promptly on its own."""
    quiet = 0.0
    try:
        while True:
            try:
                item = events.get_nowait()
            except queue.Empty:
                if await is_disconnected():
                    return
                await asyncio.sleep(POLL_S)
                quiet += POLL_S
                if quiet >= KEEP_ALIVE_S:
                    quiet = 0.0
                    yield ": keep-alive\n\n"
                continue
            quiet = 0.0
            if item is None:
                return
            event, data = item
            if event != "done":          # the pipeline's own end; "final" follows from the worker
                yield _sse(event, data)
    finally:
        cancel.set()                     # finished, or the browser went away


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@app.post("/api/lessons/{lesson_id}/chat/stream")
def stream_chat(lesson_id: int, body: ChatIn, request: Request,
                user: auth.User = Depends(auth.require("chat:use"))):
    """The same chat turn as POST .../chat, as Server-Sent Events while it happens:

        status    {"stage": "retrieving" | "generating"}
        sources   the numbered passages the model is given
        token     {"text": piece} as the model writes (raw: still [S1] style citations)
        citations the sources the answer cites, once checked
        final     the whole response, as POST .../chat returns it (citations resolved, hooks, metrics)
        cancelled the learner stopped it: nothing is stored
        error     {"detail"}

    Closing the connection (the browser's AbortController, or leaving the page) stops the model: the stream's
    end sets the cancel event, which the Ollama stream checks between pieces and answers by closing its own
    connection, so Ollama stops generating."""
    lesson, history, sources = _chat_inputs(lesson_id, user)    # access errors stay ordinary HTTP errors
    events: queue.Queue = queue.Queue()
    cancel = threading.Event()

    def work():
        try:
            events.put(("status", {"stage": "retrieving"}))
            result = ai.answer_question(body.message, sources, history, retrieve=_retriever(sources),
                                        graph=lesson.get("graph"), mode=body.mode, mastery=lesson.get("mastery"),
                                        listeners=[lambda event, data: events.put((event, data))],
                                        stream=True, cancel=cancel)
            if cancel.is_set():
                raise ai.GenerationCancelled("stopped")
            events.put(("final", _chat_result(lesson_id, user, body.message, result)))
        except ai.GenerationCancelled:
            logs.event("chat.cancelled", "ok", None, lesson_id=lesson_id)
            events.put(("cancelled", {"detail": "Stopped. This answer wasn't saved."}))
        except Exception as exc:   # the stream must end with a reason, not a dropped connection
            log.exception("streamed chat failed")
            events.put(("error", {"detail": f"The answer failed: {type(exc).__name__}"}))
        finally:
            events.put(None)

    threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True).start()

    return StreamingResponse(event_stream(events, cancel, request.is_disconnected), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.delete("/api/lessons/{lesson_id}/chat")
def clear_chat(lesson_id: int, user: auth.User = Depends(auth.current_user)):
    _material(lesson_id, user)
    with db.connect(DB) as conn:
        conn.execute("DELETE FROM lesson_chat WHERE lesson_id=? AND user_id=?", (lesson_id, user.id))
    return {"ok": True}


# ================================================================ group chat

class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


def _members(group_id: int) -> list[dict]:
    response = http.call("users", "GET", f"/internal/groups/{group_id}/members", check=False)
    if response.status_code == 404:
        raise HTTPException(404, "Group not found")
    response.raise_for_status()
    return response.json()


def _require_member(group_id: int, user_id: int) -> list[dict]:
    members = _members(group_id)
    if user_id not in {m["id"] for m in members}:
        raise HTTPException(403, "Join the group first")
    return members


def _post_group(group_id: int, user_id: int | None, author: str, content: str, members: list[dict]) -> int:
    with db.connect(DB) as conn:
        mid = db.insert(conn, "INSERT INTO group_messages (group_id, user_id, author, content, created_at) VALUES (?,?,?,?,?)",
                        group_id, user_id, author, crypto.encrypt_text(content), db.now())
    hub.publish([m["id"] for m in members], {"type": "group_message", "group_id": group_id})
    return mid


@app.get("/api/groups/{group_id}/messages")
def group_messages(group_id: int, after: int = 0, user: auth.User = Depends(auth.current_user)):
    _require_member(group_id, user.id)
    with db.connect(DB) as conn:
        rows = db.all_(conn, "SELECT id, content, created_at, user_id, author FROM group_messages WHERE group_id=? AND id>? "
                             "ORDER BY id LIMIT 200", group_id, after)
    return [{**r, "content": crypto.decrypt_text(r["content"])} for r in rows]


@app.post("/api/groups/{group_id}/messages")
def post_group_message(group_id: int, body: MessageIn, user: auth.User = Depends(auth.require("message:send"))):
    """Messages starting with /ask are answered by the AI from the group's shared material."""
    members = _require_member(group_id, user.id)
    _post_group(group_id, user.id, user.name, body.content, members)
    question = body.content.strip()
    if question.lower().startswith("/ask"):
        question = question[4:].strip()
        sources = http.get_json("learning", f"/internal/groups/{group_id}/material")
        if not question:
            reply = "Ask me something after /ask, e.g. `/ask what is overfitting?`"
        elif not sources:
            reply = "Nobody has shared any material in this group yet — share a lesson and ask again."
        else:
            result = ai.answer_question(question, sources, [], retrieve=_retriever(sources))
            reply = result["reply"]   # locators already verified by the pipeline's verify_locators hook
            if result["sources"]:   # a group message is plain text: the sources go at the end
                reply += "\n\nSources: " + " · ".join(
                    f"{s['title']} {s['loc'] or s['span']}" if len(sources) > 1 else (s["loc"] or s["span"]) for s in result["sources"])
        _post_group(group_id, None, "AI Companion", reply, members)
    return {"ok": True}


class GroupPostIn(BaseModel):
    group_id: int
    user_id: int
    content: str


@app.post("/internal/group-messages", dependencies=[Depends(auth.require_service)])
def internal_group_message(body: GroupPostIn):
    members = _members(body.group_id)
    author = next((m["display_name"] for m in members if m["id"] == body.user_id), "someone")
    _post_group(body.group_id, body.user_id, author, body.content, members)
    return {"ok": True}


# ================================================================ private messages

def _connected(a: int, b: int) -> bool:
    return http.get_json("users", "/internal/connected", params={"a": a, "b": b})["connected"]


def _conversation(conn, a: int, b: int, create: bool = False) -> int | None:
    low, high = sorted((a, b))
    row = db.one(conn, "SELECT id FROM conversations WHERE user_low=? AND user_high=?", low, high)
    if row:
        return row["id"]
    if create:
        return db.insert(conn, "INSERT INTO conversations (user_low, user_high, created_at) VALUES (?,?,?)", low, high, db.now())
    return None


def send_direct(sender: int, recipient: int, body: str, attachment: dict | None = None) -> int:
    with db.connect(DB, immediate=True) as conn:
        conv = _conversation(conn, sender, recipient, create=True)
        mid = db.insert(conn, """INSERT INTO direct_messages (conversation_id, sender_id, body, created_at, attachment)
                                 VALUES (?,?,?,?,?)""", conv, sender, crypto.encrypt_text(body), db.now(),
                        crypto.encrypt_text(json.dumps(attachment)) if attachment else None)
    hub.publish([recipient], {"type": "dm", "from": sender})
    return mid


def _users(ids: set[int]) -> dict[int, dict]:
    if not ids:
        return {}
    return {u["id"]: u for u in http.get_json("users", "/internal/users", params={"ids": ",".join(map(str, ids))})}


@app.get("/api/messages")
def conversations(user: auth.User = Depends(auth.current_user)):
    """Private conversations, most recent first, with unread counts."""
    with db.connect(DB) as conn:
        rows = db.all_(conn, """
            SELECT c.id, CASE WHEN c.user_low = ? THEN c.user_high ELSE c.user_low END AS peer_id,
                   (SELECT body FROM direct_messages WHERE conversation_id = c.id ORDER BY id DESC LIMIT 1) AS last_body,
                   (SELECT attachment IS NOT NULL FROM direct_messages WHERE conversation_id = c.id ORDER BY id DESC LIMIT 1)
                       AS last_ref,
                   (SELECT MAX(created_at) FROM direct_messages WHERE conversation_id = c.id) AS last_at,
                   (SELECT COUNT(*) FROM direct_messages WHERE conversation_id = c.id AND sender_id != ? AND read_at IS NULL) AS unread
            FROM conversations c WHERE c.user_low = ? OR c.user_high = ? ORDER BY last_at DESC""",
                       user.id, user.id, user.id, user.id)
    people = _users({r["peer_id"] for r in rows})
    return [{"peer_id": r["peer_id"], "username": people.get(r["peer_id"], {}).get("username", "?"),
             "display_name": people.get(r["peer_id"], {}).get("display_name", "Unknown"),
             "last_body": crypto.decrypt_text(r["last_body"]) or ("📎 a lesson reference" if r["last_ref"] else ""),
             "last_at": r["last_at"], "unread": r["unread"]} for r in rows]


@app.get("/api/messages/unread")
def unread_count(user: auth.User = Depends(auth.current_user)):
    with db.connect(DB) as conn:
        n = db.one(conn, """SELECT COUNT(*) AS n FROM direct_messages m JOIN conversations c ON c.id = m.conversation_id
                            WHERE (c.user_low = ? OR c.user_high = ?) AND m.sender_id != ? AND m.read_at IS NULL""",
                   user.id, user.id, user.id)["n"]
    return {"messages": n}


class RefIn(BaseModel):
    lesson_id: int
    loc: str = Field(default="", max_length=20)          # 18:42, p. 14
    concept: str = Field(default="", max_length=200)


class DirectMessageIn(BaseModel):
    content: str = Field(default="", max_length=4000)
    ref: RefIn | None = None


def _reference(user_id: int, ref: RefIn, text: str = "") -> dict:
    """The reference as the learning service resolves it for the sender, who must be able to open the lesson."""
    response = http.call("learning", "GET", f"/internal/lessons/{ref.lesson_id}/reference", check=False,
                         params={"user_id": user_id, "loc": ref.loc, "concept": ref.concept, "text": text})
    if response.status_code in (403, 404, 422):
        raise HTTPException(response.status_code, response.json().get("detail", "Lesson not found"))
    response.raise_for_status()
    return response.json()


@app.get("/api/messages/reference")
def preview_reference(lesson_id: int, loc: str = "", concept: str = "", text: str = "", peer_id: int | None = None,
                      user: auth.User = Depends(auth.current_user)):
    """What a message would attach, so the composer can show it before sending, and whether the person
    it's going to can open that lesson."""
    ref = _reference(user.id, RefIn(lesson_id=lesson_id, loc=loc[:20], concept=concept[:200]), text[:4000])
    if peer_id is not None:
        ref["peer_can_open"] = lesson_id in _visible(peer_id, {lesson_id})
    return ref


def _visible(user_id: int, lesson_ids: set[int]) -> set[int]:
    if not lesson_ids:
        return set()
    try:
        return set(http.get_json("learning", "/internal/lessons/visible",
                                 params={"user_id": user_id, "ids": ",".join(map(str, lesson_ids))})["visible"])
    except Exception:          # learning is down: show the reference, just not as a link
        return set()


@app.get("/api/messages/{peer_id}")
def direct_thread(peer_id: int, after: int = 0, user: auth.User = Depends(auth.current_user)):
    peer = _users({peer_id}).get(peer_id)
    if not peer:
        raise HTTPException(404, "User not found")
    with db.connect(DB) as conn:
        conv = _conversation(conn, user.id, peer_id)
        rows = db.all_(conn, "SELECT id, sender_id, body, created_at, read_at, attachment FROM direct_messages "
                             "WHERE conversation_id=? AND id>? ORDER BY id LIMIT 500", conv, after) if conv else []
        if conv:
            conn.execute("UPDATE direct_messages SET read_at=? WHERE conversation_id=? AND sender_id=? AND read_at IS NULL",
                         (db.now(), conv, peer_id))
    messages = []
    for r in rows:
        ref = json.loads(crypto.decrypt_text(r.pop("attachment"))) if r["attachment"] else None
        messages.append({**r, "body": crypto.decrypt_text(r["body"]), "ref": ref})
    referenced = {m["ref"]["lesson_id"] for m in messages if m["ref"]}
    visible, peer_visible = _visible(user.id, referenced), _visible(peer_id, referenced)
    for m in messages:
        if m["ref"]:
            m["ref"]["available"] = m["ref"]["lesson_id"] in visible
            # A reference points at a lesson; it doesn't share it. The sender sees whether the other
            # person can open it yet, so they can share it from the message.
            m["ref"]["peer_can_open"] = m["ref"]["lesson_id"] in peer_visible
    return {"peer": {k: peer[k] for k in ("id", "username", "display_name")}, "can_send": _connected(user.id, peer_id),
            "messages": messages}


@app.post("/api/messages/{peer_id}")
def send_message(peer_id: int, body: DirectMessageIn, request: Request, user: auth.User = Depends(auth.require("message:send"))):
    if not body.content.strip() and not body.ref:
        raise HTTPException(422, "Write a message or attach a lesson reference")
    if not _connected(user.id, peer_id):
        raise HTTPException(403, "You can only message people you're connected with")
    ref = _reference(user.id, body.ref, body.content) if body.ref else None
    mid = send_direct(user.id, peer_id, body.content.strip(), ref)
    audit.record(DB, "message.direct", actor_id=user.id, actor=user.username, target_type="user", target_id=peer_id,
                 ip=client_ip(request), details={"message_id": mid, "lesson_id": ref["lesson_id"] if ref else None})
    # metadata only, never the content
    return {"id": mid}


class DirectIn(BaseModel):
    sender_id: int
    recipient_id: int
    body: str


@app.post("/internal/direct-messages", dependencies=[Depends(auth.require_service)])
def internal_direct(body: DirectIn):
    return {"id": send_direct(body.sender_id, body.recipient_id, body.body)}


# ================================================================ internal

internal = [Depends(auth.require_service)]


@app.post("/internal/lessons/{lesson_id}/delete", dependencies=internal)
def internal_delete_lesson(lesson_id: int):
    with db.connect(DB) as conn:
        conn.execute("DELETE FROM lesson_chat WHERE lesson_id=?", (lesson_id,))
    return {"ok": True}


@app.get("/internal/users/{user_id}/export", dependencies=internal)
def internal_export(user_id: int):
    """A learner's lecture chats, group messages and private conversations, decrypted."""
    with db.connect(DB) as conn:
        chats = db.all_(conn, "SELECT lesson_id, role, content, created_at FROM lesson_chat WHERE user_id=? ORDER BY id", user_id)
        groups = db.all_(conn, "SELECT group_id, content, created_at FROM group_messages WHERE user_id=? ORDER BY id", user_id)
        dms = db.all_(conn, """SELECT CASE WHEN c.user_low = ? THEN c.user_high ELSE c.user_low END AS peer_id,
                                      m.sender_id, m.body, m.attachment, m.created_at, m.read_at
                               FROM direct_messages m JOIN conversations c ON c.id = m.conversation_id
                               WHERE c.user_low = ? OR c.user_high = ? ORDER BY m.id""", user_id, user_id, user_id)
    for row in chats + groups:
        row["content"] = crypto.decrypt_text(row["content"])
    for m in dms:
        m["body"] = crypto.decrypt_text(m["body"])
        m["reference"] = json.loads(crypto.decrypt_text(m.pop("attachment"))) if m["attachment"] else None
        m["sent_by_me"] = m.pop("sender_id") == user_id
    return {"lecture_chats": chats, "group_messages": groups, "private_messages": dms}


@app.post("/internal/users/{user_id}/delete", dependencies=internal)
def internal_forget(user_id: int):
    """Erase what a learner wrote. Messages others sent them stay with those others."""
    with db.connect(DB) as conn:
        counts = {"lecture_chats": conn.execute("DELETE FROM lesson_chat WHERE user_id=?", (user_id,)).rowcount,
                  "group_messages": conn.execute("DELETE FROM group_messages WHERE user_id=?", (user_id,)).rowcount,
                  "private_messages": conn.execute("DELETE FROM direct_messages WHERE sender_id=?", (user_id,)).rowcount}
        conn.execute("""DELETE FROM conversations WHERE (user_low=? OR user_high=?)
                        AND NOT EXISTS (SELECT 1 FROM direct_messages m WHERE m.conversation_id = conversations.id)""",
                     (user_id, user_id))
    return counts


@app.get("/internal/activity", dependencies=internal)
def internal_activity(user_id: int, since: float):
    with db.connect(DB) as conn:
        rows = db.all_(conn, "SELECT created_at FROM lesson_chat WHERE user_id=? AND role='user' AND created_at>=?", user_id, since)
    return [r["created_at"] for r in rows]


@app.get("/internal/audit", dependencies=internal)
def internal_audit(limit: int = 100, action: str | None = None):
    return audit.entries(DB, limit=min(limit, 1000), action=action)


@app.get("/internal/audit/verify", dependencies=internal)
def internal_audit_verify():
    return audit.verify(DB)


@app.get("/internal/stats", dependencies=internal)
def internal_stats():
    with db.connect(DB) as conn:
        return {"direct_messages": db.one(conn, "SELECT COUNT(*) AS n FROM direct_messages")["n"],
                "group_messages": db.one(conn, "SELECT COUNT(*) AS n FROM group_messages")["n"],
                "websocket_users": sum(1 for s in hub.sockets.values() if s)}
