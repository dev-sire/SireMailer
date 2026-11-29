"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, fill, usePoll } from "../lib";

function Thumb({ html }) {
  return (
    <div className="relative h-56 overflow-hidden bg-slate-100">
      <div className="absolute inset-0 origin-top transition-transform duration-300 ease-out group-hover:scale-[1.04] motion-reduce:transition-none motion-reduce:group-hover:scale-100">
        <iframe title="Template thumbnail" sandbox="" tabIndex={-1} srcDoc={fill(html)}
          className="pointer-events-none absolute left-1/2 top-0 h-[560px] w-[640px] bg-white"
          style={{ transform: "translateX(-50%) scale(0.42)", transformOrigin: "top center" }} />
      </div>
    </div>
  );
}

export default function Templates() {
  const router = useRouter();
  const { data, reload } = usePoll(() => api("/templates"), 15000);
  const [err, setErr] = useState("");

  async function duplicate(t) {
    try { const r = await api(`/templates/${t.id}/duplicate`, { method: "POST" }); router.push(`/templates/${r.id}`); }
    catch (e) { setErr(e.message); }
  }

  async function remove(t) {
    if (!confirm(`Delete "${t.name}"?`)) return;
    setErr("");
    try { await api(`/templates/${t.id}`, { method: "DELETE" }); reload(); } catch (e) { setErr(e.message); }
  }

  const group = (title, list, note) => list?.length > 0 && (
    <section className="space-y-3">
      <div><h2 className="text-sm font-semibold">{title}</h2>{note && <p className="text-xs text-slate-500">{note}</p>}</div>
      <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-3">
        {list.map((t) => (
          <article key={t.id} className="group flex flex-col overflow-hidden rounded-lg bg-white shadow-sm ring-1 ring-transparent transition duration-200 ease-out hover:-translate-y-1 hover:shadow-xl hover:ring-slate-200 motion-reduce:transition-none motion-reduce:hover:translate-y-0">
            <Link href={`/templates/${t.id}`}><Thumb html={t.html} /></Link>
            <div className="flex flex-1 flex-col gap-1 p-4">
              <div className="flex items-center justify-between gap-2">
                <Link href={`/templates/${t.id}`} className="truncate font-medium hover:underline">{t.name}</Link>
                {t.is_default && <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">Built-in</span>}
              </div>
              <p className="line-clamp-2 text-sm text-slate-600">{t.description || "No description"}</p>
              <p className="text-xs text-slate-400">Used by {t.used_by} campaign{t.used_by === 1 ? "" : "s"}</p>
              <div className="mt-auto flex gap-4 pt-3 text-sm">
                <Link href={`/templates/${t.id}`} className="underline">{t.is_default ? "View" : "Edit"}</Link>
                <button onClick={() => duplicate(t)} className="underline">Duplicate</button>
                {!t.is_default && <button onClick={() => remove(t)} className="ml-auto text-red-700 underline">Delete</button>}
              </div>
            </div>
          </article>
        ))}
      </div>
    </section>
  );

  return (
    <main className="mx-auto max-w-6xl space-y-8">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Templates</h1>
          <p className="mt-1 text-sm text-slate-600">Write a mail once and use it in any campaign.</p>
        </div>
        <Link href="/templates/new" className="rounded-md bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-700">New template</Link>
      </div>
      {err && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">{err}</p>}
      {group("Your templates", data?.filter((t) => !t.is_default), "Includes templates imported from your earlier campaigns.")}
      {group("Built-in templates", data?.filter((t) => t.is_default), "Starting points. Duplicate one to customise it.")}
    </main>
  );
}