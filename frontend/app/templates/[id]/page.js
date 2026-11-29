"use client";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, input, patch, post, card, Fld, Preview } from "../../lib";

const BLANK = {
  name: "", description: "", subject: "",
  html: `<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto;line-height:1.6">
  <h2>Hi {{first_name}},</h2>
  <p>Write your message here.</p>
</div>`,
};
const pickT = (t) => ({ name: t.name, description: t.description, subject: t.subject, html: t.html });

export default function TemplatePage() {
  const { id } = useParams();
  const router = useRouter();
  const isNew = id === "new";
  const [t, setT] = useState(null);
  const [f, setF] = useState(isNew ? BLANK : null);
  const [note, setNote] = useState({ ok: "", err: "" });
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF((s) => ({ ...s, [k]: e.target.value }));

  useEffect(() => {
    if (isNew) return;
    api(`/templates/${id}`).then((d) => { setT(d); setF(pickT(d)); }).catch((e) => setNote({ ok: "", err: e.message }));
  }, [id, isNew]);

  async function save() {
    setBusy(true); setNote({ ok: "", err: "" });
    try {
      if (isNew) { const r = await api("/templates", post(f)); router.replace(`/templates/${r.id}`); return; }
      await api(`/templates/${id}`, patch(f));
      const d = await api(`/templates/${id}`);
      setT(d); setNote({ ok: "Template saved.", err: "" });
    } catch (e) { setNote({ ok: "", err: e.message }); }
    setBusy(false);
  }

  async function duplicate() {
    try { const r = await api(`/templates/${id}/duplicate`, { method: "POST" }); router.push(`/templates/${r.id}`); }
    catch (e) { setNote({ ok: "", err: e.message }); }
  }

  async function remove() {
    if (!confirm("Delete this template?")) return;
    try { await api(`/templates/${id}`, { method: "DELETE" }); router.push("/templates"); } catch (e) { setNote({ ok: "", err: e.message }); }
  }

  if (!f) return note.err ? <p className="rounded-md bg-red-50 p-3 text-sm text-red-800">{note.err}</p> : null;

  const locked = !!t?.is_default;
  const dirty = isNew || JSON.stringify(f) !== JSON.stringify(pickT(t));

  return (
    <main className="mx-auto max-w-[1600px] space-y-6">
      <Link href="/templates" className="text-sm text-slate-600 underline">Templates</Link>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">{isNew ? "New template" : t.name}</h1>
        <div className="flex items-center gap-3">
          {!isNew && <button onClick={duplicate} className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-semibold hover:bg-slate-50">Duplicate</button>}
          {!isNew && !locked && <button onClick={remove} className="text-sm text-red-700 underline">Delete</button>}
          {!locked && <button disabled={busy || !dirty} onClick={save} className="rounded-md bg-slate-900 px-5 py-2 text-sm font-semibold text-white hover:bg-slate-700 disabled:opacity-50">{isNew ? "Create template" : "Save changes"}</button>}
        </div>
      </div>

      {locked && <p className="rounded-md bg-blue-50 p-3 text-sm text-blue-900">This is a built-in template, so it can't be edited. Duplicate it to make your own version.</p>}
      {!isNew && t.used_by > 0 && !locked && <p className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">Used by {t.used_by} campaign{t.used_by === 1 ? "" : "s"}. Saved changes apply to mails not yet sent.</p>}
      {note.err && <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">{note.err}</p>}
      {note.ok && <p className="rounded-md bg-emerald-50 p-3 text-sm text-emerald-900">{note.ok}</p>}

      <div className="grid gap-6 xl:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <fieldset disabled={locked} className="m-0 min-w-0 space-y-6 border-0 p-0">
          <section className={`grid gap-4 ${card}`}>
            <Fld label="Name"><input className={input} value={f.name} onChange={set("name")} placeholder="Event reminder" /></Fld>
            <Fld label="Description (optional)"><input className={input} value={f.description} onChange={set("description")} placeholder="When to use this template" /></Fld>
            <Fld label="Suggested subject (optional)" hint="Pre-fills the subject when a campaign picks this template. Variables work here.">
              <input className={input} value={f.subject} onChange={set("subject")} />
            </Fld>
          </section>
          <section className={`space-y-3 ${card}`}>
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">HTML</h2>
              {!locked && (
                <label className="cursor-pointer text-sm underline">
                  Load .html file
                  <input type="file" accept=".html,.htm" className="hidden" onChange={(e) => e.target.files[0]?.text().then((h) => setF((s) => ({ ...s, html: h })))} />
                </label>
              )}
            </div>
            <textarea rows={22} spellCheck={false} className={`${input} font-mono text-xs`} value={f.html} onChange={set("html")} />
            <p className="text-xs text-slate-500">Variables: {"{{name}}"}, {"{{first_name}}"}, {"{{email}}"}. The preview updates as you type.</p>
          </section>
        </fieldset>
        <Preview template={f.html} subject={f.subject} className="h-[75vh] xl:sticky xl:top-6 xl:h-[calc(100vh-3rem)]" />
      </div>
    </main>
  );
}