"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowRight, Briefcase, CalendarClock, CheckCircle2, Link2, Loader2, Lock, Percent, Phone, RefreshCw, UserPlus, Video, XCircle } from "lucide-react";
import CollapsibleSection from "@/components/owners/CollapsibleSection";
import CrmRecords from "@/components/owners/CrmRecords";
import { Button } from "@/components/ui";
import { formatExact } from "@/lib/money";
import {
  CRM_CURRENCY,
  agoLabel,
  crmColor,
  crmFigures,
  crmListFor,
  daysFromToday,
  money,
  plural,
  shortDate,
  sum,
  whenLabel,
  type CrmData,
  type CrmFigures,
  type CrmView,
} from "@/lib/crm";
import { getAuthHeaders } from "@/lib/utils";
import { useZohoStore } from "@/stores/zohoStore";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

const CARD = "min-w-0 rounded-2xl border border-border bg-surface-light p-3.5";
const H3 = "mb-3 flex items-baseline gap-2 text-sm font-extrabold";
const UP = "text-[10px] uppercase tracking-wider text-text-muted leading-tight";
const exact = (n: number) => formatExact(n, CRM_CURRENCY);

function Tile({ kind, icon: Icon, color, label, value, sub, tone, tip, onOpen }: {
  kind: string; icon: React.ElementType; color: string; label: string; value: string; sub: string; tone?: "good" | "bad"; tip?: string; onOpen: (kind: string) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onOpen(kind)}
      title={tip}
      aria-label={`${label}: ${value}, ${sub}. Show the list`}
      className="group relative block w-full min-w-0 cursor-pointer rounded-2xl border border-border bg-surface-light p-3 text-left transition-transform hover:-translate-y-0.5 hover:border-outline focus-visible:outline-2 focus-visible:outline-highlight"
    >
      <span className="flex min-h-8 items-center gap-2">
        <span className="grid h-6 w-6 flex-none place-items-center rounded-lg text-black" style={{ background: color }}><Icon className="h-3.5 w-3.5" aria-hidden /></span>
        <span className={UP}>{label}</span>
      </span>
      <span className="mt-2 block text-2xl font-extrabold leading-tight tracking-tight">{value}</span>
      <span className={`mt-0.5 block truncate text-[11.5px] ${tone === "good" ? "font-bold text-emerald-400" : tone === "bad" ? "font-bold text-rose-400" : "text-text-muted"}`}>{sub}</span>
      <ArrowRight className="absolute right-2.5 top-3 h-3.5 w-3.5 text-text-muted opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" aria-hidden />
    </button>
  );
}

function Track({ pct, color }: { pct: number; color: string }) {
  return (
    <span className="block h-2.5 overflow-hidden rounded-full bg-foreground/10">
      <span className="block h-full rounded-full" style={{ width: `${Math.max(3, pct)}%`, background: color }} />
    </span>
  );
}

function Tiles({ f, leads, onOpen }: { f: CrmFigures; leads: number; onOpen: (k: string) => void }) {
  return (
    <div className="grid grid-cols-2 gap-3 min-[600px]:grid-cols-3 min-[1000px]:grid-cols-6">
      <Tile kind="open" icon={Briefcase} color="var(--c-blue)" label="Open deals" value={money(sum(f.open))} sub={plural(f.open.length, "open deal")} tip={exact(sum(f.open))} onOpen={onOpen} />
      <Tile kind="month" icon={CalendarClock} color="var(--c-orange)" label="Closing this month" value={money(sum(f.month))} sub={plural(f.month.length, "deal")} tip={exact(sum(f.month))} onOpen={onOpen} />
      <Tile kind="won" icon={CheckCircle2} color="var(--c-green)" label="Won" value={money(sum(f.won))} sub={plural(f.won.length, "deal")} tone="good" tip={exact(sum(f.won))} onOpen={onOpen} />
      <Tile kind="lost" icon={XCircle} color="var(--c-coral)" label="Lost" value={money(sum(f.lost))} sub={plural(f.lost.length, "deal")} tone="bad" tip={exact(sum(f.lost))} onOpen={onOpen} />
      <Tile kind="fresh" icon={UserPlus} color="var(--c-purple)" label="New leads · 7 days" value={String(f.fresh.length)} sub={`of ${leads} leads`} onOpen={onOpen} />
      <Tile kind="winrate" icon={Percent} color="var(--c-yellow)" label="Win rate" value={`${f.rate}%`} sub={`${f.won.length} won · ${f.lost.length} lost`} tone={f.won.length + f.lost.length === 0 ? undefined : f.rate >= 50 ? "good" : "bad"} onOpen={onOpen} />
    </div>
  );
}

