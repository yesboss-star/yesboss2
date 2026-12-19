"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AlertTriangle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui";
import { formatExact, formatMoney } from "@/lib/money";
import { getAuthHeaders } from "@/lib/utils";
import { openInLetsTalk } from "@/lib/dashboardTalk";
import { AskMark, ASK_BOX, askProps } from "@/components/owners/askBox";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

type Tone = "good" | "warn" | "bad" | "neutral";

interface Line {
  label: string;
  kind: "money" | "percent" | "text";
  value?: number;
  text?: string;
  tone?: Tone;
  prev?: number;
  pct?: number | null;
  signed?: boolean;
  currency?: string | null; // set when a line's currency differs from the card's
}

interface Card {
  id: string;
  title: string;
  tone: Tone;
  headline: { kind: "money" | "months" | "days" | "text"; value?: number; text?: string; caption?: string };
  lines: Line[];
  foot: string;
  bar?: { pct: number; tone: Tone };
  source: "books" | "file" | "both";
  badge?: string;
  can_change?: boolean;
}

interface Question {
  metric: string;
  title: string;
  state: "differs" | "unclear";
  reason: string;
  books: { label: string; value: number | null; currency: string | null };
  file: { label: string; value: number; currency: string | null };
  options: { choice: string; scope: string; label: string }[];
}

interface Overview {
  available: boolean;
  currency: string | null;
  summary: string | null;
  cards: Card[];
  file: { filename: string; uploaded_at: string | null; period_label: string; file_key: string; currency: string | null; cards: Card[]; questions: Question[] } | null;
}

const TEXT_TONE: Record<Tone, string> = { good: "text-emerald-400", warn: "text-amber-400", bad: "text-rose-400", neutral: "text-text-muted" };
const BAR_TONE: Record<Tone, string> = { good: "bg-emerald-400", warn: "bg-amber-400", bad: "bg-rose-400", neutral: "bg-primary" };

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

function percent(value: number, signed?: boolean): string {
  const shown = Number(value.toFixed(1));
  return `${signed && shown > 0 ? "+" : ""}${shown}%`;
}

function headlineText(card: Card, currency: string | null): string {
  const h = card.headline;
  if (h.kind === "money") return formatMoney(h.value, currency);
  if (h.kind === "months") return plural(h.value ?? 0, "month", "months");
  if (h.kind === "days") return plural(h.value ?? 0, "day", "days");
  return h.text || "";
}

function LineRow({ line, currency: cardCurrency }: { line: Line; currency: string | null }) {
  const tone = TEXT_TONE[line.tone || "neutral"];
  const currency = line.currency ?? cardCurrency;
  return (
    <li className="flex items-baseline justify-between gap-3 text-xs">
      <span className="min-w-0 truncate text-text-muted" title={line.label}>{line.label}</span>
      {line.kind === "money" && (
        <span className={`flex-shrink-0 text-right font-medium ${line.tone === "bad" ? tone : ""}`} title={formatExact(line.value, currency)}>
          {formatMoney(line.value, currency)}
          {line.prev != null && (
            <span className="block text-[10px] font-normal text-text-muted">
              from {formatMoney(line.prev, currency)}{line.pct != null ? ` · ${percent(line.pct, true)}` : ""}
            </span>
          )}
        </span>
      )}
      {line.kind === "percent" && line.value != null && <span className={`flex-shrink-0 font-medium ${line.signed ? tone : ""}`}>{percent(line.value, line.signed)}</span>}
      {line.kind === "text" && <span className="flex-shrink-0 text-text-muted">{line.text}</span>}
    </li>
  );
}

function lineText(line: Line, cardCurrency: string | null): string {
  const cur = line.currency ?? cardCurrency;
  if (line.kind === "money") return `${line.label}: ${formatMoney(line.value, cur)}${line.prev != null ? ` (from ${formatMoney(line.prev, cur)})` : ""}`;
  if (line.kind === "percent" && line.value != null) return `${line.label}: ${percent(line.value, line.signed)}`;
  return `${line.label}${line.text ? `: ${line.text}` : ""}`;
}

function CardView({ card, currency, onChange }: { card: Card; currency: string | null; onChange?: (card: Card) => void }) {
  const router = useRouter();
  // tapping the card takes its numbers to Let's Talk (Dashboard tag); nothing is sent until the owner presses send there
  const go = () => {
    const head = headlineText(card, currency);
    openInLetsTalk(router, {
      title: card.title,
      ask: `${card.title} shows ${head}. Why is that, and what should I do about it in the next two weeks?`,
      facts: [`${card.title}: ${head}${card.headline.caption ? ` (${card.headline.caption})` : ""}`, ...card.lines.map((l) => lineText(l, currency)), card.foot].filter(Boolean),
    });
  };
  return (
    <article className={`flex min-w-0 flex-col rounded-2xl border border-border bg-surface-light p-3 ${ASK_BOX}`} {...askProps(go, card.title)}>
      <div className="flex items-start justify-between gap-2">
        <p className="text-[10px] uppercase tracking-wider text-text-muted">{card.title}</p>
        {card.badge && <span className="flex-shrink-0 rounded-full border border-amber-400/40 bg-amber-400/10 px-2 py-0.5 text-[10px] font-semibold text-amber-400">{card.badge}</span>}
      </div>
      <p className={`mt-1 break-words text-xl font-bold leading-tight ${card.tone === "neutral" ? "" : TEXT_TONE[card.tone]}`} title={card.headline.kind === "money" ? formatExact(card.headline.value, currency) : undefined}>
        {headlineText(card, currency)}
      </p>
      {card.headline.caption && <p className="text-[11px] text-text-muted">{card.headline.caption}</p>}
      {card.bar && (
        <div className="mt-2 h-2 overflow-hidden rounded-full border border-border/60 bg-background" role="img" aria-label={`${card.bar.pct}%`}>
          <div className={`h-full rounded-full ${BAR_TONE[card.bar.tone]}`} style={{ width: `${Math.min(100, Math.max(0, card.bar.pct))}%` }} />
        </div>
      )}
      {card.lines.length > 0 && (
        <ul className="mt-2 space-y-1">
          {card.lines.map((line, i) => <LineRow key={`${line.label}-${i}`} line={line} currency={currency} />)}
        </ul>
      )}
      <p className="mt-auto pt-2 text-[10px] leading-snug text-text-muted">
        {card.foot}
        {card.can_change && onChange && (
          <>
            {" · "}
            <button type="button" onClick={(e) => { e.stopPropagation(); onChange(card); }} className="cursor-pointer underline hover:text-foreground">Change</button>
          </>
        )}
      </p>
      <AskMark />
    </article>
  );
}

