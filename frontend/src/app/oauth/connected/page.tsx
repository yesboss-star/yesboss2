"use client";

import { Suspense, useEffect } from "react";
import { useSearchParams } from "next/navigation";
import { AlertTriangle, CheckCircle2 } from "lucide-react";

function Landing() {
  const params = useSearchParams();
  const failed = params.get("status") === "error";
  const message = params.get("message") || "The connection did not work.";

  useEffect(() => {
    // This page is shown inside the OAuth popup after the provider sends the person back.
    // On success, close it automatically; the parent tab detects the close and refreshes the
    // connection status. On a problem, leave it open so the person can read what happened.
    if (!failed && window.opener && window.opener !== window) {
      window.close();
    }
  }, [failed]);

  return (
    <div className="min-h-screen flex flex-col items-center justify-center bg-background p-6">
      {failed ? <AlertTriangle className="w-14 h-14 text-rose-500 mb-4" /> : <CheckCircle2 className="w-14 h-14 text-emerald-500 mb-4" />}
      <h1 className="text-2xl font-bold mb-2">{failed ? "Not connected" : "Connected!"}</h1>
      <p className="text-text-muted text-center max-w-sm">
        {failed ? `${message}. You can close this window and try again from the dashboard.` : "Your account has been connected successfully. You can close this window."}
      </p>
    </div>
  );
}

export default function OAuthConnectedPage() {
  // useSearchParams needs a Suspense boundary on a statically built page
  return (
    <Suspense fallback={null}>
      <Landing />
    </Suspense>
  );
}
