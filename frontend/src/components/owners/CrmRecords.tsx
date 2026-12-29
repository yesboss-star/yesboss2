"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { useRouter } from "next/navigation";
import { ArrowRight, Phone, Video, X } from "lucide-react";
import { openInLetsTalk } from "@/lib/dashboardTalk";
import { formatExact } from "@/lib/money";
import { CRM_CURRENCY, crmColor, daysFromToday, money, shortDate, whenLabel, type CrmActivityRow, type CrmDeal, type CrmLead, type CrmList } from "@/lib/crm";

const MOST_ROWS = 200;

function StageChip({ color, children }: { color: string; children: React.ReactNode }) {
  return (
    <span className="rounded-full border px-2 py-px text-[11px] font-bold" style={{ background: `color-mix(in srgb, ${color} 30%, transparent)`, borderColor: `color-mix(in srgb, ${color} 70%, transparent)` }}>
      {children}
    </span>
  );
}

function DealRow({ d, i, stageColors }: { d: CrmDeal; i: number; stageColors: Record<string, string> }) {
  const days = daysFromToday(d.close);
  const closed = d.status !== "open";
  const tone = closed || days === null ? "" : days < 0 ? "font-bold text-rose-400" : days <= 7 ? "font-bold text-amber-400" : "";
  const when = closed ? (d.close ? `Closed ${shortDate(d.close)}` : "Closed") : days === null ? "No closing date" : days < 0 ? `${-days}d past due` : days === 0 ? "Closes today" : `Closes ${shortDate(d.close)}`;
  const chip = closed ? (
    <StageChip color={d.status === "won" ? "var(--c-green)" : "var(--c-coral)"}>{d.status === "won" ? "Won" : "Lost"}</StageChip>
  ) : (
    <StageChip color={stageColors[d.stage] || crmColor(0)}>{d.stage || "No stage"}</StageChip>
  );
  return (
    <li className="grid grid-cols-[22px_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 py-2.5 max-[560px]:grid-cols-[22px_minmax(0,1fr)]">
      <span className="grid h-[22px] w-[22px] place-items-center rounded-md border border-border bg-surface text-[11px] font-extrabold">{i + 1}</span>
      <span className="truncate font-extrabold">{d.company || d.name || "(no name)"}</span>
      <span className="text-right text-[15px] font-extrabold max-[560px]:col-start-2 max-[560px]:text-left" title={formatExact(d.amount, CRM_CURRENCY)}>
        {money(d.amount)}
      </span>
      <span className="col-start-2 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-text-muted">
        {chip}
        <span className="min-w-0 truncate">{[d.company ? d.name : "", d.owner.split(" ")[0]].filter(Boolean).join(" · ")}</span>
      </span>
      <span className={`text-right text-[11.5px] text-text-muted max-[560px]:col-start-2 max-[560px]:text-left ${tone}`}>{when}</span>
    </li>
  );
}

function LeadRow({ l, i, mode }: { l: CrmLead; i: number; mode: "created" | "last" }) {
  const n = daysFromToday(mode === "last" ? l.last_activity : l.created);
  const ago = n === null ? null : -n;
  const when = mode === "last" ? (ago === null ? "No activity logged" : `Last activity ${ago}d ago`) : ago === null ? "" : ago === 0 ? "Created today" : `Created ${ago}d ago`;
  return (
    <li className="grid grid-cols-[22px_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 py-2.5 max-[560px]:grid-cols-[22px_minmax(0,1fr)]">
      <span className="grid h-[22px] w-[22px] place-items-center rounded-md border border-border bg-surface text-[11px] font-extrabold">{i + 1}</span>
      <span className="truncate font-extrabold">{l.name || l.company || "(no name)"}</span>
      <span className={`text-right text-[11.5px] text-text-muted max-[560px]:col-start-2 max-[560px]:text-left ${mode === "last" && (ago === null || ago >= 14) ? "font-bold text-rose-400" : ""}`}>{when}</span>
      <span className="col-start-2 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-text-muted">
        <StageChip color="var(--c-purple)">{l.status || "No status"}</StageChip>
        <span className="min-w-0 truncate">{[l.company, l.source, l.owner.split(" ")[0]].filter(Boolean).join(" · ")}</span>
      </span>
    </li>
  );
}

