import { useEffect, useRef } from "react";

import { refreshSession } from "@/lib/api";

// Live updates over the gateway's WebSocket (/ws): new messages, connection requests, group messages. One socket
// for the whole app, opened by the first listener and reconnected with back-off, as in the classic interface.

export type LiveEvent = { type: string; from?: number; group_id?: number };
type Listener = (e: LiveEvent) => void;

const listeners = new Set<Listener>();
let ws: WebSocket | null = null;
let retry = 1000;

function connect() {
  if (ws || !listeners.size) return;
  const sock = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws = sock;
  let ping: ReturnType<typeof setInterval>;
  sock.onopen = () => { retry = 1000; ping = setInterval(() => sock.readyState === 1 && sock.send("ping"), 25000); };
  sock.onmessage = (m) => {
    let event: LiveEvent;
    try { event = JSON.parse(m.data); } catch { return; }
    listeners.forEach((fn) => fn(event));
  };
  sock.onclose = async (e) => {
    clearInterval(ping);
    ws = null;
    if (!listeners.size) return;
    if (e.code === 4401) await refreshSession();   // the token expired while connected
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 30000);
  };
}

/** Calls fn for each live event while the component is mounted. */
export function useLive(fn: Listener) {
  const ref = useRef(fn);
  useEffect(() => { ref.current = fn; });
  useEffect(() => {
    const l: Listener = (e) => ref.current(e);
    listeners.add(l);
    connect();
    return () => { listeners.delete(l); };
  }, []);
}
