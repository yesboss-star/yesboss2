"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AlertTriangle, Link2, Loader2, RefreshCw, TrendingDown, TrendingUp } from "lucide-react";
import { Button } from "@/components/ui";
import { InlineConfirm } from "@/components/ui/InlineConfirm";
import { changePct, formatExact, formatMoney } from "@/lib/money";
import { getAuthHeaders } from "@/lib/utils";
import FinanceCards from "@/components/owners/FinanceCards";
import { openInLetsTalk, type DashboardTalk } from "@/lib/dashboardTalk";
import { AskMark, ASK_BOX, askProps } from "@/components/owners/askBox";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

export interface BooksSnapshot {
  currency: string | null;
  as_of: string;
  fiscal_year_start: string;
  receivables: {
    total: number; open_count: number; overdue_total: number; overdue_count: number;
    aging: { not_due: number; d1_30: number; d31_60: number; d61_90: number; d90_plus: number };
    top_overdue: { customer: string; amount: number }[];
  };
  payables: { total: number; open_count: number; overdue_total: number; overdue_count: number };
  sales: { this_month: number; last_month: number; this_fy: number };
  collections: { this_month: number; last_month: number };
  expenses: { this_month: number; last_month: number; this_fy: number; top_categories_this_month: { category: string; amount: number }[] };
  profit: { basis: string; approximate: boolean; this_month: number; last_month: number; this_fy: number };
  cash: { total: number; accounts: { name: string; type: string; balance: number }[] };
  series: { month: string; invoiced: number; collected: number; costs: number; profit: number }[];
  truncated: string[];
  other_currency: Record<string, number>;
  notes: string[];
}

export interface BooksView {
  configured: boolean;
  connected: boolean;
  needs_org_choice: boolean;
  needs_reconnect: boolean;
  books_org: { id: string; name: string; currency: string | null } | null;
  connected_at: string | null;
  fetched_at: string | null;
  last_attempt_at: string | null;
  last_error: string | null;
  stale: boolean;
  refreshing: boolean;
  unavailable: Record<string, string>;
  snapshot: BooksSnapshot | null;
}

/** Opens Zoho's consent screen in a popup and calls `onDone` when the owner closes it. */
export async function startBooksConnect(organizationId: string, onDone: () => void, onError: (message: string) => void) {
  // open the window first, inside the click, so the browser does not treat it as an unwanted popup
  const popup = window.open("", "ZohoBooksAuth", "width=600,height=720,popup=yes");
  try {
    const res = await fetch(`${API_URL}/books/auth-url?organization_id=${organizationId}`, { headers: { ...getAuthHeaders() } });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || !body.url) throw new Error(typeof body.detail === "string" ? body.detail : "Could not start the Zoho Books connection.");
    if (!popup) throw new Error("Your browser blocked the Zoho window. Allow pop-ups for this site and try again.");
    popup.location.href = body.url;
    const timer = window.setInterval(() => {
      if (popup.closed) {
        window.clearInterval(timer);
        onDone();
      }
    }, 500);
  } catch (err) {
    popup?.close();
    onError((err as Error).message);
  }
}

function minutesAgo(iso: string | null): string {
  if (!iso) return "never";
  const mins = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.round(mins / 60);
  return hours < 24 ? `${hours} h ago` : new Date(iso).toLocaleDateString();
}

function Change({ now, before, good }: { now: number; before: number; good: "up" | "down" }) {
  const pct = changePct(now, before);
  if (pct == null || Math.abs(pct) < 0.05) return null;
  const up = pct > 0;
  const positive = (up && good === "up") || (!up && good === "down");
  const Icon = up ? TrendingUp : TrendingDown;
  return (
    <span className={`inline-flex items-center gap-0.5 text-xs ${positive ? "text-emerald-400" : "text-rose-400"}`} title="Compared with last month">
      <Icon className="h-3 w-3" />
      {Math.abs(pct).toFixed(0)}%
    </span>
  );
}

