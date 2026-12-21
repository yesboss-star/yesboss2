"use client";

import { useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { Button, Card } from "@/components/ui";
import { ApiProblem, askForSuggestion } from "@/lib/employeeDashboard";
import type { WidgetProps } from "./registry";

const MESSAGES: Record<string, string> = {
  suggested: "Sent. Your manager will decide whether to switch your dashboard.",
  too_soon: "A suggestion is already waiting for your manager.",
  no_documents: "Upload a document that shows your work (in your profile) and try again.",
  nothing_to_suggest: "Your documents do not point to a specific dashboard, so nothing changes.",
  already_that: "Your dashboard already fits your documents.",
  manual: "Your manager chose your dashboard by hand, so it stays as it is.",
  rejected_before: "Your manager already said no to that dashboard.",
};

/** What the AI thinks of this person's dashboard. It is only ever a suggestion; the owner decides. */
export default function SuggestionWidget({ home, reload }: WidgetProps) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const waiting = home.suggestion;

  const ask = async () => {
    setBusy(true);
    setMessage("");
    try {
      const out = await askForSuggestion();
      setMessage(MESSAGES[out.status] ?? "Done.");
      if (out.status === "suggested") reload();
    } catch (e) {
      setMessage(e instanceof ApiProblem ? e.message : "Could not do that right now. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  if (waiting) {
    return (
      <Card className="!rounded-2xl !p-4" aria-label="Dashboard suggestion">
        <p className="flex items-start gap-2 text-sm font-medium text-foreground">
          <Sparkles className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--c-purple)" }} />
          <span>
            Based on your documents, the <span className="font-extrabold">{waiting.pack_label}</span> dashboard may fit you better. It changes only if your manager approves it.
          </span>
        </p>
      </Card>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button variant="ghost" size="sm" onClick={ask} disabled={busy}>
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />} Suggest my dashboard from my documents
      </Button>
      {message && <p role="status" className="text-xs font-bold text-text-muted">{message}</p>}
    </div>
  );
}
