"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Loader2, Plus, Undo2 } from "lucide-react";
import { Button } from "@/components/ui";
import { cn } from "@/lib/utils";
import CrmRecords from "@/components/owners/CrmRecords";
import { crmColor, money } from "@/lib/crm";
import { KPI_OF_PACK_KEY, mineFigures, mineListFor } from "@/lib/crmMe";
import { ApiProblem, loadPacks, logNumber, undoNumber, type KpiCard, type PackCards } from "@/lib/employeeDashboard";
import type { WidgetProps } from "./registry";
import { SalesCrmBar, SalesCrmBody } from "./SalesCrm";
import { useCrmMine } from "./useCrmMine";

export function formatValue(unit: string, value: number): string {
  const text = value.toLocaleString("en-IN", { minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2 });
  return unit === "inr" ? `₹${text}` : text;
}

function Bars({ days }: { days: KpiCard["days"] }) {
  const top = Math.max(1, ...days.map((d) => d.value));
  return (
    <div className="flex h-10 items-end gap-1" aria-label="Last 7 days">
      {days.map((d) => (
        <div key={d.day} title={`${d.day}: ${d.value}`} className="w-2.5 rounded-md" style={{ height: `${Math.max(10, (100 * d.value) / top)}%`, background: d.value ? "var(--c-blue)" : "var(--surface-light)" }} />
      ))}
    </div>
  );
}

/** What the CRM adds to one number: its count for the same period, the last seven days, and what tapping it opens. */
interface CrmPart {
  value: number;
  days: { day: string; value: number }[];
  open: () => void;
}

