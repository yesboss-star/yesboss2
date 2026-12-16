"use client";

import { ClipboardList, Target, Wallet } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui";
import { Goals, Money, OwnerList, SPOKEN, TEXT } from "./weeklyReportTypes";

/** "Money": the month's figures from Zoho Books, who owes the most, and expenses that jumped. */
export function MoneyCard({ money }: { money?: Money }) {
  if (!money || money.error) return null;
  return (
    <Card className="mb-5 sm:mb-6">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Wallet className="h-4 w-4 text-primary" /> Money</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {!money.available ? (
          <p className="text-sm text-text-muted">{money.why || "Zoho Books is not connected."}</p>
        ) : (
          <>
            <ul className="grid gap-3 sm:grid-cols-2" aria-label="Money this month">
              {(money.lines || []).map((l) => (
                <li key={l.id} className="rounded-xl border-2 border-outline bg-surface p-3">
                  <p className="text-xs text-text-muted">{l.label}</p>
                  <p className={`mt-1 text-base font-bold leading-tight ${TEXT[l.tone]}`}>
                    {l.display}{SPOKEN[l.tone] && <span className="sr-only"> ({SPOKEN[l.tone]})</span>}
                  </p>
                  <p className="mt-1.5 text-xs text-text-muted">{l.detail}</p>
                </li>
              ))}
            </ul>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <p className="mb-1 text-sm font-bold">Customers with the most overdue</p>
                {(money.unpaid || []).length === 0 ? <p className="text-sm">Nobody owes you anything overdue.</p> : (
                  <ul className="list-disc space-y-0.5 pl-5 text-sm">{money.unpaid!.map((u) => <li key={u.customer}>{u.customer}: {u.display}</li>)}</ul>
                )}
              </div>
              <div>
                <p className="mb-1 text-sm font-bold">Expenses that jumped</p>
                {(money.jumps || []).length === 0 ? <p className="text-sm">{money.jumps_note || "None."}</p> : (
                  <ul className="list-disc space-y-0.5 pl-5 text-sm">{money.jumps!.map((j) => <li key={j.label}>{j.label}: {j.display}</li>)}</ul>
                )}
              </div>
            </div>
            {(money.notes || []).map((n) => <p key={n} className="text-xs text-text-muted">{n}</p>)}
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** "Goals": per open goal, how far along, days left, a finish forecast and what is in the way. */
export function GoalsCard({ goals }: { goals?: Goals }) {
  if (!goals || goals.error) return null;
  return (
    <Card className="mb-5 sm:mb-6">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Target className="h-4 w-4 text-primary" /> Goals
          {!!goals.count && <span className="text-xs font-normal text-text-muted">{goals.at_risk} of {goals.count} at risk</span>}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {!goals.goals || goals.goals.length === 0 ? (
          <p className="text-sm text-text-muted">There are no open goals yet.</p>
        ) : (
          <ul className="space-y-3" aria-label="Open goals">
            {goals.goals.map((g) => (
              <li key={g.id} className="rounded-xl border-2 border-outline bg-surface p-3">
                <p className={`text-sm font-bold ${TEXT[g.tone]}`}>
                  {g.title}{SPOKEN[g.tone] && <span className="sr-only"> ({SPOKEN[g.tone]})</span>}
                  {g.who ? <span className="font-normal text-text-muted"> · {g.who}</span> : null}
                </p>
                {g.percent !== null && (
                  <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-outline/40" role="progressbar"
                    aria-valuenow={g.percent} aria-valuemin={0} aria-valuemax={100} aria-label={`${g.title} progress`}>
                    <div className={`h-full ${g.tone === "bad" ? "bg-red-400" : g.tone === "warn" ? "bg-amber-400" : "bg-emerald-400"}`} style={{ width: `${g.percent}%` }} />
                  </div>
                )}
                <p className="mt-1.5 text-xs text-text-muted">
                  {g.percent !== null ? `${g.percent}% done (${g.done} of ${g.total} tasks)` : "No tasks yet"}
                  {g.days_left !== null && (g.days_left >= 0 ? ` · ${g.days_left} days left` : ` · ${-g.days_left} days past its date`)}
                </p>
                <p className="mt-1 text-sm">{g.status_line}</p>
                {g.forecast && <p className="mt-1 text-sm"><span className="font-bold">Forecast:</span> {g.forecast}</p>}
                {g.blocker && <p className="mt-1 text-sm"><span className="font-bold">In the way:</span> {g.blocker}</p>}
              </li>
            ))}
          </ul>
        )}
        {!!goals.more && <p className="text-sm text-text-muted">and {goals.more} more open goals</p>}
        {goals.note && <p className="text-xs text-text-muted">{goals.note}</p>}
      </CardContent>
    </Card>
  );
}

/** "Waiting on you": goals to sign off, access requests, escalations, the owner's own tasks, meetings without minutes. */
export function OwnerListCard({ owner }: { owner?: OwnerList }) {
  if (!owner || owner.error) return null;
  return (
    <Card className="mb-5 sm:mb-6">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <ClipboardList className="h-4 w-4 text-primary" /> Waiting on you
          {!!owner.total && <span className="text-xs font-normal text-text-muted">{owner.total} item{owner.total === 1 ? "" : "s"}</span>}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {!owner.groups || owner.groups.length === 0 ? (
          <p className="text-sm">Nothing is waiting on you right now.</p>
        ) : owner.groups.map((g) => (
          <div key={g.id}>
            <p className={`mb-1 text-sm font-bold ${TEXT[g.tone]}`}>{g.label} ({g.count})</p>
            <ul className="list-disc space-y-0.5 pl-5 text-sm">{g.items.map((i) => <li key={i}>{i}</li>)}</ul>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
