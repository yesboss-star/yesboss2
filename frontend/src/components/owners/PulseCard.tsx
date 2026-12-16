"use client";

import { Activity, ArrowDown, ArrowUp } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui";
import { BORDER, Pulse, SPOKEN, TEXT } from "./weeklyReportTypes";

/**
 * "This week at a glance": cash runway, money owed to you, sales, goals at risk and people needing attention, each
 * with a red / amber / green tone and (from the second week) how it moved, plus what needs the owner.
 */
export default function PulseCard({ pulse }: { pulse: Pulse }) {
  return (
    <Card className="mb-5 sm:mb-6">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <Activity className="h-4 w-4 text-primary" /> This week at a glance
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <ul className="grid grid-cols-2 gap-3 lg:grid-cols-5" aria-label="This week's key numbers">
          {pulse.tiles.map((t) => (
            <li key={t.id} className={`rounded-xl border-2 bg-surface p-3 ${BORDER[t.tone]}`}>
              <p className="text-xs text-text-muted">{t.label}</p>
              <p className={`mt-1 text-base font-bold leading-tight ${TEXT[t.tone]}`}>
                {t.display}
                {SPOKEN[t.tone] && <span className="sr-only"> ({SPOKEN[t.tone]})</span>}
              </p>
              {t.change && (
                <p className={`mt-1 flex items-center gap-1 text-xs ${TEXT[t.change.tone]}`}>
                  {t.change.direction > 0 && <ArrowUp className="h-3 w-3" aria-hidden />}
                  {t.change.direction < 0 && <ArrowDown className="h-3 w-3" aria-hidden />}
                  {t.change.text}
                </p>
              )}
              <p className="mt-1.5 text-xs text-text-muted">{t.detail}</p>
            </li>
          ))}
        </ul>

        <div>
          <p className="mb-1 text-sm font-bold">Needs you this week</p>
          {pulse.needs_you.length === 0 ? (
            <p className="text-sm">Nothing urgent stands out.</p>
          ) : (
            <ul className="list-disc space-y-0.5 pl-5 text-sm">
              {pulse.needs_you.map((n) => <li key={n}>{n}</li>)}
            </ul>
          )}
        </div>

        {!pulse.compared && <p className="text-xs text-text-muted">The arrows appear from next week, once there is a last week to compare with.</p>}
        {pulse.notes.map((n) => <p key={n} className="text-xs text-text-muted">{n}</p>)}
      </CardContent>
    </Card>
  );
}
