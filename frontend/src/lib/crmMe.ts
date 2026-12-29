/** The Sales tab of My Day: one salesperson's own CRM, as the backend sends it (`/zoho/crm/me`), and what each number opens.
 *  The backend marks every record (week, month, late, stuck, quiet, still to do today); this file only filters and adds up.
 *  Read-only: nothing here writes to Zoho. */
import {
  byAmount,
  crmFigures,
  crmListFor,
  dealFacts,
  daysFromToday,
  leadFacts,
  money,
  plural,
  sum,
  type CrmActivityRow,
  type CrmData,
  type CrmDeal,
  type CrmLead,
  type CrmList,
} from "@/lib/crm";

export interface MineDeal extends CrmDeal {
  closed_week: boolean;
  closed_month: boolean;
}

export interface MineLead extends CrmLead {
  created_week: boolean;
  created_month: boolean;
}

export interface MineItem extends CrmActivityRow {
  day: string | null;
  age: number | null;
}

export interface MineCall extends MineItem {
  week: boolean;
  month: boolean;
}

/** Something planned for today. `future` means still to do (a later time, or planned and not done yet). */
export interface MinePlan extends MineItem {
  future: boolean;
}

export type MineKpiKey = "calls" | "leads" | "won" | "revenue";
export interface MineKpi {
  week: number;
  month: number;
  days: { day: string; value: number }[];
}

export interface CrmMine {
  state: "live";
  read_at: string | null;
  kpis: Record<MineKpiKey, MineKpi>;
  deals: MineDeal[];
  leads: MineLead[];
  calls: MineCall[];
  meetings: MineItem[];
  plan: MinePlan[];
  stage_order: string[];
  partial: string[];
  unreadable: string[];
}

export type CrmMineView = CrmMine | { state: "off" } | { state: "reconnect" | "error"; message?: string };

/** The four Sales numbers of the existing pack, and the CRM figure that goes with each. */
export const KPI_OF_PACK_KEY: Record<string, MineKpiKey> = { calls_made: "calls", leads_added: "leads", deals_won: "won", revenue_won: "revenue" };

export function mineFigures(m: CrmMine) {
  const asData: CrmData = { state: "live", read_at: m.read_at, deals: m.deals, leads: m.leads, activity: [], stage_order: m.stage_order, sees_team: false, partial: m.partial, unreadable: m.unreadable };
  const base = crmFigures(asData);
  const closing = base.open.filter((d) => {
    const n = daysFromToday(d.close);
    return n !== null && n >= 0 && n <= 7;
  });
  const left = m.plan.filter((p) => p.future);
  return {
    ...base,
    asData,
    closing,
    newThisWeek: m.leads.filter((l) => l.created_week),
    callsLeft: left.filter((p) => p.kind === "call"),
    meetingsLeft: left.filter((p) => p.kind === "meeting"),
    recent: [...m.calls, ...m.meetings].filter((c) => c.age !== null && c.age <= 7).sort((a, b) => b.when.localeCompare(a.when)),
  };
}
export type MineFigures = ReturnType<typeof mineFigures>;

const rows = (list: MineItem[]): CrmActivityRow[] => list.map(({ kind, title, about, when }) => ({ kind, title, about, when }));
const label = (c: MineItem) => `${c.kind === "meeting" ? "Meeting" : "Call"}: ${c.title || "no subject"}${c.about ? ` with ${c.about}` : ""}`;

/** What a tapped number opens. `kind` is: calls:week|month, leads:week|month, won:week|month, revenue:week|month, closing, new,
 *  activity, plan, or one the owner box knows too (open, late, stuck, quiet, stage:<name>). */
