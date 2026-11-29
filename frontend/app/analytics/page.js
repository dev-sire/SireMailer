"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmt, card, usePoll, Badge, Progress } from "../lib";

const tz = () => -new Date().getTimezoneOffset();
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "-");
const pct = (n) => (n == null ? "-" : `${n}%`);

// Hover/focus tooltip with a small arrow. Replaces the slow, unstyled browser title tooltip.
function Tip({ children, tip, className = "", align = "center", onChange }) {
  const [on, setOn] = useState(false);
  const toggle = (v) => { setOn(v); onChange?.(v); };
  const pos = align === "left" ? "left-0" : align === "right" ? "right-0" : "left-1/2 -translate-x-1/2";
  return (
    <div tabIndex={0} className={`relative outline-none ${className}`}
      onMouseEnter={() => toggle(true)} onMouseLeave={() => toggle(false)} onFocus={() => toggle(true)} onBlur={() => toggle(false)}>
      {children}
      <span aria-hidden className={`pointer-events-none absolute bottom-full left-1/2 z-20 mb-[3px] h-2 w-2 -translate-x-1/2 rotate-45 bg-slate-900 transition duration-150 ${on ? "opacity-100" : "opacity-0"}`} />
      <div role="tooltip" className={`pointer-events-none absolute bottom-full z-20 mb-2 w-max max-w-[230px] rounded-md bg-slate-900 px-3 py-2 text-xs leading-5 text-white shadow-lg transition duration-150 ${pos} ${on ? "translate-y-0 opacity-100" : "translate-y-1 opacity-0"}`}>
        {tip}
      </div>
    </div>
  );
}

