"use client";

import { useEffect, useState } from "react";
import { Activity, Loader2 } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui";
import { getAuthHeaders } from "@/lib/utils";
import NeedsAttentionCard from "./NeedsAttentionCard";
import PulseCard from "./PulseCard";
import { GoalsCard, MoneyCard, OwnerListCard } from "./WeeklySections";
import type { Pulse } from "./weeklyReportTypes";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

/**
 * The owner's weekly view, in order: this week at a glance, money, goals, who needs attention, and what is waiting
 * on the owner. One request feeds all of it except the people list. Owners only (the server refuses anyone else).
 */
export default function WeeklyOwnerReport({ orgId }: { orgId: string }) {
  const [pulse, setPulse] = useState<Pulse | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let off = false;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- show the spinner again when the company changes
    setLoading(true);
    fetch(`${API_URL}/reports/pulse?organization_id=${encodeURIComponent(orgId)}`, { credentials: "include", headers: getAuthHeaders() })
      .then(async (res) => {
        if (!res.ok) throw new Error("failed");
        const data = await res.json();
        if (!off) { setPulse(data.pulse); setFailed(false); }
      })
      .catch(() => { if (!off) setFailed(true); })
      .finally(() => { if (!off) setLoading(false); });
    return () => { off = true; };
  }, [orgId]);

  if (loading || failed || !pulse || pulse.error || pulse.tiles.length === 0) {
    return (
      <>
        <Card className="mb-5 sm:mb-6">
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base"><Activity className="h-4 w-4 text-primary" /> This week at a glance</CardTitle>
          </CardHeader>
          <CardContent>
            {loading ? (
              <p className="flex items-center gap-2 text-sm text-text-muted"><Loader2 className="h-4 w-4 animate-spin" /> Gathering this week&apos;s numbers…</p>
            ) : (
              <p className="text-sm text-text-muted" role="alert">Could not load this just now.</p>
            )}
          </CardContent>
        </Card>
        {!loading && <NeedsAttentionCard orgId={orgId} />}
      </>
    );
  }

  return (
    <>
      <PulseCard pulse={pulse} />
      <MoneyCard money={pulse.sections?.money} />
      <GoalsCard goals={pulse.sections?.goals} />
      <NeedsAttentionCard orgId={orgId} />
      <OwnerListCard owner={pulse.sections?.owner_list} />
    </>
  );
}