function Pipeline({ f, onOpen }: { f: CrmFigures; onOpen: (k: string) => void }) {
  const peak = Math.max(...f.stages.map((s) => sum(s.rows)), 1);
  return (
    <section aria-label="Pipeline by stage" className={CARD}>
      <h3 className={H3}>Pipeline by stage</h3>
      {f.stages.length === 0 && <p className="text-sm text-text-muted">No open deals.</p>}
      <div className="space-y-1.5">
        {f.stages.map((s, i) => (
          <button key={s.name} type="button" onClick={() => onOpen(`stage:${s.name}`)} aria-label={`${s.name}: ${plural(s.rows.length, "deal")}, ${money(sum(s.rows))}. Show the list`}
            className="-mx-2 grid w-[calc(100%+16px)] cursor-pointer gap-1 rounded-xl px-2 py-1.5 text-left hover:bg-foreground/5">
            <span className="flex items-baseline gap-2.5 text-[13px]">
              <span className="min-w-0 flex-1 truncate font-bold">{s.name}</span>
              <span className="text-xs text-text-muted">{plural(s.rows.length, "deal")}</span>
              <span className="font-extrabold" title={exact(sum(s.rows))}>{money(sum(s.rows))}</span>
            </span>
            <Track pct={(sum(s.rows) / peak) * 100} color={crmColor(i)} />
          </button>
        ))}
      </div>
      <p className="mt-3.5 flex justify-between gap-2.5 border-t border-dashed border-border pt-2.5 text-[12.5px] text-text-muted">
        <span>Open pipeline</span>
        <b className="text-foreground" title={exact(sum(f.open))}>{money(sum(f.open))} · {plural(f.open.length, "deal")}</b>
      </p>
    </section>
  );
}