export function mineListFor(kind: string, m: CrmMine, f: MineFigures): CrmList {
  const [k, arg] = [kind.split(":")[0], kind.split(":").slice(1).join(":")];
  const period = arg === "month" ? "month" : "week";
  const when = period === "month" ? "this month" : "this week";
  const deals = (title: string, list: CrmDeal[], ask: string, more: string[] = []): CrmList => ({
    title, sub: `${plural(list.length, "deal")} · ${money(sum(list))}`, deals: byAmount(list), ask, facts: dealFacts(list, more),
  });
  switch (k) {
    case "calls": {
      const list = m.calls.filter((c) => (period === "month" ? c.month : c.week));
      return {
        title: `Calls made ${when}`, sub: plural(list.length, "call"), activity: rows(list),
        ask: `I made ${plural(list.length, "call")} ${when}. How can I make my calls count more?`,
        facts: [plural(list.length, "call"), ...list.slice(0, 3).map(label)],
      };
    }
    case "leads": {
      const list = m.leads.filter((l) => (period === "month" ? l.created_month : l.created_week));
      return { title: `New leads ${when}`, sub: plural(list.length, "lead"), leads: list, leadDate: "created", ask: "Which of my new leads should I call first, and what should I say?", facts: leadFacts(list) };
    }
    case "won":
    case "revenue": {
      const list = m.deals.filter((d) => d.status === "won" && (period === "month" ? d.closed_month : d.closed_week));
      return deals(k === "won" ? `Deals won ${when}` : `Revenue won ${when}`, list, "What helped me win these deals, and how do I win more like them?");
    }
    case "closing":
      return deals("Closing in the next 7 days", f.closing, "Which of the deals closing this week are most likely to close, and what should I do to close them?");
    case "new":
      return { title: "New leads this week", sub: plural(f.newThisWeek.length, "lead"), leads: f.newThisWeek, leadDate: "created", ask: "Which of my new leads should I call first, and what should I say?", facts: leadFacts(f.newThisWeek) };
    case "activity":
      return { title: "Calls & meetings, last 7 days", sub: `${plural(f.recent.filter((r) => r.kind === "call").length, "call")} · ${plural(f.recent.filter((r) => r.kind === "meeting").length, "meeting")}`, activity: rows(f.recent), ask: "Which of my recent calls and meetings need a follow-up from me?", facts: f.recent.slice(0, 5).map(label) };
    case "plan": {
      const list = [...m.plan].sort((a, b) => a.when.localeCompare(b.when));
      return { title: "Today's calls and meetings", sub: `${plural(f.callsLeft.length, "call")} and ${plural(f.meetingsLeft.length, "meeting")} still to go`, activity: rows(list), ask: "Help me plan the rest of my day.", facts: list.slice(0, 6).map(label) };
    }
    default: {
      // open, late, stuck, quiet, stage:<name>: the same lists as the owner's CRM box
      return crmListFor(kind, f.asData, f);
    }
  }
}

/** The lines under "My sales week", worked out from the records. */
export function weekLines(m: CrmMine, f: MineFigures): string[] {
  const calls = m.kpis.calls.week;
  const dayOfWeek = (new Date().getDay() + 6) % 7; // Monday is 0: this week so far is Monday to today
  const sameDaysLastWeek = m.calls.filter((c) => c.age !== null && c.age >= 7 && c.age <= 7 + dayOfWeek).length;
  const diff = calls - sameDaysLastWeek;
  const lines: string[] = [];
  lines.push(
    calls === 0 && sameDaysLastWeek === 0
      ? "No calls logged yet this week."
      : `You made ${plural(calls, "call")} this week so far${diff === 0 ? ", level with the same days last week." : diff > 0 ? `, ${diff} more than the same days last week.` : `, ${-diff} fewer than the same days last week.`}`,
  );
  if (f.closing.length) lines.push(`${plural(f.closing.length, "deal")} ${f.closing.length === 1 ? "is" : "are"} due to close in the next 7 days, worth ${money(sum(f.closing))}.`);
  if (f.late.length) lines.push(`${plural(f.late.length, "deal")} ${f.late.length === 1 ? "is" : "are"} late. The oldest is “${[...f.late].sort((a, b) => (a.close || "").localeCompare(b.close || ""))[0].name}”.`);
  if (f.quiet.length) lines.push(`${plural(f.quiet.length, "lead")} ${f.quiet.length === 1 ? "has" : "have"} had no activity for 7+ days.`);
  return lines;
}
