"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { CrmMineView } from "@/lib/crmMe";
import { getAuthHeaders } from "@/lib/utils";
import { useZohoStore } from "@/stores/zohoStore";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";
const COULD_NOT_LOAD: CrmMineView = { state: "error", message: "Your CRM could not be loaded just now. Please try again." };

/** One look at this person's own CRM. "hidden" when the server says this person is not in Sales; null when it could not be reached. */
async function fetchMine(refresh: boolean): Promise<CrmMineView | "hidden" | null> {
  try {
    const res = await fetch(`${API_URL}/zoho/crm/me${refresh ? "?refresh=true" : ""}`, { headers: { ...getAuthHeaders() } });
    if (res.status === 403 || res.status === 401 || res.status === 404) return "hidden";
    return res.ok ? ((await res.json()) as CrmMineView) : null;
  } catch {
    return null;
  }
}

/** The signed-in salesperson's own CRM, read-only. Does nothing (and asks nothing) unless `enabled`.
 *  `view` is null while the first look is on its way; `hidden` means the numbers stay as typed by hand. */
export function useCrmMine(enabled: boolean) {
  const [view, setView] = useState<CrmMineView | null>(null);
  const [hidden, setHidden] = useState(false);
  const [round, setRound] = useState(0); // bumped to ask for another look
  const [shown, setShown] = useState(-1); // the look whose answer is on screen
  const force = useRef(false);
  const { connect, connecting } = useZohoStore();

  const refresh = useCallback(() => {
    force.current = true; // skip the few-minutes memory on the server (it ignores this if the CRM was read a moment ago)
    setRound((n) => n + 1);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const fresh = force.current;
    force.current = false;
    (async () => {
      const next = await fetchMine(fresh);
      if (!alive) return;
      if (next === "hidden") setHidden(true);
      else setView((prev) => next ?? prev ?? COULD_NOT_LOAD); // a failed look keeps what was already on screen
      setShown(round);
    })();
    return () => {
      alive = false;
    };
  }, [enabled, round]);

  // quietly look again every few minutes while the tab is open, so the numbers follow what happens in Zoho
  useEffect(() => {
    if (!enabled || hidden) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === "visible") setRound((n) => n + 1);
    }, 5 * 60 * 1000);
    return () => window.clearInterval(id);
  }, [enabled, hidden]);

  // the Zoho sign-in window closes: look again, so the page fills in without a reload
  const wasConnecting = useRef(false);
  useEffect(() => {
    const justClosed = wasConnecting.current && !connecting;
    wasConnecting.current = connecting;
    if (!justClosed) return;
    const t = window.setTimeout(refresh, 0);
    return () => window.clearTimeout(t);
  }, [connecting, refresh]);

  return { view: enabled && !hidden ? view : null, hidden: enabled && hidden, busy: enabled && shown !== round, refresh, connect, connecting };
}
