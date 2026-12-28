"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui";
import { getAuthHeaders } from "@/lib/utils";
import { useOrganizationStore } from "@/stores/organizationStore";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

interface CrmStatus {
  configured: boolean;
  connected: boolean;
  company_name: string | null;
  connected_at: string | null;
  is_owner: boolean;
  owner_connected: boolean;
}

async function call<T>(path: string, organizationId: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}/crm/${path}?organization_id=${encodeURIComponent(organizationId)}`, {
    ...init,
    headers: { ...getAuthHeaders() },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again.");
  return body as T;
}

export default function CrmHub() {
  const organizationId = useOrganizationStore((s) => s.organization?.id);
  const [status, setStatus] = useState<CrmStatus | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    if (!organizationId) return;
    call<CrmStatus>("status", organizationId)
      .then((s) => {
        setStatus(s);
        setProblem("");
      })
      .catch((e: Error) => setProblem(e.message));
  }, [organizationId]);

  useEffect(() => {
    load();
  }, [load]);

  const connect = async () => {
    if (!organizationId) return;
    setProblem("");
    // open the window first, inside the click, so the browser does not treat it as an unwanted popup
    const popup = window.open("", "ZohoCrmAuth", "width=600,height=720,popup=yes");
    try {
      const { url } = await call<{ url: string }>("auth-url", organizationId);
      if (!popup) throw new Error("Your browser blocked the Zoho window. Allow pop-ups for this site and try again.");
      popup.location.href = url;
      const timer = window.setInterval(() => {
        if (popup.closed) {
          window.clearInterval(timer);
          load();
        }
      }, 500);
    } catch (e) {
      popup?.close();
      setProblem((e as Error).message);
    }
  };

  const disconnect = async () => {
    if (!organizationId || !window.confirm("Disconnect your Zoho CRM from YesBoss? Nothing in your CRM is changed.")) return;
    setBusy(true);
    try {
      await call("disconnect", organizationId, { method: "POST" });
      load();
    } catch (e) {
      setProblem((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const waitingForOwner = status && !status.connected && !status.is_owner && !status.owner_connected;

  return (
    <div className="mx-auto w-full max-w-2xl space-y-4 p-4 sm:p-6">
      <h1 className="text-2xl font-bold">CRM</h1>

      {problem && (
        <div role="alert" className="flex items-start gap-2 rounded-2xl border border-border bg-surface-light p-3 text-sm">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-500" />
          <span>{problem}</span>
        </div>
      )}

      {!status && !problem && (
        <div className="flex items-center gap-2 text-sm text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" />Loading…
        </div>
      )}

      {status && (
        <div className="space-y-3 rounded-2xl border border-border bg-surface p-4">
          {status.connected ? (
            <>
              <p className="flex items-center gap-2 font-semibold">
                <CheckCircle2 className="h-5 w-5 text-emerald-500" />
                Your Zoho CRM is connected{status.company_name ? ` (${status.company_name})` : ""}
              </p>
              <p className="text-sm text-text-muted">Your deals, leads and follow-ups will appear here in the next update.</p>
              <Button variant="secondary" onClick={disconnect} disabled={busy}>Disconnect</Button>
            </>
          ) : !status.configured ? (
            <p className="text-sm">Zoho is not set up on this server yet.</p>
          ) : waitingForOwner ? (
            <p className="text-sm">Your company owner needs to connect Zoho CRM first. After that you can connect yours.</p>
          ) : (
            <>
              <p className="font-semibold">Connect your own Zoho CRM</p>
              <p className="text-sm text-text-muted">Sign in with your own Zoho CRM account. Only you use this connection.</p>
              <Button onClick={connect}>Connect Zoho CRM</Button>
            </>
          )}
          <p className="flex items-center gap-2 text-xs text-text-muted">
            <ShieldCheck className="h-4 w-4 shrink-0" />
            Read-only: YesBoss cannot add, change or delete anything in your CRM.
          </p>
        </div>
      )}
    </div>
  );
}
