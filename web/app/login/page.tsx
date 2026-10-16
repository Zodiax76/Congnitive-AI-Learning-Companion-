"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState, type FormEvent } from "react";

import { api } from "@/lib/api";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    try {
      const body: Record<string, string> = { username: String(form.get("username")), password: String(form.get("password")) };
      if (mode === "register") body.display_name = String(form.get("display_name") || body.username);
      const org = String(form.get("org_code") ?? "").trim();
      if (mode === "register" && org) body.org_code = org;   // joins that organisation; without one, an independent learner
      await api(`/api/auth/${mode}`, { json: body });
      const next = params.get("next");
      router.replace(next && next.startsWith("/") && !next.startsWith("//") ? next : "/library");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card w-full max-w-sm">
      <h1 className="mb-1 text-xl font-semibold">🧠 Cognitive Companion</h1>
      <p className="muted mb-4 text-sm">A private learning platform: your lectures are analysed on this computer.</p>
      <div role="tablist" className="mb-4 flex gap-1 rounded-lg bg-surface-2 p-1 text-sm">
        {(["login", "register"] as const).map((m) => (
          <button key={m} role="tab" aria-selected={mode === m} onClick={() => setMode(m)}
                  className={`flex-1 rounded-md px-3 py-1.5 ${mode === m ? "bg-surface font-medium text-text shadow-card" : "text-muted"}`}>
            {m === "login" ? "Sign in" : "Create account"}
          </button>
        ))}
      </div>
      <form onSubmit={submit} className="space-y-3">
        <label className="block text-sm">Username
          <input name="username" className="input mt-1" autoComplete="username" required minLength={3} />
        </label>
        {mode === "register" && (
          <label className="block text-sm">Display name
            <input name="display_name" className="input mt-1" autoComplete="name" />
          </label>
        )}
        {mode === "register" && (
          <label className="block text-sm">Organisation code <span className="muted">(optional)</span>
            <input name="org_code" className="input mt-1" autoComplete="off" maxLength={64} placeholder="From your university, e.g. 4F2A-91C0-7B3E"
                   aria-describedby="org-hint" />
            <span id="org-hint" className="muted block text-xs">Without one you join as an independent learner.</span>
          </label>
        )}
        <label className="block text-sm">Password
          <input name="password" type="password" className="input mt-1" required minLength={mode === "login" ? 1 : 8}
                 autoComplete={mode === "login" ? "current-password" : "new-password"} />
        </label>
        {error && <p role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-sm text-bad">{error}</p>}
        <button className="btn btn-primary w-full justify-center" disabled={busy}>
          {busy ? "…" : mode === "login" ? "Sign in" : "Create account"}
        </button>
      </form>
    </div>
  );
}

export default function LoginPage() {
  return (
    <main className="grid flex-1 place-items-center px-4 py-10">
      <Suspense><LoginForm /></Suspense>
    </main>
  );
}