function Tile({ label, value, exact, sub, extra, tone, talk }: { label: string; value: string; exact?: string; sub?: string; extra?: React.ReactNode; tone?: "bad"; talk?: () => void }) {
  return (
    <div className={`rounded-2xl border border-border bg-surface-light p-3 min-w-0 ${talk ? ASK_BOX : ""}`} {...(talk ? askProps(talk, label) : {})}>
      <p className="text-[10px] uppercase tracking-wider text-text-muted">{label}</p>
      <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
        <span className="text-base font-semibold" title={exact}>{value}</span>
        {extra}
      </div>
      {sub && <p className={`mt-0.5 truncate text-[11px] ${tone === "bad" ? "font-semibold text-rose-400" : "text-text-muted"}`}>{sub}</p>}
      {talk && <AskMark />}
    </div>
  );
}

const AGING: { key: keyof BooksSnapshot["receivables"]["aging"]; label: string; colour: string }[] = [
  { key: "not_due", label: "Not due", colour: "#B6F36B" },
  { key: "d1_30", label: "1–30 days late", colour: "#FFD93D" },
  { key: "d31_60", label: "31–60", colour: "#FFB36B" },
  { key: "d61_90", label: "61–90", colour: "#FF7A6B" },
  { key: "d90_plus", label: "90+", colour: "#C9407A" },
];

function monthLabel(key: string): string {
  const [y, m] = key.split("-").map(Number);
  return new Date(y, (m || 1) - 1, 1).toLocaleDateString(undefined, { month: "short" });
}

