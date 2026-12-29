"use client";

import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, ArrowRight, Briefcase, CalendarRange, CalendarClock, Link2, Loader2, Lock, Phone, RefreshCw, Video } from "lucide-react";
import { Button } from "@/components/ui";
import { agoLabel, crmColor, daysFromToday, money, plural, shortDate, sum, whenLabel, type CrmActivityRow } from "@/lib/crm";
import { weekLines, type CrmMine, type MineFigures } from "@/lib/crmMe";
import type { useCrmMine } from "./useCrmMine";

type Crm = ReturnType<typeof useCrmMine>;

const H = "aura-eyebrow mb-3 flex items-center gap-2 text-foreground";
const ROW = "flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-1.5 py-2 text-left hover:bg-foreground/5";
const timeOf = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

function Icon({ kind }: { kind: CrmActivityRow["kind"] }) {
  const color = kind === "call" ? "var(--c-blue)" : "var(--c-green)";
  const I = kind === "call" ? Phone : Video;
  return (
    <span className="grid h-8 w-8 flex-none place-items-center rounded-[10px] border" style={{ background: `color-mix(in srgb, ${color} 35%, transparent)`, borderColor: `color-mix(in srgb, ${color} 70%, transparent)` }}>
      <I className="h-4 w-4" aria-hidden />
    </span>
  );
}

function SeeAll({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} className="mt-2 flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-xl border border-dashed border-border px-2 py-2 text-[12.5px] font-bold hover:bg-foreground/5">
      {children} <ArrowRight className="h-3.5 w-3.5" aria-hidden />
    </button>
  );
}

/** Above the four numbers: the live bar when the CRM is read, or the one message that explains why it is not. */
export function SalesCrmBar({ crm }: { crm: Crm }) {
  const { view, busy, refresh, connect, connecting } = crm;
  const connectButton = (label: string) => (
    <Button onClick={() => void connect()} disabled={connecting} className="cursor-pointer">
      {connecting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Link2 className="h-4 w-4" />}{label}
    </Button>
  );
  if (!view) {
    return <p className="flex items-center gap-2 text-sm font-medium text-text-muted" role="status"><Loader2 className="h-4 w-4 animate-spin" />Reading your Zoho CRM… this takes a few seconds.</p>;
  }
  if (view.state === "off") {
    return (
      <section className="aura-card flex flex-wrap items-center gap-4" aria-label="Connect Zoho CRM">
        <span className="grid h-12 w-12 flex-none place-items-center rounded-2xl border-2 border-outline bg-highlight text-on-highlight"><Briefcase className="h-6 w-6" aria-hidden /></span>
        <div className="min-w-0 flex-1">
          <h2 className="aura-title">Your numbers can fill in by themselves</h2>
          <p className="text-sm text-text-muted">Connect Zoho CRM and your calls, new leads, deals won and revenue are counted for you. Read-only, and only your own records.</p>
        </div>
        {connectButton("Connect Zoho CRM")}
      </section>
    );
  }
  if (view.state === "reconnect") {
    return (
      <section className="aura-card flex flex-wrap items-center gap-4" role="alert">
        <AlertTriangle className="h-5 w-5 flex-none text-amber-400" aria-hidden />
        <p className="min-w-0 flex-1 text-sm font-semibold">{view.message || "Your Zoho CRM needs to be connected again. Your numbers fill in as soon as you do."}</p>
        {connectButton("Reconnect")}
      </section>
    );
  }
  if (view.state === "error") {
    return (
      <section className="aura-card flex flex-wrap items-center gap-4" role="alert">
        <AlertTriangle className="h-5 w-5 flex-none text-amber-400" aria-hidden />
        <p className="min-w-0 flex-1 text-sm font-semibold">{view.message || "Your CRM could not be read just now."}</p>
        <Button variant="outline" onClick={refresh} disabled={busy} className="cursor-pointer"><RefreshCw className="h-4 w-4" />Try again</Button>
      </section>
    );
  }
  if (view.state !== "live") return null;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs font-bold text-text-muted">
      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/50 bg-emerald-500/10 px-2.5 py-0.5 text-emerald-400"><span className="aura-live-dot" aria-hidden />Live from your Zoho CRM</span>
      {view.read_at && <span>Updated {agoLabel(view.read_at)}</span>}
      <button type="button" onClick={refresh} disabled={busy} className="aura-btn aura-btn-quiet ml-auto">
        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />} Refresh
      </button>
    </div>
  );
}