function Attention({ f, onOpen }: { f: CrmFigures; onOpen: (k: string) => void }) {
  const items = [
    f.late.length > 0 && { k: "late", dot: "bg-rose-400", t: `${plural(f.late.length, "deal")} past the closing date`, s: "Still open. Closing date has gone by", a: money(sum(f.late)) },
    f.stuck.length > 0 && { k: "stuck", dot: "bg-amber-400", t: `${plural(f.stuck.length, "deal")} with no change for 14+ days`, s: "Nothing has moved in the CRM", a: money(sum(f.stuck)) },
    f.quiet.length > 0 && { k: "quiet", dot: "bg-[var(--c-purple)]", t: `${plural(f.quiet.length, "lead")} with no activity for 7+ days`, s: "No call, mail or note logged", a: "" },
  ].filter(Boolean) as { k: string; dot: string; t: string; s: string; a: string }[];
  return (
    <section aria-label="Need attention" className="min-w-0 rounded-2xl border-2 border-outline bg-surface-light p-3">
      <p className="mb-1 flex items-center gap-2 text-sm font-bold">
        Need attention
        {items.length > 0 && <span className="rounded-full border-2 border-outline bg-highlight px-2 text-xs font-extrabold text-on-highlight">{items.length}</span>}
      </p>
      {items.length === 0 ? (
        <p className="p-1.5 text-sm text-text-muted">Nothing needs attention right now.</p>
      ) : (
        <>
          <ul>
            {items.map((x, i) => (
              <li key={x.k} className={i > 0 ? "border-t border-dashed border-outline/40" : ""}>
                <button type="button" onClick={() => onOpen(x.k)} className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl px-1.5 py-2.5 text-left text-[13.5px] font-bold hover:bg-foreground/5">
                  <span className={`h-2 w-2 flex-none rounded-full ${x.dot}`} aria-hidden />
                  <span className="min-w-0 flex-1">{x.t}<small className="block text-xs font-medium text-text-muted">{x.s}</small></span>
                  {x.a && <span className="whitespace-nowrap font-extrabold">{x.a}</span>}
                  <ArrowRight className="h-4 w-4 flex-shrink-0 text-text-muted" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
          <p className="mt-1 border-t border-dashed border-outline/40 px-1.5 pt-1.5 text-[11px] text-text-muted">Tap a line to see the records. From there you can ask Let&apos;s Talk.</p>
        </>
      )}
    </section>
  );
}

function TopDeals({ f, stageColors, onOpen }: { f: CrmFigures; stageColors: Record<string, string>; onOpen: (k: string) => void }) {
  const top = [...f.open].sort((a, b) => b.amount - a.amount).slice(0, 5);
  return (
    <section aria-label="Top open deals" className={CARD}>
      <h3 className={H3}>Top 5 open deals<span className="text-[11px] font-medium text-text-muted">by value</span></h3>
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
              <span className="text-right text-[15px] font-extrabold max-[560px]:col-start-2 max-[560px]:text-left" title={exact(d.amount)}>{money(d.amount)}</span>
              <span className="col-start-2 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-text-muted">
                <span className="rounded-full border px-2 py-px text-[11px] font-bold text-foreground" style={{ background: `color-mix(in srgb, ${color} 30%, transparent)`, borderColor: `color-mix(in srgb, ${color} 70%, transparent)` }}>{d.stage || "No stage"}</span>
                <span className="min-w-0 truncate">{[d.company ? d.name : "", d.owner.split(" ")[0]].filter(Boolean).join(" · ")}</span>
              </span>
              <span className={`text-right text-[11.5px] text-text-muted max-[560px]:col-start-2 max-[560px]:text-left ${tone}`}>{when}</span>
            </li>
          );
        })}
      </ul>
      {f.open.length > 0 && (
        <button type="button" onClick={() => onOpen("open")} className="mt-3 flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-xl border border-dashed border-border px-2 py-2 text-[12.5px] font-bold hover:bg-foreground/5">
          See all {plural(f.open.length, "open deal")} <ArrowRight className="h-3.5 w-3.5" aria-hidden />
        </button>
      )}
    </section>
  );
}

function Team({ f, onOpen }: { f: CrmFigures; onOpen: (k: string) => void }) {
  const people = f.team.filter((p) => p.deals.length || p.leads);
  const peak = Math.max(...people.map((p) => sum(p.deals)), 1);
  return (
    <section aria-label="Team view" className={CARD}>
      <h3 className={H3}>Team view<span className="text-[11px] font-medium text-text-muted">people your Zoho login can see</span></h3>
      {people.map((p, i) => (
        <button key={p.name} type="button" onClick={() => onOpen(`person:${p.name}`)} className="-mx-2 grid w-[calc(100%+16px)] cursor-pointer grid-cols-[34px_minmax(0,1fr)] gap-x-2.5 gap-y-1 rounded-xl px-2 py-1.5 text-left hover:bg-foreground/5">
          <span className="row-span-3 grid h-[34px] w-[34px] place-items-center self-center rounded-full border border-border text-xs font-extrabold text-black" style={{ background: crmColor(i) }}>
            {p.name.split(" ").map((w) => w[0]).join("").slice(0, 2).toUpperCase()}
          </span>
          <span className="flex justify-between gap-2 font-extrabold"><span className="truncate">{p.name}</span><span title={exact(sum(p.deals))}>{money(sum(p.deals))}</span></span>
          <span className="block h-[7px] overflow-hidden rounded-full bg-foreground/10"><span className="block h-full rounded-full" style={{ width: `${Math.max(3, (sum(p.deals) / peak) * 100)}%`, background: crmColor(i) }} /></span>
          <span className="text-xs text-text-muted">{plural(p.deals.length, "open deal")} · {plural(p.leads, "lead")}</span>
        </button>
      ))}
    </section>
  );
}

