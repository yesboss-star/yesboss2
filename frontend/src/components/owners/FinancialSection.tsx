"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { getAuthHeaders } from "@/lib/utils";
import BooksFinancials, { startBooksConnect, type BooksView } from "@/components/owners/BooksFinancials";
import FinancialMetricsCard from "@/components/owners/FinancialMetricsCard";
import NeedAttention from "@/components/owners/NeedAttention";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

/** The owner dashboard's financial figures, from the best source available:
 *  1. Zoho Books, when the company has connected it (live figures);
 *  2. otherwise the latest financial file the company uploaded;
 *  3. otherwise a message asking to upload one (or connect Zoho Books). */
export default function FinancialSection({ organizationId }: { organizationId: string }) {
  const [view, setView] = useState<BooksView | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [round, setRound] = useState(0); // bumping this asks for a fresh look at Zoho Books
  const polls = useRef(0);
  const load = useCallback(() => setRound((n) => n + 1), []);

  useEffect(() => {
    if (!organizationId) return;
    let live = true;
    (async () => {
      let next: BooksView | null = null;
      try {
        const res = await fetch(`${API_URL}/books/snapshot?organization_id=${organizationId}`, { headers: { ...getAuthHeaders() } });
        // not allowed / not available: behave as if Books is not connected (the uploaded-file view still works)
        next = res.ok ? ((await res.json()) as BooksView) : null;
      } catch {
        next = null;
      }
      if (live) {
        setView(next);
        setLoaded(true);
      }
    })();
    return () => {
      live = false;
    };
  }, [organizationId, round]);

  // While Zoho Books is being read for the first time (or refreshing), look again every few seconds, for at most ~1.5 minutes.
  useEffect(() => {
    if (!view) return;
    const waiting = view.refreshing || (view.connected && !view.snapshot && !view.last_error);
    if (!waiting || polls.current >= 30) return;
    const timer = window.setTimeout(() => {
      polls.current += 1;
      load();
    }, 3000);
    return () => window.clearTimeout(timer);
  }, [view, load]);

  if (!loaded) {
    return (
      <div className="flex items-center gap-2 p-6 text-sm text-text-muted">
        <Loader2 className="h-4 w-4 animate-spin" />Loading...
      </div>
    );
  }

  // "Need attention" sits at the top of Financial Metrics, whichever source the figures come from
  const attention = (
    <div className="px-6 pt-6 empty:hidden">
      <NeedAttention organizationId={organizationId} snapshot={view?.snapshot ?? null} />
    </div>
  );

  if (view && (view.connected || view.needs_org_choice || view.needs_reconnect)) {
    return (
      <>
        {attention}
        <BooksFinancials organizationId={organizationId} view={view} reload={load} />
      </>
    );
  }

  return (
    <>
      {attention}
      <FinancialMetricsCard
        organizationId={organizationId}
        onConnectBooks={view?.configured ? () => startBooksConnect(organizationId, () => { polls.current = 0; load(); }, setNotice) : undefined}
        booksNotice={notice}
      />
    </>
  );
}