function QuestionView({ q, busy, onChoose }: { q: Question; busy: boolean; onChoose: (q: Question, option: Question["options"][number]) => void }) {
  return (
    <section role="group" aria-label={`Which ${q.title} should the dashboard show?`} className="rounded-2xl border-2 border-amber-400/50 bg-amber-400/5 p-3">
      <p className="flex items-center gap-2 text-sm font-semibold text-amber-400">
        <AlertTriangle className="h-4 w-4 flex-shrink-0" />1 number to confirm
      </p>
      <p className="mt-1 text-sm">
        {q.state === "differs"
          ? <>{q.title} is different in your two sources. Which should the dashboard show?</>
          : <>We can&apos;t tell if your two sources match for {q.title}. Which should the dashboard show?</>}
      </p>
      {q.state === "unclear" && <p className="mt-0.5 text-xs text-text-muted">{q.reason}</p>}
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        <div className="rounded-xl border border-border bg-surface px-3 py-2">
          <p className="text-[11px] text-text-muted">{q.books.label}</p>
          <p className="text-base font-bold" title={formatExact(q.books.value, q.books.currency)}>{q.books.value == null ? "No figure for this period" : formatMoney(q.books.value, q.books.currency)}</p>
        </div>
        <div className="rounded-xl border border-border bg-surface px-3 py-2">
          <p className="truncate text-[11px] text-text-muted" title={q.file.label}>{q.file.label}</p>
          <p className="text-base font-bold" title={formatExact(q.file.value, q.file.currency)}>{formatMoney(q.file.value, q.file.currency)}</p>
        </div>
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        {q.options.map((o) => (
          <Button key={o.choice} size="sm" variant="outline" disabled={busy} onClick={() => onChoose(q, o)} className="cursor-pointer text-xs">
            {o.label}
          </Button>
        ))}
      </div>
    </section>
  );
}

/** The cards on the owner's Financial Metrics section: Zoho Books insights, plus the latest uploaded finance file
 *  (compared with Zoho Books for the same period; when they disagree or it is unclear, the owner is asked). */
export default function FinanceCards({ organizationId, refreshKey }: { organizationId: string; refreshKey?: string | null }) {
  const [data, setData] = useState<Overview | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [tick, setTick] = useState(0); // bumping this asks the server for the cards again

  useEffect(() => {
    if (!organizationId) return;
    let live = true;
    (async () => {
      try {
        const res = await fetch(`${API_URL}/finance/overview?organization_id=${organizationId}`, { headers: { ...getAuthHeaders() } });
        const body = res.ok ? ((await res.json()) as Overview) : null;
        if (live) setData(body);
      } catch {
        if (live) setData(null);
      }
    })();
    return () => {
      live = false;
    };
  }, [organizationId, refreshKey, tick]);

  const send = useCallback(async (path: string, init: RequestInit) => {
    setBusy(true);
    setProblem(null);
    try {
      const res = await fetch(`${API_URL}/finance/${path}?organization_id=${organizationId}`, {
        ...init,
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (res.status === 409) setTick((t) => t + 1); // a newer file arrived: show its question instead
        throw new Error(typeof body.detail === "string" ? body.detail : "Your choice was not saved. Try again.");
      }
      setData(body as Overview);
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "Your choice was not saved. Try again.");
    } finally {
      setBusy(false);
    }
  }, [organizationId]);

  const choose = (q: Question, o: Question["options"][number]) =>
    void send("choices", { method: "POST", body: JSON.stringify({ metric: q.metric, choice: o.choice, scope: o.scope, file_key: data?.file?.file_key }) });
  const change = (card: Card) => void send(`choices/${card.id.replace(/^file_/, "")}`, { method: "DELETE" });

  if (!data?.available) return null;
  const file = data.file;
  const questions = file?.questions ?? [];

  return (
    <div className="space-y-3">
      {data.summary && <p className="text-sm" role="status">{data.summary}</p>}

      {questions.map((q) => <QuestionView key={q.metric} q={q} busy={busy} onChoose={choose} />)}
      {busy && <p className="flex items-center gap-2 text-xs text-text-muted" role="status"><Loader2 className="h-3 w-3 animate-spin" />Saving your choice…</p>}
      {problem && <p role="alert" className="text-sm text-rose-400">{problem}</p>}

      {data.cards.length > 0 && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {data.cards.map((card) => <CardView key={card.id} card={card} currency={data.currency} />)}
        </div>
      )}

      {file && file.cards.length > 0 && (
        <section aria-label="From your uploaded file" className="space-y-2">
          <p className="text-[10px] uppercase tracking-wider text-text-muted">
            From your uploaded file · {file.filename}
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {file.cards.map((card) => <CardView key={card.id} card={card} currency={card.source === "file" ? file.currency : data.currency} onChange={change} />)}
          </div>
        </section>
      )}
    </div>
  );
}