function ActivityRowItem({ a }: { a: CrmActivityRow }) {
  const color = a.kind === "call" ? "var(--c-blue)" : "var(--c-green)";
  const Icon = a.kind === "call" ? Phone : Video;
  return (
    <li className="grid grid-cols-[32px_minmax(0,1fr)_auto] items-center gap-2.5 py-2.5">
      <span className="grid h-8 w-8 place-items-center rounded-[10px] border" style={{ background: `color-mix(in srgb, ${color} 35%, transparent)`, borderColor: `color-mix(in srgb, ${color} 70%, transparent)` }}><Icon className="h-4 w-4" aria-hidden /></span>
      <span className="min-w-0">
        <span className="block truncate font-bold">{a.title || (a.kind === "call" ? "Call" : "Meeting")}</span>
        <span className="block truncate text-xs text-text-muted">{a.about}</span>
      </span>
      <span className="whitespace-nowrap text-right text-xs text-text-muted">{whenLabel(a.when)}</span>
    </li>
  );
}

/** The pop-up behind every number: the records, biggest first, and "Ask in Let's Talk" at the top.
 *  The button opens Let's Talk with the Dashboard tag and the question and numbers already in the box; nothing is sent. */
export default function CrmRecords({ list, stageColors, onClose, tag = "Dashboard" }: { list: CrmList | null; stageColors: Record<string, string>; onClose: () => void; tag?: string }) {
  const router = useRouter();
  const rows = list?.deals ?? list?.leads ?? list?.activity ?? [];
  const empty = rows.length === 0;

  return (
    <Dialog.Root open={!!list} onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/60 data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed inset-x-0 bottom-0 z-50 flex max-h-[90vh] w-full flex-col overflow-hidden rounded-t-3xl border-[2.5px] border-outline bg-surface pb-[env(safe-area-inset-bottom,0px)] text-foreground shadow-[4px_4px_0_var(--shadow-hard)] data-[state=open]:animate-in data-[state=open]:slide-in-from-bottom-10 sm:inset-x-auto sm:bottom-auto sm:left-1/2 sm:top-1/2 sm:max-h-[min(88vh,780px)] sm:w-[min(700px,calc(100vw-2rem))] sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-3xl sm:data-[state=open]:zoom-in-95"
        >
          {list && (
            <>
              <div className="flex items-start gap-3 px-[18px] pb-2.5 pt-4">
                <div className="min-w-0">
                  <Dialog.Title className="text-[19px] font-extrabold">{list.title}</Dialog.Title>
                  <p className="text-sm text-text-muted">{list.sub}</p>
                </div>
                <Dialog.Close className="ml-auto grid h-[34px] w-[34px] flex-none cursor-pointer place-items-center rounded-full border-2 border-outline bg-surface-light hover:bg-surface" aria-label="Close">
                  <X className="h-4 w-4" />
                </Dialog.Close>
              </div>

              <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b-2 border-outline px-[18px] pb-3">
                <button
                  type="button"
                  autoFocus
                  onClick={() => {
                    onClose();
                    openInLetsTalk(router, { title: list.title, facts: list.facts, ask: list.ask });
                  }}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border-2 border-outline bg-primary px-3.5 py-1.5 text-sm font-bold text-white shadow-[2px_2px_0_var(--shadow-hard)] hover:-translate-x-px hover:-translate-y-px"
                >
                  Ask in Let&apos;s Talk <ArrowRight className="h-4 w-4" />
                </button>
                <span className="inline-flex items-center rounded-full border-2 border-outline bg-highlight px-2.5 py-px text-xs font-extrabold text-on-highlight">{tag}</span>
                <span className="text-xs text-text-muted">Opens Let&apos;s Talk with these numbers filled in. Nothing is sent until you press send.</span>
              </div>

              <div className="overflow-auto px-[18px] pb-5 pt-3.5">
                {empty ? (
                  <p className="py-3 text-sm text-text-muted">Nothing here right now.</p>
                ) : (
                  <>
                    <ul className="divide-y divide-dashed divide-border">
                      {list.deals?.slice(0, MOST_ROWS).map((d, i) => <DealRow key={d.id || i} d={d} i={i} stageColors={stageColors} />)}
                      {list.leads?.slice(0, MOST_ROWS).map((l, i) => <LeadRow key={l.id || i} l={l} i={i} mode={list.leadDate || "created"} />)}
                      {list.activity?.slice(0, MOST_ROWS).map((a, i) => <ActivityRowItem key={i} a={a} />)}
                    </ul>
                    {rows.length > MOST_ROWS && <p className="pt-3 text-xs text-text-muted">Showing the first {MOST_ROWS} of {rows.length}. Ask in Let&apos;s Talk to go through all of them.</p>}
                  </>
                )}
              </div>
            </>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
