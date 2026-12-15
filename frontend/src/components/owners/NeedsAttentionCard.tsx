"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, Loader2, Sparkles } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui";
import { getAuthHeaders } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

interface Attention {
  name: string;
  email: string;
  department: string;
  reasons: string[];
  actions: string[];
}

interface Watch {
  needs_attention: Attention[];
  recognition: { name: string; note: string }[];
  no_work: string[];
  owner_actions: string[];
  team?: { people?: number; overdue_total?: number };
  note?: string;
}

/**
 * The owner's "needs attention this week" block: up to three people with the plain facts behind each, what to do
 * about it, who did well, and what else to look at. Owners only (the server refuses anyone else).
 */
export default function NeedsAttentionCard({ orgId }: { orgId: string }) {
  const [watch, setWatch] = useState<Watch | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let off = false;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- show the spinner again when the company changes
    setLoading(true);
    fetch(`${API_URL}/reports/performance-watch?organization_id=${encodeURIComponent(orgId)}`, { credentials: "include", headers: getAuthHeaders() })
      .then(async (res) => {
        if (!res.ok) throw new Error("failed");
        const data = await res.json();
        if (!off) { setWatch(data.watch); setFailed(false); }
      })
      .catch(() => { if (!off) setFailed(true); })
      .finally(() => { if (!off) setLoading(false); });
    return () => { off = true; };
  }, [orgId]);

  return (
    <Card className="mb-5 sm:mb-6">
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          <AlertTriangle className="h-4 w-4 text-amber-400" /> Needs attention this week
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {loading ? (
          <p className="flex items-center gap-2 text-sm text-text-muted"><Loader2 className="h-4 w-4 animate-spin" /> Looking at this week&apos;s work…</p>
        ) : failed || !watch ? (
          <p className="text-sm text-text-muted" role="alert">Could not load this just now.</p>
        ) : (
          <>
            {watch.needs_attention.length === 0 ? (
              <p className="text-sm">Nobody stands out this week.</p>
            ) : (
              <ol className="space-y-3" aria-label="People who need attention">
                {watch.needs_attention.map((n, i) => (
                  <li key={n.email} className="rounded-xl border-2 border-outline bg-surface p-3">
                    <p className="text-sm font-bold">{i + 1}. {n.name}{n.department ? <span className="font-normal text-text-muted"> · {n.department}</span> : null}</p>
                    <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">
                      {n.reasons.map((r) => <li key={r}>{r}</li>)}
                    </ul>
                    {n.actions.length > 0 && (
                      <ul className="mt-2 space-y-1 text-sm">
                        {n.actions.map((a) => <li key={a}><span className="font-bold">Suggested:</span> {a}</li>)}
                      </ul>
                    )}
                  </li>
                ))}
              </ol>
            )}

            {watch.recognition.length > 0 && (
              <div>
                <p className="mb-1 flex items-center gap-1.5 text-sm font-bold"><Sparkles className="h-4 w-4 text-emerald-400" /> Worth a thank-you</p>
                <ul className="list-disc space-y-0.5 pl-5 text-sm">
                  {watch.recognition.map((r) => <li key={r.name}>{r.name}: {r.note}</li>)}
                </ul>
              </div>
            )}

            {watch.owner_actions.length > 0 && (
              <div>
                <p className="mb-1 text-sm font-bold">What else to do</p>
                <ul className="list-disc space-y-0.5 pl-5 text-sm">
                  {watch.owner_actions.map((a) => <li key={a}>{a}</li>)}
                </ul>
              </div>
            )}

            {watch.note && <p className="text-xs text-text-muted">{watch.note}</p>}
          </>
        )}
      </CardContent>
    </Card>
  );
}
