import { useEffect, useRef, useSyncExternalStore } from "react";

import { refreshSession } from "@/lib/api";

// Live updates over the gateway's WebSocket (/ws): new messages, connection requests, group messages. One socket
// for the whole app, opened by the first listener and reconnected with back-off, as in the classic interface.

export type LiveEvent = { type: string; from?: number; group_id?: number };
type Listener = (e: LiveEvent) => void;

const listeners = new Set<Listener>();
const watchers = new Set<() => void>();
let ws: WebSocket | null = null;
let open = false;
let stopped = false;
let retry = 1000;

function setOpen(v: boolean) { open = v; watchers.forEach((fn) => fn()); }

function connect() {
  if (ws || stopped || !listeners.size) return;
  const sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws = sock;
  let ping: ReturnType<typeof setInterval>;
  sock.onopen = () => { retry = 1000; setOpen(true); ping = setInterval(() => sock.readyState === 1 && sock.send("ping"), 25000); };
  sock.onmessage = (m) => {
    if (ws !== sock) return;   // dropped by disconnect(), still closing
    let event: LiveEvent;
    try { event = JSON.parse(m.data); } catch { return; }
    listeners.forEach((fn) => fn(event));
  };
  sock.onclose = async (e) => {
    clearInterval(ping);
    if (ws !== sock) return;   // disconnect() dropped it: a stale close mustn't clear or replace a newer socket
    ws = null;
    setOpen(false);
    if (!listeners.size) return;
    if (e.code === 4401) await refreshSession();   // the token expired while connected
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 30000);
  };
}

/** Closes the socket (signing out, deleting the account) and stops reconnecting until a listener mounts again. */
export function disconnect() {
  const sock = ws;
  ws = null;
  stopped = true;
  retry = 1000;
  setOpen(false);
  sock?.close();
}

/** Whether the live socket is connected, for the header's dot. */
export function useLiveConnected() {
  return useSyncExternalStore((fn) => { watchers.add(fn); return () => { watchers.delete(fn); }; }, () => open, () => false);
}

/** Calls fn for each live event while the component is mounted. */
export function useLive(fn: Listener) {
  const ref = useRef(fn);
  useEffect(() => { ref.current = fn; });
  useEffect(() => {
    const l: Listener = (e) => ref.current(e);
    listeners.add(l);
    stopped = false;
    connect();
    return () => { listeners.delete(l); };
  }, []);
}
