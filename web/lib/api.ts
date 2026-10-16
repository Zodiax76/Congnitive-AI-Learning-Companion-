// The browser's side of the Companion's REST API. Requests go to /api on the same origin (the gateway), with the
// session cookies; an expired access token is renewed once and the request retried, as in the classic interface.
// When that fails too, the session is over: the live socket closes and the browser goes to the sign-in page.

import { disconnect } from "@/lib/live";

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

let refreshing: Promise<boolean> | null = null;

export async function refreshSession(): Promise<boolean> {
  // concurrent callers share one refresh
  refreshing ??= fetch("/api/auth/refresh", { method: "POST", credentials: "same-origin" })
    .then((r) => r.ok)
    .catch(() => false)
    .finally(() => setTimeout(() => (refreshing = null), 0));
  return refreshing;
}

function signedOut(): never {
  disconnect();
  const here = location.pathname.replace(/^\/app(?=\/|$)/, "") || "/";
  // a full load on purpose: no page state from the ended session survives (lib/ has no router to push with)
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  location.assign(`/app/login?next=${encodeURIComponent(here + location.search)}`);
  throw new ApiError("Please sign in", 401);
}

function detail(data: unknown, status: number): string {
  const d = (data as { detail?: unknown } | null)?.detail;
  if (Array.isArray(d)) return d.map((e) => `${e.loc?.slice(-1)[0]}: ${e.msg}`).join("; ");
  return typeof d === "string" ? d : `Request failed (${status})`;
}

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}, retried = false): Promise<T> {
  const { json, ...rest } = init;
  const options: RequestInit = { credentials: "same-origin", ...rest };
  if (json !== undefined) {
    options.method ??= "POST";
    options.headers = { "Content-Type": "application/json", ...(rest.headers || {}) };
    options.body = JSON.stringify(json);
  }
  const res = await fetch(path, options);
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    if (!retried && (await refreshSession())) return api<T>(path, init, true);
    signedOut();
  }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new ApiError(detail(data, res.status), res.status);
  return data as T;
}

/** Server-Sent Events over POST (EventSource can only GET). Aborting `signal` closes the connection, which stops
 *  the model on the server. */
export async function streamApi(path: string, json: unknown, onEvent: (name: string, data: Record<string, unknown>) => void,
                                signal?: AbortSignal, retried = false): Promise<void> {
  const res = await fetch(path, {
    method: "POST", credentials: "same-origin", signal,
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" }, body: JSON.stringify(json),
  });
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    if (!retried && (await refreshSession())) return streamApi(path, json, onEvent, signal, true);
    signedOut();
  }
  if (!res.ok || !res.body) {
    const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
    throw new ApiError(detail(data, res.status), res.status);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut: number;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      let name = "message", data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (data) onEvent(name, JSON.parse(data));   // keep-alive comments carry no data
    }
  }
}