export function BooksFigures({ s, org }: { s: BooksSnapshot; org: string }) {
  const c = s.currency;
  const money = (v: number) => formatMoney(v, c);
  const exact = (v: number) => formatExact(v, c);
  const agingTotal = Object.values(s.receivables.aging).reduce((a, b) => a + Math.max(b, 0), 0);
  const peak = Math.max(1, ...s.series.flatMap((x) => [x.invoiced, x.costs]));
  const bank = s.cash.accounts.filter((a) => a.type === "bank" || a.type === "cash").length;
  const router = useRouter();
  const talk = (title: string, ask: string, facts: string[]) => () => openInLetsTalk(router, { title, ask, facts } as DashboardTalk);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        <Tile label="Cash" value={money(s.cash.total)} exact={exact(s.cash.total)} sub={bank ? `${bank} bank/cash account${bank > 1 ? "s" : ""}` : "No bank accounts found"}
          talk={talk("Cash", `My cash is ${money(s.cash.total)}. What is going on, and what should I do about it?`, [`Cash now: ${money(s.cash.total)}`, ...s.cash.accounts.slice(0, 4).map((a) => `${a.name}: ${money(a.balance)}`)])} />
        <Tile
          label="Customers owe you"
          value={money(s.receivables.total)}
          exact={exact(s.receivables.total)}
          sub={s.receivables.overdue_count ? `${money(s.receivables.overdue_total)} overdue (${s.receivables.overdue_count})` : "Nothing overdue"}
          tone={s.receivables.overdue_count ? "bad" : undefined}
          talk={talk("Customers owe you", `Customers owe me ${money(s.receivables.total)}${s.receivables.overdue_count ? ` and ${money(s.receivables.overdue_total)} is overdue` : ""}. Who should I chase first, and how?`, [`Customers owe you: ${money(s.receivables.total)} (${s.receivables.open_count} open invoices)`, `Overdue: ${money(s.receivables.overdue_total)} (${s.receivables.overdue_count})`, ...s.receivables.top_overdue.slice(0, 3).map((t) => `${t.customer}: ${money(t.amount)}`)])}
        />
        <Tile
          label="You owe suppliers"
          value={money(s.payables.total)}
          exact={exact(s.payables.total)}
          sub={s.payables.overdue_count ? `${money(s.payables.overdue_total)} overdue (${s.payables.overdue_count})` : "Nothing overdue"}
          talk={talk("You owe suppliers", `I owe suppliers ${money(s.payables.total)}${s.payables.overdue_count ? ` and ${money(s.payables.overdue_total)} is overdue` : ""}. How should I plan paying them?`, [`You owe suppliers: ${money(s.payables.total)} (${s.payables.open_count} open bills)`, `Overdue: ${money(s.payables.overdue_total)} (${s.payables.overdue_count})`, `Cash now: ${money(s.cash.total)}`])}
        />
        <Tile
          label="Profit this month (approx.)"
          value={money(s.profit.this_month)}
          exact={exact(s.profit.this_month)}
          extra={<Change now={s.profit.this_month} before={s.profit.last_month} good="up" />}
          sub={`This year ${money(s.profit.this_fy)}`}
          talk={talk("Profit this month", `Profit this month is ${money(s.profit.this_month)}. What changed, and how do I improve it?`, [`Profit this month (approx.): ${money(s.profit.this_month)} (last month ${money(s.profit.last_month)})`, `Sales invoiced: ${money(s.sales.this_month)}`, `Spent: ${money(s.expenses.this_month)}`, `Profit this year: ${money(s.profit.this_fy)}`])}
        />
        <Tile label="Sales invoiced this month" value={money(s.sales.this_month)} exact={exact(s.sales.this_month)} extra={<Change now={s.sales.this_month} before={s.sales.last_month} good="up" />} sub={`This year ${money(s.sales.this_fy)}`}
          talk={talk("Sales invoiced", `Sales invoiced this month are ${money(s.sales.this_month)} (last month ${money(s.sales.last_month)}). How do I grow them next month?`, [`Sales invoiced this month so far: ${money(s.sales.this_month)}`, `Last month: ${money(s.sales.last_month)}`, `This year: ${money(s.sales.this_fy)}`, `Open invoices: ${s.receivables.open_count}`])} />
        <Tile label="Money received this month" value={money(s.collections.this_month)} exact={exact(s.collections.this_month)} extra={<Change now={s.collections.this_month} before={s.collections.last_month} good="up" />} sub={`Last month ${money(s.collections.last_month)}`}
          talk={talk("Money received", `Money received this month is ${money(s.collections.this_month)} against ${money(s.collections.last_month)} last month. Why, and how do I collect faster?`, [`Received this month: ${money(s.collections.this_month)}`, `Last month: ${money(s.collections.last_month)}`, `Customers owe you: ${money(s.receivables.total)} (${money(s.receivables.overdue_total)} overdue)`])} />
        <Tile label="Spent this month" value={money(s.expenses.this_month)} exact={exact(s.expenses.this_month)} extra={<Change now={s.expenses.this_month} before={s.expenses.last_month} good="down" />} sub="Expenses and supplier bills"
          talk={talk("Spent this month", `I spent ${money(s.expenses.this_month)} this month. Where can I cut without hurting the business?`, [`Spent this month: ${money(s.expenses.this_month)} (last month ${money(s.expenses.last_month)})`, ...s.expenses.top_categories_this_month.slice(0, 5).map((e) => `${e.category}: ${money(e.amount)}`)])} />
        <Tile label="Open invoices" value={String(s.receivables.open_count)} sub={`${s.payables.open_count} open supplier bill${s.payables.open_count === 1 ? "" : "s"}`}
          talk={talk("Open invoices and bills", `I have ${s.receivables.open_count} open invoices and ${s.payables.open_count} open supplier bills. Which ones need action first?`, [`Open invoices: ${s.receivables.open_count} (${money(s.receivables.total)})`, `Open supplier bills: ${s.payables.open_count} (${money(s.payables.total)})`, `Overdue invoices: ${s.receivables.overdue_count}, overdue bills: ${s.payables.overdue_count}`])} />
      </div>

      {agingTotal > 0 && (
        <section className={`rounded-2xl border border-border bg-surface-light p-3 ${ASK_BOX}`}
          {...askProps(talk("How late customers pay", "A lot of the money customers owe me is late. Which customers matter most, and what should I do?", [`Customers owe you: ${money(s.receivables.total)}`, ...AGING.map(({ key, label }) => `${label}: ${money(s.receivables.aging[key])}`), ...s.receivables.top_overdue.slice(0, 3).map((t) => `${t.customer}: ${money(t.amount)} overdue`)]), "How late customer payments are")}>
          <p className="mb-2 text-[10px] uppercase tracking-wider text-text-muted">How late the money customers owe is</p>
          <div className="flex h-3 overflow-hidden rounded-full border border-border">
            {AGING.map(({ key, label, colour }) =>
              s.receivables.aging[key] > 0 ? (
                <div key={key} title={`${label}: ${exact(s.receivables.aging[key])}`} style={{ width: `${(s.receivables.aging[key] / agingTotal) * 100}%`, background: colour }} />
              ) : null
            )}
          </div>
          <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px]">
            {AGING.map(({ key, label, colour }) => (
              <li key={key} className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full" style={{ background: colour }} />
                {label} <strong>{money(s.receivables.aging[key])}</strong>
              </li>
            ))}
          </ul>
          {s.receivables.top_overdue.length > 0 && (
            <div className="mt-3 border-t border-border pt-2">
              <p className="mb-1 text-[10px] uppercase tracking-wider text-text-muted">Most overdue customers</p>
              <ul className="space-y-1 text-sm">
                {s.receivables.top_overdue.map((t) => (
                  <li key={t.customer} className="flex justify-between gap-3">
                    <span className="truncate">{t.customer}</span>
                    <span className="font-semibold" title={exact(t.amount)}>{money(t.amount)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <AskMark />
        </section>
      )}

      <section className={`rounded-2xl border border-border bg-surface-light p-3 ${ASK_BOX}`}
        {...askProps(talk("Last six months", "Look at my last six months of sales against spending. What is the trend, and what should I do to grow?", s.series.map((m) => `${monthLabel(m.month)}: invoiced ${money(m.invoiced)}, spent ${money(m.costs)}, profit ${money(m.profit)}`)), "Last six months")}>
        <div className="mb-2 flex items-center justify-between">
          <p className="text-[10px] uppercase tracking-wider text-text-muted">Last six months</p>
          <p className="flex gap-3 text-[11px]">
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-[#7CC8FF]" />Invoiced</span>
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-[#FF9FD2]" />Spent</span>
          </p>
        </div>
        <div className="flex h-28 items-end gap-2">
          {s.series.map((m) => (
            <div key={m.month} className="flex min-w-0 flex-1 flex-col items-center gap-1" title={`${monthLabel(m.month)}: invoiced ${exact(m.invoiced)}, spent ${exact(m.costs)}, profit ${exact(m.profit)}`}>
              <div className="flex h-20 w-full items-end justify-center gap-0.5">
                <div className="w-1/2 max-w-3 rounded-t bg-[#7CC8FF]" style={{ height: `${Math.max(m.invoiced > 0 ? 4 : 0, (m.invoiced / peak) * 100)}%` }} />
                <div className="w-1/2 max-w-3 rounded-t bg-[#FF9FD2]" style={{ height: `${Math.max(m.costs > 0 ? 4 : 0, (m.costs / peak) * 100)}%` }} />
              </div>
              <span className="text-[10px] text-text-muted">{monthLabel(m.month)}</span>
            </div>
          ))}
        </div>
        <AskMark />
      </section>

      {s.expenses.top_categories_this_month.length > 0 && (
        <section className={`rounded-2xl border border-border bg-surface-light p-3 ${ASK_BOX}`}
          {...askProps(talk("Biggest expenses", "These are my biggest costs this month. Where can I save?", s.expenses.top_categories_this_month.map((e) => `${e.category}: ${money(e.amount)}`)), "Biggest expenses this month")}>
          <p className="mb-2 text-[10px] uppercase tracking-wider text-text-muted">Biggest expenses this month</p>
          <ul className="space-y-1.5">
            {s.expenses.top_categories_this_month.map((e) => (
              <li key={e.category} className="text-sm">
                <div className="flex justify-between gap-3">
                  <span className="truncate">{e.category}</span>
                  <span className="font-semibold" title={exact(e.amount)}>{money(e.amount)}</span>
                </div>
                <div className="mt-0.5 h-1.5 rounded-full bg-border">
                  <div className="h-full rounded-full bg-[#FF9FD2]" style={{ width: `${Math.min(100, (e.amount / Math.max(1, s.expenses.top_categories_this_month[0].amount)) * 100)}%` }} />
                </div>
              </li>
            ))}
          </ul>
          <AskMark />
        </section>
      )}

      {s.notes.length > 0 && (
        <ul className="space-y-1 text-xs text-text-muted">
          {s.notes.map((n) => (
            <li key={n}>• {n}</li>
          ))}
        </ul>
      )}
      <p className="text-[11px] text-text-muted">
        Profit here is invoiced sales minus expenses and supplier bills, so it can differ from the profit and loss report your accountant prepares. Figures are from {org}, in {c || "its own currency"}.
      </p>
    </div>
  );
}

/** The Zoho Books version of the Financial Metrics card: connection states, live figures, refresh and disconnect. */
export default function BooksFinancials({ organizationId, view, reload }: { organizationId: string; view: BooksView; reload: () => void }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [choices, setChoices] = useState<{ id: string; name: string; currency: string | null }[] | null>(null);

  const call = async (path: string, init?: RequestInit) => {
    const res = await fetch(`${API_URL}/books/${path}${path.includes("?") ? "&" : "?"}organization_id=${organizationId}`, {
      ...init,
      headers: { ...getAuthHeaders(), ...(init?.headers || {}) },
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "That did not work. Please try again.");
    return body;
  };

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem(null);
    try {
      await work();
      reload();
    } catch (err) {
      setProblem((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!view.needs_org_choice) return;
    let live = true;
    call("orgs")
      .then((b) => live && setChoices(b.organizations || []))
      .catch((e) => live && setProblem((e as Error).message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.needs_org_choice, organizationId]);

  const reconnect = () => startBooksConnect(organizationId, reload, setProblem);

  if (view.needs_org_choice) {
    return (
      <div className="space-y-3 p-6">
        <p className="text-sm">Zoho is connected. Which Zoho Books organization is this company?</p>
        {!choices ? (
          <div className="flex items-center gap-2 text-sm text-text-muted"><Loader2 className="h-4 w-4 animate-spin" />Loading your Zoho Books organizations…</div>
        ) : (
          <ul className="space-y-2">
            {choices.map((o) => (
              <li key={o.id}>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => run(() => call("select-org", { method: "POST", body: JSON.stringify({ books_org_id: o.id }) }))}
                  className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-2xl border-2 border-outline bg-surface px-4 py-2.5 text-left text-sm font-semibold hover:bg-surface-light disabled:opacity-60"
                >
                  <span className="truncate">{o.name}</span>
                  <span className="text-xs font-medium text-text-muted">ID {o.id}{o.currency ? ` · ${o.currency}` : ""}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {problem && <p role="alert" className="text-sm text-rose-400">{problem}</p>}
      </div>
    );
  }

  const s = view.snapshot;
  const readingFirstTime = view.connected && !s;

  return (
    <div className="space-y-3 p-6">
      {view.needs_reconnect && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-2xl border-2 border-outline bg-rose-500/10 px-4 py-2 text-sm">
          <AlertTriangle className="h-4 w-4 flex-shrink-0 text-rose-400" />
          <span className="flex-1">Zoho Books needs to be connected again. {s ? `Showing figures from ${minutesAgo(view.fetched_at)}.` : ""}</span>
          <Button size="sm" onClick={reconnect} className="cursor-pointer"><Link2 className="h-3 w-3" />Reconnect</Button>
        </div>
      )}
      {!view.needs_reconnect && view.last_error && (
        <p role="status" className="rounded-2xl border border-border bg-surface-light px-4 py-2 text-xs text-text-muted">
          The last refresh did not work: {view.last_error} {s ? `Showing the figures from ${minutesAgo(view.fetched_at)}.` : ""}
        </p>
      )}

      {readingFirstTime ? (
        <div className="flex items-center gap-2 py-6 text-sm text-text-muted" role="status">
          <Loader2 className="h-4 w-4 animate-spin" />Reading your Zoho Books… this takes a few seconds.
        </div>
      ) : s ? (
        <>
          {/* the insight cards, and the uploaded file's figures with the "which number?" question when they clash */}
          <FinanceCards organizationId={organizationId} refreshKey={view.fetched_at} />
          <BooksFigures s={s} org={view.books_org?.name || "Zoho Books"} />
        </>
      ) : null}

      {problem && <p role="alert" className="text-sm text-rose-400">{problem}</p>}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
        <span className="text-[11px] text-text-muted">
          Zoho Books · {view.books_org?.name || "organization"} · {view.refreshing ? "refreshing…" : view.fetched_at ? `synced ${minutesAgo(view.fetched_at)}` : "not synced yet"}
        </span>
        <span className="flex items-center gap-2">
          <Button size="sm" variant="outline" disabled={busy || view.refreshing} onClick={() => run(() => call("sync", { method: "POST" }))} className="cursor-pointer text-xs">
            {busy || view.refreshing ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}Refresh
          </Button>
          <InlineConfirm
            label="Disconnect"
            warning="This stops the Zoho Books figures. Your Zoho data is not changed."
            onConfirm={() => void run(() => call("disconnect", { method: "POST" }))}
            trigger={(arm) => (
              <button type="button" onClick={arm} className="cursor-pointer text-xs text-text-muted underline hover:text-foreground">
                Disconnect
              </button>
            )}
          />
        </span>
      </div>
    </div>
  );
}