function Leads({ data, onOpen }: { data: CrmData; onOpen: (k: string) => void }) {
  const total = data.leads.length;
  const statuses = useMemo(() => {
    const counts = new Map<string, number>();
    data.leads.forEach((l) => counts.set(l.status, (counts.get(l.status) || 0) + 1));
    return [...counts].sort((a, b) => b[1] - a[1]).map(([s, n], i) => ({ s, n, color: crmColor(i) }));
  }, [data.leads]);
  const sources = useMemo(() => {
    const counts = new Map<string, number>();
    data.leads.forEach((l) => counts.set(l.source || "Not set", (counts.get(l.source || "Not set") || 0) + 1));
    return [...counts].sort((a, b) => b[1] - a[1]).slice(0, 6);
  }, [data.leads]);
  return (
    <section aria-label="Leads" className={CARD}>
      <h3 className={H3}>Leads<span className="text-[11px] font-medium text-text-muted">{total} read</span></h3>
      {total === 0 ? <p className="text-sm text-text-muted">No leads in the CRM yet.</p> : (
        <>
          <div role="img" aria-label="Leads by status" className="flex h-3.5 overflow-hidden rounded-full border border-border">
            {statuses.map((x) => <i key={x.s || "none"} title={`${x.s || "No status"}: ${x.n}`} style={{ width: `${(x.n / total) * 100}%`, background: x.color }} />)}
          </div>
          <ul className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(135px,1fr))] gap-x-3.5 gap-y-1.5 text-[12.5px]">
            {statuses.map((x) => (
              <li key={x.s || "none"}>
                <button type="button" onClick={() => onOpen(`lstatus:${x.s}`)} className="flex w-full cursor-pointer items-center gap-1.5 rounded-lg px-1.5 py-0.5 text-left hover:bg-foreground/5">
                  <span className="h-2 w-2 flex-none rounded-full" style={{ background: x.color }} aria-hidden />
                  <span className="min-w-0 truncate">{x.s || "No status"}</span>
                  <b className="ml-auto">{x.n}</b>
                </button>
              </li>
            ))}
          </ul>
          <div className="mt-4 border-t border-dashed border-border pt-3">
            <p className={`${UP} mb-2`}>Where they come from</p>
            <div className="space-y-1.5">
              {sources.map(([name, n]) => (
                <div key={name} className="grid grid-cols-[88px_minmax(0,1fr)_26px] items-center gap-2.5 text-[12.5px]">
                  <span className="truncate">{name}</span>
                  <span className="block h-2 overflow-hidden rounded-full bg-foreground/10"><span className="block h-full rounded-full" style={{ width: `${(n / sources[0][1]) * 100}%`, background: "var(--c-purple)" }} /></span>
                  <b className="text-right">{n}</b>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </section>
  );
}

function Activity({ data }: { data: CrmData }) {
  return (
    <section aria-label="Recent calls and meetings" className={CARD}>
      <h3 className={H3}>Recent calls &amp; meetings</h3>
      {data.activity.length === 0 && <p className="text-sm text-text-muted">No calls or meetings in the CRM yet.</p>}
      <ul>
        {data.activity.map((a, i) => {
          const color = a.kind === "call" ? "var(--c-blue)" : "var(--c-green)";
          const Icon = a.kind === "call" ? Phone : Video;
          return (
            <li key={i} className={`grid grid-cols-[32px_minmax(0,1fr)_auto] items-center gap-2.5 py-2 first:pt-0 ${i > 0 ? "border-t border-dashed border-border" : ""}`}>
              <span className="grid h-8 w-8 place-items-center rounded-[10px] border" style={{ background: `color-mix(in srgb, ${color} 35%, transparent)`, borderColor: `color-mix(in srgb, ${color} 70%, transparent)` }}><Icon className="h-4 w-4" aria-hidden /></span>
              <span className="min-w-0">
                <span className="block truncate font-bold">{a.title || (a.kind === "call" ? "Call" : "Meeting")}</span>
                <span className="block truncate text-xs text-text-muted">{[a.about, a.owner].filter(Boolean).join(" · ")}</span>
              </span>
              <span className="whitespace-nowrap text-right text-xs text-text-muted">{whenLabel(a.when)}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Message({ icon: Icon, title, text, action }: { icon: React.ElementType; title: string; text: string; action?: React.ReactNode }) {
  return (
    <div className="grid justify-items-center gap-2.5 px-2 py-5 text-center">
      <span className="grid h-[54px] w-[54px] place-items-center rounded-2xl border-2 border-outline bg-highlight text-on-highlight"><Icon className="h-6 w-6" aria-hidden /></span>
      <h3 className="text-[17px] font-extrabold">{title}</h3>
      <p className="max-w-[460px] text-sm text-text-muted">{text}</p>
      {action}
    </div>
  );
}

const COULD_NOT_LOAD: CrmView = { state: "error", message: "The CRM could not be loaded just now. Please try again." };

/** One look at the CRM. "hidden" when this person may not see it (not the owner); null when the server could not be reached. */
async function fetchCrm(organizationId: string, refresh: boolean): Promise<CrmView | "hidden" | null> {
  try {
    const res = await fetch(`${API_URL}/zoho/crm/dashboard?organization_id=${organizationId}${refresh ? "&refresh=true" : ""}`, { headers: { ...getAuthHeaders() } });
    if (res.status === 403 || res.status === 401) return "hidden";
    return res.ok ? ((await res.json()) as CrmView) : null;
  } catch {
    return null;
  }
}

/** The owner dashboard's CRM box, above Financial Metrics: the owner's own Zoho CRM, read-only.
 *  Anyone who is not the owner gets nothing here (the server refuses and the box stays out of the page). */
export default function CrmSection({ organizationId }: { organizationId: string }) {
  const [view, setView] = useState<CrmView | null>(null);
  const [hidden, setHidden] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [round, setRound] = useState(0); // bumped to ask for another look at the CRM
  const [shown, setShown] = useState(-1); // the look whose answer is on screen
  const force = useRef(false);
  const { connect, connecting } = useZohoStore();
  const busy = shown !== round;

  const refresh = useCallback(() => {
    force.current = true; // skip the few-minutes memory on the server (it ignores this if the CRM was read a moment ago)
    setRound((n) => n + 1);
  }, []);

  useEffect(() => {
    if (!organizationId) return;
    let alive = true;
    const fresh = force.current;
    force.current = false;
    (async () => {
      const next = await fetchCrm(organizationId, fresh);
      if (!alive) return;
      if (next === "hidden") setHidden(true);
      else setView((prev) => next ?? prev ?? COULD_NOT_LOAD); // a failed look keeps what was already on screen
      setShown(round);
    })();
    return () => {
      alive = false;
    };
  }, [organizationId, round]);

  // the Zoho sign-in window closes: look again, so the box fills in without a page reload
  const wasConnecting = useRef(false);
  useEffect(() => {
    const justClosed = wasConnecting.current && !connecting;
    wasConnecting.current = connecting;
    if (!justClosed) return;
    const t = window.setTimeout(refresh, 0);
    return () => window.clearTimeout(t);
  }, [connecting, refresh]);

  const live = view?.state === "live" ? view : null;
  const f = useMemo(() => (live ? crmFigures(live) : null), [live]);
  const stageColors = useMemo(() => Object.fromEntries((f?.stages || []).map((s, i) => [s.name, crmColor(i)])), [f]);
  const list = open && live && f ? crmListFor(open, live, f) : null;

  if (hidden) return null;

  const connectButton = (label: string) => (
    <Button onClick={() => void connect()} disabled={connecting} className="cursor-pointer">
      {connecting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Link2 className="h-4 w-4" />}{label}
    </Button>
  );

  let body: React.ReactNode;
  if (!view) {
    body = <div className="flex items-center gap-2 p-6 text-sm text-text-muted" role="status"><Loader2 className="h-4 w-4 animate-spin" />Reading your Zoho CRM… this takes a few seconds.</div>;
  } else if (view.state === "off") {
    body = (
      <Message icon={Briefcase} title="See your sales pipeline here" text="Connect Zoho CRM to see open deals, leads, what needs attention and how each salesperson is doing, right on your dashboard."
        action={<>{connectButton("Connect Zoho CRM")}<p className="flex flex-wrap justify-center gap-x-4 text-[12.5px] text-text-muted"><span>✓ Read-only</span><span>✓ Uses your own Zoho sign-in</span><span>✓ Nothing is stored</span></p></>} />
    );
  } else if (view.state === "reconnect") {
    body = <Message icon={AlertTriangle} title="Zoho CRM needs to be connected again" text={view.message || "Connect Zoho again and allow CRM access."} action={connectButton("Reconnect")} />;
  } else if (view.state === "error") {
    body = <Message icon={AlertTriangle} title="The CRM could not be read" text={view.message || "Please try again in a moment."} action={<Button variant="outline" onClick={() => refresh()} disabled={busy} className="cursor-pointer"><RefreshCw className="h-4 w-4" />Try again</Button>} />;
  } else if (live && !live.deals.length && !live.leads.length) {
    body = <Message icon={Briefcase} title="Your CRM is connected, but it has no deals or leads yet" text="As soon as your team adds a deal or a lead in Zoho CRM, the numbers will show up here." />;
  } else if (live && f) {
    body = (
      <div className="space-y-3.5 p-4 sm:p-5">
        {(live.partial.length > 0 || live.unreadable.length > 0) && (
          <p role="status" className="rounded-xl border border-border bg-surface-light px-3.5 py-2 text-[12.5px] text-text-muted">
            {live.partial.length > 0 && <>Totals cover the newest records Zoho returned ({live.partial.join(", ")}). </>}
            {live.unreadable.length > 0 && <>Could not be read just now: {live.unreadable.join(", ")}. Those are hidden, not zero.</>}
          </p>
        )}
        <Tiles f={f} leads={live.leads.length} onOpen={setOpen} />
        <div className="grid gap-3 lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]"><Pipeline f={f} onOpen={setOpen} /><Attention f={f} onOpen={setOpen} /></div>
        <div className={`grid gap-3 ${live.sees_team ? "lg:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]" : ""}`}>
          <TopDeals f={f} stageColors={stageColors} onOpen={setOpen} />
          {live.sees_team && <Team f={f} onOpen={setOpen} />}
        </div>
        <div className={`grid gap-3 ${live.unreadable.includes("Calls") && live.unreadable.includes("Events") ? "" : "lg:grid-cols-2"}`}>
          <Leads data={live} onOpen={setOpen} />
          {!(live.unreadable.includes("Calls") && live.unreadable.includes("Events")) && <Activity data={live} />}
        </div>
        <p className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[11.5px] text-text-muted">
          <span className="inline-flex items-center gap-1"><Lock className="h-3 w-3" aria-hidden />Read-only: YesBoss only reads your Zoho CRM and never changes it.</span>
          <span>{live.sees_team ? "Shows what your own Zoho sign-in can see, which includes your team's deals." : "Shows only your own deals and leads, because that is all your Zoho sign-in can see."}</span>
          <span>Amounts in ₹ as saved in your CRM.</span>
        </p>
      </div>
    );
  }

  return (
    <>
      <CollapsibleSection
        title="CRM"
        icon={Briefcase}
        defaultExpanded
        badge={live ? "Your Zoho CRM · live" : undefined}
        badgeVariant="success"
        actions={
          view && view.state !== "off" ? (
            <>
              {live?.read_at && <span className="text-[11.5px] text-text-muted">Updated {agoLabel(live.read_at)}</span>}
              <Button size="sm" variant="outline" onClick={() => refresh()} disabled={busy} className="cursor-pointer text-xs">
                {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}Refresh
              </Button>
            </>
          ) : undefined
        }
      >
        {body}
      </CollapsibleSection>
      <CrmRecords list={list} stageColors={stageColors} onClose={() => setOpen(null)} />
    </>
  );
}
