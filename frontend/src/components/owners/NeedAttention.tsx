"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight } from "lucide-react";
import type { BooksSnapshot } from "@/components/owners/BooksFinancials";
import { checkinApi, type TeamPerson } from "@/lib/checkin";
import { openInLetsTalk, type DashboardTalk } from "@/lib/dashboardTalk";
import { formatMoney } from "@/lib/money";

interface Item {
  key: string;
  line: string;
  talk: DashboardTalk;
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function peopleItems(people: TeamPerson[]): Item[] {
  return people.slice(0, 3).map((p) => ({
    key: `pip-${p.email}`,
    line: `${p.name} may need a PIP`,
    talk: {
      title: "A person who is falling behind",
      ask: `${p.name} is falling behind on tasks. Would a performance improvement plan help, and what should I do over the next two weeks?`,
      facts: [
        `${p.name}${p.department ? `, ${p.department}` : ""}${p.manager_name ? `. Manager: ${p.manager_name}` : ""}`,
        `${p.done} of ${p.assigned} tasks finished in the last 30 days (${Math.round(p.completion * 100)}%)`,
        `${plural(p.overdue, "task")} overdue${p.oldest_overdue_days ? `, the oldest ${plural(p.oldest_overdue_days, "day")} late` : ""}`,
        ...(p.blocked ? [`${plural(p.blocked, "task")} blocked`] : []),
        ...(p.stuck ? [`${plural(p.stuck, "task")} with no update for 7+ days`] : []),
        ...p.rca.slice(0, 2),
      ],
    },
  }));
}

/** Money lines from the Zoho Books figures. Every line is a plain comparison of numbers on this card, nothing is guessed.
 *  Sales are compared by pace (this month so far, scaled to the whole month), so the first days of a month never raise a false alarm. */
function moneyItems(s: BooksSnapshot, now = new Date()): Item[] {
  const c = s.currency;
  const m = (v: number) => formatMoney(v, c);
  const out: Item[] = [];

  if (s.payables.total > 0 && s.cash.total < s.payables.total) {
    out.push({
      key: "cash",
      line: `Cash is short for ${m(s.payables.total)} of bills`,
      talk: {
        title: "Cash flow",
        ask: "How is my cash flow right now? Which bills should I pay first, and who should I chase for money, so I am not short in the next 30 days?",
        facts: [
          `Cash now: ${m(s.cash.total)}`,
          `Bills to pay: ${m(s.payables.total)}${s.payables.overdue_count ? `, of which ${m(s.payables.overdue_total)} overdue (${s.payables.overdue_count})` : ""}`,
          `Customers owe you ${m(s.receivables.total)}${s.receivables.overdue_count ? `, ${m(s.receivables.overdue_total)} of it overdue (${s.receivables.overdue_count})` : ""}`,
          `Money received this month: ${m(s.collections.this_month)} (last month ${m(s.collections.last_month)})`,
        ],
      },
    });
  }

  const day = now.getDate();
  const daysInMonth = new Date(now.getFullYear(), now.getMonth() + 1, 0).getDate();
  const pace = day >= 5 ? (s.sales.this_month * daysInMonth) / day : null;
  const salesDown = pace != null && s.sales.last_month > 0 ? Math.round((1 - pace / s.sales.last_month) * 100) : 0;
  const slow = salesDown >= 15;
  const loss = s.profit.this_month < 0;
  if (slow || loss) {
    const line = slow && loss ? `Sales are ${salesDown}% behind last month's pace and this month is a loss` : slow ? `Sales are on pace to be ${salesDown}% below last month` : `This month is a loss of ${m(Math.abs(s.profit.this_month))}`;
    out.push({
      key: "sales",
      line,
      talk: {
        title: slow ? "Sales and losses" : "This month's loss",
        ask: slow && loss
          ? "My sales are behind last month and I am making a loss this month. Show me where the money is going, how I grow sales again, and give me a plan for this week and this month."
          : slow
            ? "My sales are behind last month. What should I do to grow them again? Give me actions for this week and this month."
            : "I am making a loss this month. Show me where the money is going and how I tackle it. Give me a plan for this week and this month.",
        facts: [
          `Sales invoiced this month so far: ${m(s.sales.this_month)} (last month ${m(s.sales.last_month)})`,
          `Spent this month: ${m(s.expenses.this_month)} (last month ${m(s.expenses.last_month)})`,
          `Profit this month (approx.): ${m(s.profit.this_month)}, this year ${m(s.profit.this_fy)}`,
          ...s.expenses.top_categories_this_month.slice(0, 3).map((e) => `Big cost: ${e.category} ${m(e.amount)}`),
        ],
      },
    });
  }
  return out;
}

/** "Need attention": a few short lines from the owner's real people and money data. Tap a line to take it to Let's Talk
 *  (opened with the Dashboard tag, the question and the numbers already in the box). Nothing here changes any data. */
export default function NeedAttention({ organizationId, snapshot }: { organizationId: string; snapshot: BooksSnapshot | null }) {
  const router = useRouter();
  const [team, setTeam] = useState<TeamPerson[]>([]);

  useEffect(() => {
    if (!organizationId) return;
    let alive = true;
    // only an owner may read this list; anyone else (or a failed read) simply gets no people lines
    checkinApi.team(organizationId).then((t) => alive && setTeam(t.people || [])).catch(() => {});
    return () => {
      alive = false;
    };
  }, [organizationId]);

  const items = useMemo(() => [...peopleItems(team), ...(snapshot ? moneyItems(snapshot) : [])], [team, snapshot]);
  if (!items.length) return null;

  return (
    <section aria-label="Need attention" className="rounded-2xl border-2 border-outline bg-surface-light p-3">
      <p className="mb-1 flex items-center gap-2 text-sm font-bold">
        Need attention
        <span className="rounded-full border-2 border-outline bg-highlight px-2 text-xs font-extrabold text-on-highlight">{items.length}</span>
      </p>
      <ul>
        {items.map((it, i) => (
          <li key={it.key} className={i > 0 ? "border-t border-dashed border-outline/40" : ""}>
            <button type="button" onClick={() => openInLetsTalk(router, it.talk)} className="flex w-full cursor-pointer items-center gap-3 rounded-xl px-1.5 py-2.5 text-left text-sm font-bold hover:bg-foreground/5">
              <span className="min-w-0 flex-1 break-words">{it.line}</span>
              <ArrowRight className="h-4 w-4 flex-shrink-0 text-text-muted" aria-hidden />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
