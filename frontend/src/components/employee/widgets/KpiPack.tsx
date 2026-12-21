"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2, Plus, Undo2 } from "lucide-react";
import { Button, Card } from "@/components/ui";
import { cn } from "@/lib/utils";
import { ApiProblem, loadPacks, logNumber, undoNumber, type KpiCard, type PackCards } from "@/lib/employeeDashboard";
import type { WidgetProps } from "./registry";

export function formatValue(unit: string, value: number): string {
  const text = value.toLocaleString("en-IN", { minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2 });
  return unit === "inr" ? `₹${text}` : text;
}

function Bars({ days }: { days: KpiCard["days"] }) {
  const top = Math.max(1, ...days.map((d) => d.value));
  return (
    <div className="flex h-8 items-end gap-1" aria-label="Last 7 days">
      {days.map((d) => (
        <div key={d.day} title={`${d.day}: ${d.value}`} className="w-3 rounded-sm border border-outline" style={{ height: `${Math.max(8, (100 * d.value) / top)}%`, background: d.value ? "var(--c-blue)" : "transparent" }} />
      ))}
    </div>
  );
}

function KpiTile({ card, onChange }: { card: KpiCard; onChange: (packs: PackCards[]) => void }) {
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

  const pct = card.percent;
  return (
    <Card className="!rounded-2xl !p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-xs font-extrabold uppercase tracking-wide text-text-muted">{card.label}</div>
          <div className="text-3xl font-extrabold leading-tight text-foreground">{formatValue(card.unit, card.value)}</div>
          <div className="text-xs font-medium text-text-muted">
            {latest ? "latest" : `this ${card.period}`}
            {card.target ? ` · target ${formatValue(card.unit, card.target)}` : " · no target set"}
          </div>
        </div>
        <Bars days={card.days} />
      </div>

      {pct !== null && (
        <div className="mt-3 h-2.5 overflow-hidden rounded-full border-2 border-outline bg-surface-light" role="progressbar" aria-valuenow={Math.min(pct, 100)} aria-valuemin={0} aria-valuemax={100} aria-label={`${card.label} progress`}>
          <div className="h-full" style={{ width: `${Math.min(pct, 100)}%`, background: pct >= 100 ? "var(--c-green)" : "var(--c-blue)" }} />
        </div>
      )}
      {pct !== null && <div className={cn("mt-1 text-xs font-bold", pct >= 100 ? "text-green-500" : "text-text-muted")}>{pct}% of target</div>}

      <form
        className="mt-3 flex items-center gap-2"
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
          placeholder={latest ? "Now" : "Add"}
          aria-label={`${latest ? "Set" : "Add to"} ${card.label}`}
          className="h-9 w-full min-w-0 rounded-full border-2 border-outline bg-surface px-3 text-sm font-bold text-foreground outline-none focus-visible:ring-2 focus-visible:ring-primary"
        />
        <Button type="submit" size="sm" disabled={busy}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />} {latest ? "Set" : "Add"}
        </Button>
        {card.last_entry && (
          <Button type="button" variant="ghost" size="iconSm" onClick={undo} disabled={busy} aria-label={`Undo last ${card.label} entry (${card.last_entry.value})`} title={`Undo last entry (${card.last_entry.value})`}>
            <Undo2 className="h-4 w-4" />
          </Button>
        )}
      </form>
      {problem && <p role="alert" className="mt-2 text-xs font-bold text-rose-500">{problem}</p>}
    </Card>
  );
}

/** The numbers this department tracks. Typed in by the person, measured against the owner's target. */
export default function KpiWidget({ pack }: WidgetProps) {
  const [packs, setPacks] = useState<PackCards[] | null>(null);
  const [problem, setProblem] = useState("");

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
  return (
    <section aria-label={`${mine.label} numbers`} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      {mine.kpis.map((card) => (
        <KpiTile key={card.key} card={card} onChange={replace} />
      ))}
    </section>
  );
}
