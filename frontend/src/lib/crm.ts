/** The owner dashboard's CRM box: the records the backend sends, the figures added up from them, and what each number opens.
 *  The backend marks every record (open, won, lost, closing this month, past the closing date, no change for 14+ days,
 *  new lead, quiet lead) with the same rules Let's Talk uses; this file only filters and adds up. Read-only. */
import { formatMoney } from "@/lib/money";

export const CRM_CURRENCY = "INR"; // shown in rupees: ₹ always, "L" from 1 lakh, "Cr" from 1 crore

export interface CrmDeal {
  id: string;
  name: string;
  company: string;
  owner: string;
  amount: number;
  stage: string;
  probability: number | null;
  status: "open" | "won" | "lost";
  close: string | null;
  changed: string | null;
  this_month: boolean;
  past_due: boolean;
  stuck: boolean;
}

export interface CrmLead {
  id: string;
  name: string;
  company: string;
  status: string;
  source: string;
  owner: string;
  created: string | null;
  last_activity: string | null;
  is_new: boolean;
  quiet: boolean;
}

export interface CrmActivity {
  kind: "call" | "meeting";
  title: string;
  about: string;
  owner: string;
  when: string;
}

export interface CrmData {
  state: "live";
  read_at: string | null;
  deals: CrmDeal[];
  leads: CrmLead[];
  activity: CrmActivity[];
  stage_order: string[];
  sees_team: boolean;
  partial: string[];
  unreadable: string[];
}

export type CrmView = CrmData | { state: "off" } | { state: "reconnect" | "error"; message?: string };

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const sum = (rows: CrmDeal[]) => rows.reduce((t, d) => t + d.amount, 0);
export const money = (n: number) => formatMoney(n, CRM_CURRENCY);

/** The chart colours of the current look, in the order stages and people use them. */
export const CRM_COLORS = ["--c-blue", "--c-purple", "--c-orange", "--c-pink", "--c-green", "--c-yellow", "--c-coral"];
export const crmColor = (i: number) => `var(${CRM_COLORS[i % CRM_COLORS.length]})`;

export interface CrmTeamPerson {
  name: string;
  deals: CrmDeal[];
  leads: number;
}

export function crmFigures(data: CrmData) {
  const open = data.deals.filter((d) => d.status === "open");
  const won = data.deals.filter((d) => d.status === "won");
  const lost = data.deals.filter((d) => d.status === "lost");
  const stages = [...new Set([...data.stage_order, ...open.map((d) => d.stage || "(blank)")])].map((name) => ({
    name,
    rows: open.filter((d) => (d.stage || "(blank)") === name),
  }));
  const names = [...new Set([...open.map((d) => d.owner), ...data.leads.map((l) => l.owner)].filter(Boolean))];
  const team: CrmTeamPerson[] = names
    .map((name) => ({ name, deals: open.filter((d) => d.owner === name), leads: data.leads.filter((l) => l.owner === name).length }))
    .sort((a, b) => sum(b.deals) - sum(a.deals));
  const decided = won.length + lost.length;
  return {
    open,
    won,
    lost,
    month: open.filter((d) => d.this_month),
    late: open.filter((d) => d.past_due),
    stuck: open.filter((d) => d.stuck),
    fresh: data.leads.filter((l) => l.is_new),
    quiet: data.leads.filter((l) => l.quiet),
    stages,
    team,
    rate: decided ? Math.round((won.length / decided) * 100) : 0,
  };
}
export type CrmFigures = ReturnType<typeof crmFigures>;

// ---- what a number opens: the records behind it, and the question and facts for Let's Talk ----

/** A call or meeting row in a pop-up. */
export interface CrmActivityRow {
  kind: "call" | "meeting";
  title: string;
  about: string;
  when: string;
}

export interface CrmList {
  title: string;
  sub: string;
  ask: string;
  facts: string[];
  deals?: CrmDeal[];
  leads?: CrmLead[];
  activity?: CrmActivityRow[];
  /** for a lead list: show "created N days ago" or "last activity N days ago" */
  leadDate?: "created" | "last";
}