function DailyChart({ daily, limit }) {
  const [active, setActive] = useState(null);
  const max = Math.max(1, ...daily.map((d) => d.count));
  const total = daily.reduce((n, d) => n + d.count, 0);
  const last = daily.length - 1;
  return (
    <div className="flex gap-1.5" role="group" aria-label="Mails sent per day">
      {daily.map((d, i) => {
        const label = new Date(`${d.date}T00:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
        return (
          <Tip key={d.date} align={i < 2 ? "left" : i > last - 2 ? "right" : "center"}
            onChange={(v) => setActive(v ? i : null)}
            className={`flex flex-1 flex-col items-center rounded-md px-0.5 transition-colors focus-visible:ring-2 focus-visible:ring-slate-400 ${active === i ? "bg-slate-100" : ""}`}
            tip={
              <>
                <div className="text-slate-300">{label}</div>
                <div><span className="text-base font-semibold tabular-nums">{d.count}</span> mail{d.count === 1 ? "" : "s"} sent</div>
                {total > 0 && <div className="text-slate-300">{Math.round((d.count / total) * 100)}% of the 14-day total</div>}
                {limit > 0 && <div className="text-slate-300">{Math.round((d.count / limit) * 100)}% of the daily limit</div>}
                {d.count > 0 && d.count === max && <div className="mt-1 inline-block rounded bg-amber-400 px-1.5 text-[10px] font-semibold text-slate-900">Busiest day</div>}
              </>
            }>
            <span className="h-4 text-[10px] tabular-nums text-slate-500">{d.count || ""}</span>
            <div className="flex h-36 w-full items-end">
              <div className={`w-full rounded-t bg-slate-900 transition-opacity duration-150 ${active != null && active !== i ? "opacity-30" : ""}`}
                style={{ height: `${(d.count / max) * 100}%`, minHeight: d.count ? 2 : 0 }} />
            </div>
            <span className="mt-1 text-[10px] text-slate-400">{d.date.slice(5)}</span>
          </Tip>
        );
      })}
    </div>
  );
}

export default function Analytics() {
  const { data, error } = usePoll(() => api(`/analytics?days=14&tz=${tz()}`), 10000);
  const [pickId, setPickId] = useState(null);
  const s = data?.find((a) => a.id === pickId) || data?.[0];

  const stats = s && [
    ["Mails sent", s.sent], ["Failed", s.failed], ["Waiting to send", s.pending],
    ["Success rate", pct(s.success_rate)], ["Campaigns", s.campaigns.length],
  ];
  const quota = s ? Math.min(100, (s.sent_24h / s.daily_limit) * 100) : 0;
  const busiest = s && s.daily.reduce((m, d) => (d.count > m.count ? d : m), { count: 0 });

  return (
    <main className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Analytics</h1>
        <p className="mt-1 text-sm text-slate-600">How each sender is performing, and how each of its campaigns went.</p>
      </div>
      {error && <p className="rounded-md bg-red-50 p-3 text-sm text-red-800">Cannot reach the backend: {error}</p>}
      {data?.length === 0 && <p className="rounded-md bg-white p-6 text-sm text-slate-600 shadow-sm">No senders yet. <Link href="/senders" className="underline">Add one</Link> to see analytics.</p>}

      {data?.length > 1 && (
        <div className="flex flex-wrap gap-2">
          {data.map((a) => (
            <button key={a.id} onClick={() => setPickId(a.id)}
              className={`rounded-full px-4 py-1.5 text-sm ${a.id === s.id ? "bg-slate-900 text-white" : "bg-white text-slate-700 shadow-sm hover:bg-slate-50"}`}>
              {a.email}
            </button>
          ))}
        </div>
      )}

      {s && (
        <>
          <section className={card}>
            <p className="text-sm font-medium">{s.email}{s.sender_name ? <span className="font-normal text-slate-500"> · {s.sender_name}</span> : null}</p>
            <dl className="mt-4 grid grid-cols-2 divide-x divide-slate-100 text-center sm:grid-cols-5">
              {stats.map(([label, v]) => (
                <div key={label} className="px-2 py-1"><dd className="text-2xl font-semibold tabular-nums">{v}</dd><dt className="text-xs text-slate-500">{label}</dt></div>
              ))}
            </dl>
          </section>

          <div className="grid gap-6 lg:grid-cols-[2fr_1fr]">
            <section className={card}>
              <div className="mb-4 flex items-baseline justify-between">
                <h2 className="text-sm font-semibold">Mails sent per day</h2>
                <span className="text-xs text-slate-500">Last 14 days{busiest.count ? `, busiest ${busiest.date.slice(5)} (${busiest.count})` : ""}</span>
              </div>
              <DailyChart daily={s.daily} limit={s.daily_limit} />
            </section>

            <section className={card}>
              <h2 className="text-sm font-semibold">Daily limit</h2>
              <p className="mt-3 text-3xl font-semibold tabular-nums">{s.sent_24h}<span className="text-base font-normal text-slate-500"> / {s.daily_limit}</span></p>
              <Tip className="mt-3 rounded-full" tip={<><div className="font-semibold tabular-nums">{Math.round(quota)}% of the limit used</div><div className="text-slate-300">{s.sent_24h} sent, {Math.max(0, s.daily_limit - s.sent_24h)} left in this 24-hour window</div></>}>
                <div className="h-2 overflow-hidden rounded-full bg-slate-200">
                  <div className={`h-full ${quota >= 100 ? "bg-red-500" : quota >= 80 ? "bg-amber-500" : "bg-emerald-600"}`} style={{ width: `${quota}%` }} />
                </div>
              </Tip>
              <p className="mt-2 text-xs text-slate-500">Sent in the last 24 hours. {s.sent_24h >= s.daily_limit ? "The limit is reached, so sending pauses until older mails drop out of the window." : `${s.daily_limit - s.sent_24h} more can go out now.`}</p>
            </section>
          </div>

          <section className="overflow-hidden rounded-lg bg-white shadow-sm">
            <h2 className="p-5 pb-3 text-sm font-semibold">Campaigns from this sender</h2>
            {s.campaigns.length === 0 && <p className="px-5 pb-5 text-sm text-slate-500">No campaigns yet.</p>}
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] text-left text-sm">
                <thead className="border-y border-slate-100 bg-slate-50 text-xs text-slate-500">
                  <tr>{["Campaign", "Status", "Progress", "Sent", "Failed", "Success", "Time spent", "Per mail", "Last sent"].map((h) => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}</tr>
                </thead>
                <tbody className="divide-y divide-slate-100 tabular-nums">
                  {s.campaigns.map((c) => (
                    <tr key={c.id} className="hover:bg-slate-50">
                      <td className="px-4 py-3 font-sans font-medium"><Link href={`/campaigns/${c.id}`} className="hover:underline">{c.name}</Link></td>
                      <td className="px-4 py-3"><Badge status={c.status} /></td>
                      <td className="w-40 px-4 py-3"><Progress c={c} /><span className="mt-1 block text-xs text-slate-500">{c.sent + c.failed} of {c.total}</span></td>
                      <td className="px-4 py-3">{c.sent}</td>
                      <td className="px-4 py-3">{c.failed}</td>
                      <td className="px-4 py-3">{pct(c.success_rate)}</td>
                      <td className="px-4 py-3">{c.active_seconds ? fmt(c.active_seconds) : "-"}</td>
                      <td className="px-4 py-3">{c.avg_seconds ? `${c.avg_seconds}s` : "-"}</td>
                      <td className="px-4 py-3">{day(c.last_sent)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </main>
  );
}