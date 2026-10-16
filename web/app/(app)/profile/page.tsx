"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { useMe, useSetMe } from "@/components/AppShell";
import { api } from "@/lib/api";
import { disconnect } from "@/lib/live";

// The learner's profile (PUT /api/me), downloading everything about them (GET /api/me/export) and deleting the
// account (DELETE /api/me, with the password).

export default function ProfilePage() {
  const me = useMe();
  const setMe = useSetMe();
  const router = useRouter();
  const [note, setNote] = useState("");
  const [deleteError, setDeleteError] = useState("");
  if (!me) return <p className="muted">Loading…</p>;

  const save = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>;
    const body = { ...f, interests: f.interests.split(",").map((t) => t.trim()).filter(Boolean).slice(0, 12) };
    try { await api("/api/me", { method: "PUT", json: body }); setMe({ ...me, ...body } as typeof me); setNote("Saved."); }
    catch (err) { setNote((err as Error).message); }
  };
  const remove = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!confirm("Delete your account and all your data? This can't be undone.")) return;
    const form = e.currentTarget;
    setDeleteError("");
    try {
      await api("/api/me", { method: "DELETE", json: { password: String(new FormData(form).get("password")) } });
      disconnect();
      router.replace("/login");
    } catch (err) {
      setDeleteError((err as Error).message);
      form.querySelector<HTMLInputElement>("input[name=password]")?.focus();
    }
  };
  const field = "grid gap-1 text-sm";

  return (
    <section className="max-w-xl space-y-4">
      <form onSubmit={save} className="card grid gap-3">
        <h1 className="text-xl font-semibold">Your profile</h1>
        <label className={field}>Display name<input name="display_name" className="input" defaultValue={me.display_name} required /></label>
        <p className="muted text-sm">Username <b>@{me.username}</b> · unique, and how people find you · organisation <b>{me.tenant?.name ?? "Independent learners"}</b></p>
        <label className={field}>About you<textarea name="bio" className="input" maxLength={300} defaultValue={me.bio ?? ""} placeholder="What are you studying? What would you like help with?" /></label>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className={field}>Institution<input name="institution" className="input" maxLength={120} defaultValue={me.institution ?? ""} /></label>
          <label className={field}>Course<input name="course" className="input" maxLength={120} defaultValue={me.course ?? ""} placeholder="e.g. MSc IT" /></label>
        </div>
        <label className={field}>Interests<input name="interests" className="input" defaultValue={(me.interests ?? []).join(", ")} placeholder="Comma-separated, e.g. networking, machine learning" /></label>
        <label className={field}>Who sees your profile
          <select name="profile_visibility" className="input" defaultValue={me.profile_visibility === "connections" ? "connections" : "everyone"}>
            <option value="everyone">Everyone signed in</option><option value="connections">Only my connections</option></select>
          <span className="muted">Your name and @username are always visible so people can find you.</span></label>
        <div><button className="btn btn-primary">Save</button></div>
        {note && <p role="status" className="muted text-sm">{note}</p>}
      </form>
      <div className="card">
        <h2 className="text-xl font-semibold">Your data</h2>
        <p className="muted mb-2 text-sm">Everything the Companion holds about you, and where it&apos;s processed, is listed on the <Link href="/privacy">privacy page</Link>.</p>
        <a className="btn" href="/api/me/export">⬇ Download all my data (JSON)</a>
        <details className="mt-4"><summary className="cursor-pointer text-sm">Delete my account</summary>
          <form onSubmit={remove} className="mt-2 grid gap-2">
            <p className="text-sm">This deletes your account and everything you own or wrote: your lessons (for everyone you shared them with), your progress, your
              messages and your groups. It can&apos;t be undone. Download your data first if you want a copy.</p>
            <label className={field}>Your password<input name="password" type="password" className="input" autoComplete="current-password" required
              aria-invalid={!!deleteError || undefined} aria-describedby={deleteError ? "delete-error" : undefined} /></label>
            {deleteError && <p id="delete-error" role="alert" className="rounded-lg bg-bad-bg px-3 py-2 text-sm text-bad">{deleteError}</p>}
            <div><button className="btn btn-danger">Delete my account for good</button></div>
          </form></details>
      </div>
    </section>
  );
}