function KpiTile({ card, crm, onChange }: { card: KpiCard; crm?: CrmPart | "loading"; onChange: (packs: PackCards[]) => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const latest = card.kind === "latest";

  const add = async () => {
    const value = Number(text);
    if (text.trim() === "" || !Number.isFinite(value)) {
      setProblem("Type a number first");
      return;
    }
    setBusy(true);
    setProblem("");
    try {
      onChange((await logNumber(card.key, value)).packs);
      setText("");
    } catch (e) {
      setProblem(e instanceof ApiProblem ? e.message : "Could not save that. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const undo = async () => {
    if (!card.last_entry) return;
    setBusy(true);
    setProblem("");
    try {
      onChange((await undoNumber(card.last_entry.id)).packs);
    } catch (e) {
      setProblem(e instanceof ApiProblem ? e.message : "Could not undo that. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const part = crm && crm !== "loading" ? crm : null;
  const total = card.value + (part ? part.value : 0);
  const days = part ? card.days.map((d, i) => ({ day: d.day, value: d.value + (part.days[i]?.value ?? 0) })) : card.days;
  const pct = part ? (card.target ? Math.round((total / card.target) * 100) : null) : card.percent;
  const shown = part && card.unit === "inr" ? money(total) : formatValue(card.unit, total);
  return (
    <div className="aura-card space-y-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="aura-title flex items-center gap-2 truncate">
            {card.label}
            {part && <span className="rounded-full border border-emerald-500/50 bg-emerald-500/10 px-1.5 py-px text-[10px] font-extrabold tracking-wide text-emerald-400">LIVE · CRM</span>}
          </div>
          {part ? (
            <button type="button" onClick={part.open} aria-label={`${card.label}: ${shown}, this ${card.period}. Show the list`} className="mt-1 block cursor-pointer text-left text-4xl font-extrabold leading-tight text-foreground hover:opacity-80">{shown}</button>
          ) : (
            <div className="mt-1 text-4xl font-extrabold leading-tight text-foreground">{formatValue(card.unit, total)}</div>
          )}
          <div className="text-xs font-medium text-text-muted">
            {latest ? "latest" : `this ${card.period}`}
            {card.target ? ` · target ${formatValue(card.unit, card.target)}` : " · no target set"}
          </div>
        </div>
        <Bars days={days} />
      </div>

      {pct !== null && (
        <div className="aura-track" role="progressbar" aria-valuenow={Math.min(pct, 100)} aria-valuemin={0} aria-valuemax={100} aria-label={`${card.label} progress`}>
          <div className="aura-fill" style={{ width: `${Math.min(pct, 100)}%`, background: pct >= 100 ? "var(--c-green)" : "var(--c-blue)" }} />
        </div>
      )}
      {pct !== null && <div className={cn("text-xs font-bold", pct >= 100 ? "text-green-500" : "text-text-muted")}>{pct}% of target</div>}
      {crm === "loading" && <div className="text-xs text-text-muted" role="status">Reading your CRM…</div>}
      {part && (
        <div className="text-xs text-text-muted">
          {card.value > 0 ? `${formatValue(card.unit, part.value)} from your CRM + ${formatValue(card.unit, card.value)} added by you` : "All from your CRM"}
        </div>
      )}

      <form
        className="flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          add();
        }}
      >
        <input
          type="number"
          inputMode={card.unit === "inr" ? "decimal" : "numeric"}
          min={0}
          step={card.unit === "inr" ? "any" : 1}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={latest ? "Now" : "Add by hand"}
          aria-label={`${latest ? "Set" : "Add to"} ${card.label}`}
          className="aura-input"
        />
        <button type="submit" className="aura-btn aura-btn-primary" disabled={busy}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />} {latest ? "Set" : "Add"}
        </button>
        {card.last_entry && (
          <button type="button" className="aura-btn aura-btn-quiet" onClick={undo} disabled={busy} aria-label={`Undo last ${card.label} entry (${card.last_entry.value})`} title={`Undo last entry (${card.last_entry.value})`}>
            <Undo2 className="h-4 w-4" />
          </button>
        )}
      </form>
      {problem && <p role="alert" className="text-xs font-bold text-rose-500">{problem}</p>}
    </div>
  );
}

/** The numbers this department tracks. Typed in by the person, measured against the owner's target.
 *  In Sales, the person's own Zoho CRM adds to them live (calls, new leads, deals won, revenue) and fills the rest of the tab. */
export default function KpiWidget({ pack }: WidgetProps) {
  const [packs, setPacks] = useState<PackCards[] | null>(null);
  const [problem, setProblem] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const crm = useCrmMine(pack === "sales");
  const live = crm.view?.state === "live" ? crm.view : null;
  const f = useMemo(() => (live ? mineFigures(live) : null), [live]);
  const stageColors = useMemo(() => Object.fromEntries((f?.stages || []).map((s, i) => [s.name, crmColor(i)])), [f]);
  const list = open && live && f ? mineListFor(open, live, f) : null;

  const refresh = useCallback(() => {
    loadPacks()
      .then((out) => {
        setPacks(out.packs);
        setProblem("");
      })
      .catch((e) => setProblem(e instanceof ApiProblem ? e.message : "Could not load your numbers."));
  }, []);

  useEffect(() => {
    let live = true;
    loadPacks()
      .then((out) => live && setPacks(out.packs))
      .catch((e) => live && setProblem(e instanceof ApiProblem ? e.message : "Could not load your numbers."));
    return () => {
      live = false;
    };
  }, []);

  if (problem && !packs) {
    return (
      <div className="text-sm font-medium text-text-muted">
        {problem} <Button variant="link" size="sm" onClick={refresh}>Try again</Button>
      </div>
    );
  }
  if (!packs) return <div className="grid place-items-center py-10" role="status" aria-label="Loading your numbers"><Loader2 className="h-6 w-6 animate-spin text-text-muted" /></div>;

  const mine = packs.find((p) => p.pack === pack);
  if (!mine || mine.kpis.length === 0) return null;
  const replace = (next: PackCards[]) => setPacks(next);
  const crmFor = (card: KpiCard): CrmPart | "loading" | undefined => {
    const key = pack === "sales" ? KPI_OF_PACK_KEY[card.key] : undefined;
    if (!key) return undefined;
    if (!crm.view && !crm.hidden) return "loading";
    if (!live) return undefined;
    const kpi = live.kpis[key];
    return { value: kpi[card.period], days: kpi.days, open: () => setOpen(`${key}:${card.period}`) };
  };
  return (
    <>
      {pack === "sales" && !crm.hidden && <SalesCrmBar crm={crm} />}
      <section aria-label={`${mine.label} numbers`} className="grid grid-cols-1 gap-5 sm:grid-cols-2">
        {mine.kpis.map((card) => (
          <KpiTile key={card.key} card={card} crm={crmFor(card)} onChange={replace} />
        ))}
      </section>
      {live && f && <SalesCrmBody m={live} f={f} onOpen={setOpen} />}
      <CrmRecords list={list} stageColors={stageColors} onClose={() => setOpen(null)} />
    </>
  );
}