function Today({ m, f, onOpen }: { m: CrmMine; f: MineFigures; onOpen: (k: string) => void }) {
  const counters = [
    { k: "plan", n: f.callsLeft.length, t: "calls still to make" },
    { k: "plan", n: f.meetingsLeft.length, t: "meetings left today" },
    { k: "closing", n: f.closing.length, t: "deals closing in 7 days" },
  ];
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 60000); // "in 20 min" keeps counting down
    return () => window.clearInterval(id);
  }, []);
  return (
    <section className="aura-card min-w-0" aria-label="Today">
      <h2 className={H}><CalendarClock className="h-4 w-4" aria-hidden />Today</h2>
      <div className="grid grid-cols-3 gap-2">
        {counters.map((c) => (
          <button key={c.t} type="button" onClick={() => onOpen(c.k)} className="min-w-0 cursor-pointer rounded-2xl border border-border bg-surface-light p-2.5 text-left hover:border-outline">
            <span className="block text-2xl font-extrabold leading-none">{c.n}</span>
            <span className="mt-1 block text-[11px] leading-tight text-text-muted">{c.t}</span>
          </button>
        ))}
      </div>
      {m.plan.length === 0 ? (
        <p className="mt-3 text-sm text-text-muted">No calls or meetings planned for today.</p>
      ) : (
        <ul className="mt-2">
          {m.plan.slice(0, 6).map((p, i) => {
            const mins = Math.round((new Date(p.when).getTime() - now) / 60000);
            const state = !p.future ? "Done" : mins > 0 && mins <= 60 ? `in ${mins} min` : timeOf(p.when);
            return (
              <li key={`${p.when}-${i}`} className={`flex items-center gap-2.5 py-2 ${i > 0 ? "border-t border-dashed border-border" : ""}`}>
                <Icon kind={p.kind} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-bold">{p.title || (p.kind === "call" ? "Call" : "Meeting")}</span>
                  <span className="block truncate text-xs text-text-muted">{[p.about, timeOf(p.when)].filter(Boolean).join(" · ")}</span>
                </span>
                <span className={`whitespace-nowrap text-xs ${p.future ? "font-bold text-amber-400" : "text-text-muted"}`}>{state}</span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function Attention({ f, onOpen }: { f: MineFigures; onOpen: (k: string) => void }) {
  const items = [
    f.late.length > 0 && { k: "late", dot: "bg-rose-400", t: `${plural(f.late.length, "deal")} past the closing date`, s: "Still open. Closing date has gone by", a: money(sum(f.late)) },
    f.stuck.length > 0 && { k: "stuck", dot: "bg-amber-400", t: `${plural(f.stuck.length, "deal")} with no change for 14+ days`, s: "Nothing has moved in the CRM", a: money(sum(f.stuck)) },
    f.quiet.length > 0 && { k: "quiet", dot: "bg-[var(--c-purple)]", t: `${plural(f.quiet.length, "lead")} with no activity for 7+ days`, s: "No call, mail or note logged", a: "" },
  ].filter(Boolean) as { k: string; dot: string; t: string; s: string; a: string }[];
  return (
    <section className="aura-card min-w-0" aria-label="Need attention">
      <h2 className={H}>Need attention{items.length > 0 && <span className="rounded-full border-2 border-outline bg-highlight px-2 text-xs font-extrabold normal-case tracking-normal text-on-highlight">{items.length}</span>}</h2>
      {items.length === 0 ? (
        <p className="text-sm text-text-muted">Nothing needs attention right now.</p>
      ) : (
        <>
          <ul>
            {items.map((x, i) => (
              <li key={x.k} className={i > 0 ? "border-t border-dashed border-border" : ""}>
                <button type="button" onClick={() => onOpen(x.k)} className={`${ROW} py-2.5 text-[13.5px] font-bold`}>
                  <span className={`h-2 w-2 flex-none rounded-full ${x.dot}`} aria-hidden />
                  <span className="min-w-0 flex-1">{x.t}<small className="block text-xs font-medium text-text-muted">{x.s}</small></span>
                  {x.a && <span className="whitespace-nowrap font-extrabold">{x.a}</span>}
                  <ArrowRight className="h-4 w-4 flex-shrink-0 text-text-muted" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[11px] text-text-muted">Tap a line to see the records. From there you can ask Let&apos;s Talk.</p>
        </>
      )}
    </section>
  );
}

function OpenDeals({ f, stageColors, onOpen }: { f: MineFigures; stageColors: Record<string, string>; onOpen: (k: string) => void }) {
  const top = [...f.open].sort((a, b) => b.amount - a.amount).slice(0, 5);
  return (
    <section className="aura-card min-w-0" aria-label="My open deals">
      <h2 className={H}><Briefcase className="h-4 w-4" aria-hidden />My open deals<span className="ml-auto text-[11px] font-medium normal-case tracking-normal text-text-muted">biggest first</span></h2>
      {top.length === 0 && <p className="text-sm text-text-muted">No open deals.</p>}
      <ul>
        {top.map((d, i) => {
          const days = daysFromToday(d.close);
          const tone = days === null ? "" : days < 0 ? "font-bold text-rose-400" : days <= 7 ? "font-bold text-amber-400" : "";
          const when = days === null ? "No closing date" : days < 0 ? `${-days}d past due` : days === 0 ? "Closes today" : `Closes ${shortDate(d.close)}`;
          const color = stageColors[d.stage] || crmColor(0);
          return (
            <li key={d.id || i} className={`grid grid-cols-[22px_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 py-2.5 first:pt-0 max-[560px]:grid-cols-[22px_minmax(0,1fr)] ${i > 0 ? "border-t border-dashed border-border" : ""}`}>
              <span className="grid h-[22px] w-[22px] place-items-center rounded-md border border-border bg-surface text-[11px] font-extrabold">{i + 1}</span>
              <span className="truncate font-extrabold">{d.company || d.name || "(no name)"}</span>
              <span className="text-right text-[15px] font-extrabold max-[560px]:col-start-2 max-[560px]:text-left">{money(d.amount)}</span>
              <span className="col-start-2 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-text-muted">
                <span className="rounded-full border px-2 py-px text-[11px] font-bold text-foreground" style={{ background: `color-mix(in srgb, ${color} 30%, transparent)`, borderColor: `color-mix(in srgb, ${color} 70%, transparent)` }}>{d.stage || "No stage"}</span>
                <span className="min-w-0 truncate">{d.company ? d.name : ""}</span>
              </span>
              <span className={`text-right text-[11.5px] text-text-muted max-[560px]:col-start-2 max-[560px]:text-left ${tone}`}>{when}</span>
            </li>
          );
        })}
      </ul>
      {f.open.length > 0 && <SeeAll onClick={() => onOpen("open")}>See all {plural(f.open.length, "open deal")}</SeeAll>}
    </section>
  );
}

function Pipeline({ f, onOpen }: { f: MineFigures; onOpen: (k: string) => void }) {
  const peak = Math.max(...f.stages.map((s) => sum(s.rows)), 1);
  return (
    <section className="aura-card min-w-0" aria-label="My pipeline by stage">
      <h2 className={H}>My pipeline</h2>
      {f.stages.length === 0 && <p className="text-sm text-text-muted">No open deals.</p>}
      <div className="space-y-1.5">
        {f.stages.map((s, i) => (
          <button key={s.name} type="button" onClick={() => onOpen(`stage:${s.name}`)} aria-label={`${s.name}: ${plural(s.rows.length, "deal")}, ${money(sum(s.rows))}. Show the list`} className="-mx-2 grid w-[calc(100%+16px)] cursor-pointer gap-1 rounded-xl px-2 py-1.5 text-left hover:bg-foreground/5">
            <span className="flex items-baseline gap-2.5 text-[13px]">
              <span className="min-w-0 flex-1 truncate font-bold">{s.name}</span>
              <span className="text-xs text-text-muted">{plural(s.rows.length, "deal")}</span>
              <span className="font-extrabold">{money(sum(s.rows))}</span>
            </span>
            <span className="aura-track"><span className="block h-full rounded-full" style={{ width: `${Math.max(3, (sum(s.rows) / peak) * 100)}%`, background: crmColor(i) }} /></span>
          </button>
        ))}
      </div>
      <p className="mt-3 flex justify-between gap-2.5 border-t border-dashed border-border pt-2.5 text-[12.5px] text-text-muted">
        <span>My open pipeline</span>
        <b className="text-foreground">{money(sum(f.open))} · {plural(f.open.length, "deal")}</b>
      </p>
    </section>
  );
}

function Leads({ f, onOpen }: { f: MineFigures; onOpen: (k: string) => void }) {
  const [tab, setTab] = useState<"new" | "quiet">("new");
  const list = tab === "new" ? f.newThisWeek : f.quiet;
  return (
    <section className="aura-card min-w-0" aria-label="My leads to contact">
      <h2 className={H}>My leads to contact</h2>
      <div className="mb-2 flex gap-2" role="tablist" aria-label="Which leads">
        {([["new", `New this week · ${f.newThisWeek.length}`], ["quiet", `Gone quiet · ${f.quiet.length}`]] as const).map(([id, text]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)}
            className={`cursor-pointer rounded-full border-2 px-3 py-0.5 text-xs font-bold ${tab === id ? "border-outline bg-highlight text-on-highlight" : "border-border"}`}>{text}</button>
        ))}
      </div>
      {list.length === 0 && <p className="py-2 text-sm text-text-muted">{tab === "new" ? "No new leads this week yet." : "No quiet leads. Nice."}</p>}
      <ul>
        {list.slice(0, 4).map((l, i) => {
          const n = daysFromToday(tab === "new" ? l.created : l.last_activity);
          const ago = n === null ? (tab === "quiet" ? "no activity logged" : "") : -n === 0 ? "today" : `${-n}d ago`;
          return (
            <li key={l.id || i} className={`flex items-center gap-2.5 py-2 ${i > 0 ? "border-t border-dashed border-border" : ""}`}>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-extrabold">{l.name || l.company || "(no name)"}</span>
                <span className="block truncate text-xs text-text-muted">{[l.company, l.source, l.status].filter(Boolean).join(" · ")}</span>
              </span>
              <span className="whitespace-nowrap text-xs text-text-muted">{ago}</span>
            </li>
          );
        })}
      </ul>
      {list.length > 0 && <SeeAll onClick={() => onOpen(tab === "new" ? "new" : "quiet")}>See all {plural(list.length, "lead")}</SeeAll>}
    </section>
  );
}

function Activity({ m, f, onOpen }: { m: CrmMine; f: MineFigures; onOpen: (k: string) => void }) {
  const recent = [...m.calls, ...m.meetings].sort((a, b) => b.when.localeCompare(a.when)).slice(0, 6);
  return (
    <section className="aura-card min-w-0" aria-label="My calls and meetings">
      <h2 className={H}>My calls &amp; meetings<span className="ml-auto text-[11px] font-medium normal-case tracking-normal text-text-muted">from your CRM</span></h2>
      {recent.length === 0 && <p className="text-sm text-text-muted">No calls or meetings in the CRM yet.</p>}
      <ul>
        {recent.map((a, i) => (
          <li key={`${a.when}-${i}`} className={`flex items-center gap-2.5 py-2 ${i > 0 ? "border-t border-dashed border-border" : ""}`}>
            <Icon kind={a.kind} />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm font-bold">{a.title || (a.kind === "call" ? "Call" : "Meeting")}</span>
              <span className="block truncate text-xs text-text-muted">{a.about}</span>
            </span>
            <span className="whitespace-nowrap text-xs text-text-muted">{whenLabel(a.when)}</span>
          </li>
        ))}
      </ul>
      {f.recent.length > 0 && <SeeAll onClick={() => onOpen("activity")}>See all calls &amp; meetings</SeeAll>}
    </section>
  );
}

/** Everything under the four numbers: my sales week, today, what needs attention, deals, pipeline, leads, calls and meetings. */
export function SalesCrmBody({ m, f, onOpen }: { m: CrmMine; f: MineFigures; onOpen: (k: string) => void }) {
  const stageColors = useMemo(() => Object.fromEntries(f.stages.map((s, i) => [s.name, crmColor(i)])), [f.stages]);
  if (!m.deals.length && !m.leads.length && !m.calls.length && !m.meetings.length && !m.plan.length) {
    return (
      <section className="aura-card text-center" aria-label="Nothing in the CRM yet">
        <h2 className="aura-title">Your CRM is connected, but there is nothing of yours in it yet</h2>
        <p className="mt-1 text-sm text-text-muted">As soon as you log a call, add a lead or create a deal in Zoho CRM, your numbers and lists show up here.</p>
      </section>
    );
  }
  const lines = weekLines(m, f);
  return (
    <>
      {(m.partial.length > 0 || m.unreadable.length > 0) && (
        <p role="status" className="rounded-xl border border-border bg-surface-light px-3.5 py-2 text-[12.5px] text-text-muted">
          {m.partial.length > 0 && <>Totals cover the newest records Zoho returned ({m.partial.join(", ")}). </>}
          {m.unreadable.length > 0 && <>Could not be read just now: {m.unreadable.join(", ")}. Those are hidden, not zero.</>}
        </p>
      )}
      <section className="aura-card aura-card-tint space-y-2" style={{ background: "color-mix(in srgb, var(--c-green) 40%, var(--surface))" }} aria-label="My sales week">
        <h2 className="aura-eyebrow flex items-center gap-2 text-foreground"><CalendarRange className="h-4 w-4" aria-hidden />My sales week</h2>
        <ul className="space-y-1 text-base font-extrabold leading-snug text-foreground">{lines.map((l) => <li key={l}>{l}</li>)}</ul>
      </section>
      <div className="grid gap-5 lg:grid-cols-2"><Today m={m} f={f} onOpen={onOpen} /><Attention f={f} onOpen={onOpen} /></div>
      <div className="grid gap-5 lg:grid-cols-2"><OpenDeals f={f} stageColors={stageColors} onOpen={onOpen} /><Pipeline f={f} onOpen={onOpen} /></div>
      <div className="grid gap-5 lg:grid-cols-2"><Leads f={f} onOpen={onOpen} /><Activity m={m} f={f} onOpen={onOpen} /></div>
      <p className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[11.5px] text-text-muted">
        <span className="inline-flex items-center gap-1"><Lock className="h-3 w-3" aria-hidden />Read-only: YesBoss only reads your Zoho CRM and never changes it.</span>
        <span>Shows only your own deals, leads and calls.</span>
        <span>Amounts in ₹ as saved in your CRM.</span>
      </p>
    </>
  );
}