export const byAmount = (rows: CrmDeal[]) => [...rows].sort((a, b) => b.amount - a.amount);
const shortDate = (iso: string | null) => (iso ? new Date(`${iso}T12:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" }) : "no date");

export function dealFacts(rows: CrmDeal[], more: string[] = []): string[] {
  return [
    `${plural(rows.length, "deal")} worth ${money(sum(rows))}`,
    ...byAmount(rows).slice(0, 3).map((d) => `${d.company || d.name}: ${money(d.amount)}, ${d.stage}${d.status === "open" && d.close ? `, closes ${shortDate(d.close)}` : ""}`),
    ...more,
  ];
}

export function leadFacts(rows: CrmLead[]): string[] {
  return [plural(rows.length, "lead"), ...rows.slice(0, 3).map((l) => `${l.name}${l.company ? `, ${l.company}` : ""}: ${l.status || "no status"}${l.source ? `, from ${l.source}` : ""}`)];
}

/** `kind` is what was tapped: open, month, won, lost, fresh, winrate, late, stuck, quiet, stage:<name>, person:<name>, lstatus:<status>. */
export function crmListFor(kind: string, data: CrmData, f: CrmFigures): CrmList {
  const [k, ...rest] = kind.split(":");
  const arg = rest.join(":");
  const deals = (title: string, rows: CrmDeal[], ask: string, more: string[] = []): CrmList => ({
    title,
    sub: `${plural(rows.length, "deal")} · ${money(sum(rows))}`,
    deals: byAmount(rows),
    ask,
    facts: dealFacts(rows, more),
  });
  const leads = (title: string, rows: CrmLead[], ask: string, leadDate: "created" | "last"): CrmList => ({
    title,
    sub: plural(rows.length, "lead"),
    leads: rows,
    leadDate,
    ask,
    facts: leadFacts(rows),
  });

  switch (k) {
    case "open":
      return deals("Open deals", f.open, "Which of my open deals should I push first this week, and which ones are at risk?", [
        `Closing this month: ${plural(f.month.length, "deal")} worth ${money(sum(f.month))}`,
        `Past the closing date: ${plural(f.late.length, "deal")} worth ${money(sum(f.late))}`,
      ]);
    case "month":
      return deals("Closing this month", f.month, "Which of the deals closing this month are most likely to close, and what should I do this week to close them?");
    case "won":
      return deals("Won deals", f.won, "What do my won deals have in common, and how do I win more like them?");
    case "lost":
      return deals("Lost deals", f.lost, "Why might I be losing these deals, and what should I change to win more?");
    case "winrate": {
      const list = deals("Win rate", [...f.won, ...f.lost], `My win rate is ${f.rate}%. What can I do to raise it?`, [
        `Won: ${plural(f.won.length, "deal")} worth ${money(sum(f.won))}`,
        `Lost: ${plural(f.lost.length, "deal")} worth ${money(sum(f.lost))}`,
      ]);
      return { ...list, sub: `${f.rate}% · ${f.won.length} won, ${f.lost.length} lost` };
    }
    case "fresh":
      return leads("New leads · last 7 days", f.fresh, "Which of my new leads should my team call first, and what should we say?", "created");
    case "stage":
      return deals(arg, f.open.filter((d) => (d.stage || "(blank)") === arg), `What will move my deals in "${arg}" forward?`);
    case "late":
      return deals("Past the closing date", f.late, "These deals are past their closing date. What should I do with each one?");
    case "stuck":
      return deals("No change for 14+ days", f.stuck, "These deals have not changed for 14+ days. Are they still alive, and how do I restart them?");
    case "quiet":
      return leads("No activity for 7+ days", f.quiet, "These leads have had no activity for 7+ days. Which are worth chasing, and how?", "last");
    case "person": {
      const p = f.team.find((x) => x.name === arg);
      return deals(`${arg}'s open deals`, p?.deals || [], `How is ${arg.split(" ")[0]} doing, and where should I help?`, [`${plural(p?.leads || 0, "lead")} in the CRM`]);
    }
    case "lstatus":
      return leads(`Leads: ${arg || "no status"}`, data.leads.filter((l) => (l.status || "") === arg), `What should we do with the leads marked "${arg || "no status"}"?`, "created");
    default:
      return { title: "Records", sub: "", ask: "", facts: [], deals: [] };
  }
}

/** Whole days from `iso` (a date, YYYY-MM-DD) to today; negative when it is in the past. */
export function daysFromToday(iso: string | null, today = new Date()): number | null {
  if (!iso) return null;
  const a = new Date(`${iso}T12:00:00`).getTime();
  const b = new Date(today.getFullYear(), today.getMonth(), today.getDate(), 12).getTime();
  return Math.round((a - b) / 86400000);
}

export { shortDate };

/** "Today, 3:00 PM", "Yesterday", "3 days ago" for a call or meeting time. */
export function whenLabel(iso: string, now = new Date()): string {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return "";
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() - new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime()) / 86400000);
  const time = t.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  if (days === 0) return `Today, ${time}`;
  if (days === 1) return "Yesterday";
  if (days === -1) return `Tomorrow, ${time}`;
  if (days > 1) return `${days} days ago`;
  return t.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

export function agoLabel(iso: string | null, now = new Date()): string {
  if (!iso) return "";
  const mins = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  return hrs < 24 ? `${hrs} hr ago` : `${Math.round(hrs / 24)} days ago`;
}
