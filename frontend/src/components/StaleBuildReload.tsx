"use client";

import { useEffect } from "react";

const GUARD = "yb_chunk_reload";

/** A tab that was open during a deploy asks for script files of the old build, which no longer exist. Instead of a broken
 *  screen that needs a cache clear, reload once to pick up the new build. A second failure within a minute is left alone, so a
 *  genuinely broken page cannot reload in a loop. */
export function StaleBuildReload() {
  useEffect(() => {
    const looksStale = (text: unknown) => /ChunkLoadError|Loading chunk [\w-]+ failed|Loading CSS chunk|Failed to fetch dynamically imported module|error loading dynamically imported module/i.test(String(text || ""));
    const reloadOnce = () => {
      try {
        const last = Number(sessionStorage.getItem(GUARD) || 0);
        if (Date.now() - last < 60_000) return;
        sessionStorage.setItem(GUARD, String(Date.now()));
      } catch { /* storage unavailable: reload anyway */ }
      window.location.reload();
    };
    const onError = (e: ErrorEvent) => { if (looksStale(e.message) || looksStale(e.error?.name) || looksStale(e.error?.message)) reloadOnce(); };
    const onRejection = (e: PromiseRejectionEvent) => { if (looksStale(e.reason?.name) || looksStale(e.reason?.message) || looksStale(e.reason)) reloadOnce(); };
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);
    return () => {
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
    };
  }, []);
  return null;
}
