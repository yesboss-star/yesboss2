"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui";
import { getAuthHeaders } from "@/lib/utils";
import type { Capture, CaptureSuggestion } from "@/stores/captureStore";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

/** The notes' deadline cell was empty. A date, or words like "Ongoing" or "TBD", is the notes' own answer. */
const hasNoDeadline = (s: CaptureSuggestion) => !s.due_date && !(s.due_text || "").trim() && !(s.due_note || "").trim();

const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString() : "no date");

async function call(path: string, method: "GET" | "POST", body?: unknown): Promise<{ capture: Capture }> {
  const res = await fetch(`${API_URL}/captures${path}`, {
    method,
    headers: getAuthHeaders(),
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = "Something went wrong";
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") detail = data.detail;
    } catch {}
    throw Object.assign(new Error(detail), { status: res.status });
  }
  return res.json();
}

/**
 * What the chat shows after it reads meeting notes: who and when it found, and each action item as a
 * task to assign. Nothing is assigned until you press Assign. The notes themselves stay private.
 */
export default function MeetingNotesCard({ captureId, nameFor }: { captureId: string; nameFor: (email: string) => string }) {
  const [capture, setCapture] = useState<Capture | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Items the notes gave no deadline for. This is only an offer ("ask" until you answer): it never holds anything back,
  // so every item that has a date, or an "Ongoing" or "TBD" as written, can be assigned straight away.
  const [deadline, setDeadline] = useState<"ask" | "same" | "each" | "skip">("ask");
  const [pickingSame, setPickingSame] = useState(false);
  const [sameDate, setSameDate] = useState("");
  const [dates, setDates] = useState<Record<string, string>>({});
  // an owner chosen on the card for an item the notes left open (one click on a suggested person)
  const [owners, setOwners] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      setCapture((await call(`/${captureId}`, "GET")).capture);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load these notes");
    }
  }, [captureId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load once when the card appears
    void load();
  }, [load]);

  /** The date to send when this item is assigned: one you set on its card, else (for an item with no deadline in the
   *  notes) the answer to the deadline question. Undefined means "keep the date from the notes", or none. */
  const chosenDate = (s: CaptureSuggestion): string | undefined => {
    if (dates[s.id]) return dates[s.id];
    if (!hasNoDeadline(s)) return undefined;
    return (deadline === "same" ? sameDate : "") || undefined;
  };
  /** What the date field on a card shows: your pick, else the notes' date, else the date for all. */
  const shownDate = (s: CaptureSuggestion): string =>
    dates[s.id] || (s.due_date ? s.due_date.slice(0, 10) : deadline === "same" && hasNoDeadline(s) ? sameDate : "");

  /** Everyone the item is for: the person picked on the card plus the people the notes already named clearly
   *  ("Prince, Krisha" with two Princes on the team: picking the right Prince still keeps Krisha on the task). */
  const everyoneFor = (s: CaptureSuggestion): string[] => {
    const named = s.assignee_emails?.length ? s.assignee_emails : s.assignee_email ? [s.assignee_email] : [];
    return Array.from(new Set([...(owners[s.id] ? [owners[s.id]] : []), ...named].map((e) => e.toLowerCase())));
  };

  const acceptBody = (s: CaptureSuggestion) => {
    const due = chosenDate(s);
    return { ...(due ? { due_date: due } : {}), ...(owners[s.id] ? { assignee_emails: everyoneFor(s) } : {}) };
  };

  const act = async (s: CaptureSuggestion, verb: "accept" | "dismiss") => {
    setBusy(s.id);
    setError(null);
    try {
      setCapture((await call(`/${captureId}/suggestions/${s.id}/${verb}`, "POST", verb === "accept" ? acceptBody(s) : undefined)).capture);
    } catch (e) {
      // 409: it was already handled (in another tab, or by a double click): show how it really stands
      if ((e as { status?: number }).status === 409) await load();
      else setError(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(null);
    }
  };

  const assignAll = async (pending: CaptureSuggestion[]) => {
    setError(null);
    for (const s of pending) {
      setBusy(s.id);
      try {
        setCapture((await call(`/${captureId}/suggestions/${s.id}/accept`, "POST", acceptBody(s))).capture);
      } catch (e) {
        if ((e as { status?: number }).status === 409) {
          await load();   // already assigned elsewhere: refresh the card and carry on with the rest
          continue;
        }
        setError(e instanceof Error ? e.message : "Something went wrong");
        break;
      }
    }
    setBusy(null);
  };

  if (!capture) {
    return error ? (
      <p className="text-xs text-rose-400">{error}</p>
    ) : (
      <p className="text-xs text-text-muted flex items-center gap-1.5">
        <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading the notes…
      </p>
    );
  }

  const pending = capture.suggestions.filter((s) => s.status === "pending");
  const undated = pending.filter(hasNoDeadline);
  // "Sure" = the notes name one clear team member (or you picked one). Everything else waits for a person.
  const isSure = (s: CaptureSuggestion) => !!owners[s.id] || !s.owner_status || s.owner_status === "sure";
  const sure = pending.filter(isSure);
  const open = pending.filter((s) => !isSure(s));
  // The offer to set one date for the items without a deadline; it does not stop anything being assigned
  const offering = deadline === "ask" && undated.length > 0;
  // Once nothing is left waiting: one line saying how it ended
  const accepted = capture.suggestions.filter((s) => s.status === "accepted");
  const skipped = capture.suggestions.filter((s) => s.status === "dismissed");
  const finished = capture.suggestions.length > 0 && pending.length === 0;
  const summary = !accepted.length
    ? "Nothing was assigned: every item was skipped."
    : skipped.length
      ? `${accepted.length} assigned successfully, ${skipped.length} skipped.`
      : accepted.length === 1
        ? "The task is assigned successfully."
        : `All ${accepted.length} tasks are assigned successfully.`;
  const ownersOf = (s: CaptureSuggestion) => {
    const all = s.assignee_emails?.length ? s.assignee_emails : s.assignee_email ? [s.assignee_email] : [];
    if (owners[s.id]) return everyoneFor(s).map(nameFor).join(" and ");
    if (all.length) return all.map(nameFor).join(" and ");
    return s.owner_status ? "nobody yet" : "you";
  };

  return (
    <div className="rounded-2xl bg-surface border border-primary/20 p-4 space-y-3 min-w-[300px] max-w-[460px]" aria-label="Meeting notes">
      <p className="text-[10px] font-semibold uppercase tracking-wider text-primary">Meeting notes · private to you</p>

      {offering && (
        <div className="rounded-xl border border-amber-400/40 bg-amber-400/5 p-3 space-y-2" role="group" aria-label="Deadlines">
          <p className="text-sm text-foreground">
            {undated.length === 1 ? "1 item has" : `${undated.length} items have`} no deadline in the notes, so {undated.length === 1 ? "it" : "they"} will be assigned without a date unless you set one. Every other item keeps the date from the notes.
          </p>
          {pickingSame ? (
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="date"
                value={sameDate}
                onChange={(e) => setSameDate(e.target.value)}
                aria-label="Deadline for all"
                className="rounded-lg border border-border bg-surface-light px-2 py-1 text-sm text-foreground"
              />
              <Button size="sm" disabled={!sameDate} onClick={() => setDeadline("same")} className="cursor-pointer">
                Use this date
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setPickingSame(false)} className="cursor-pointer">
                Back
              </Button>
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" onClick={() => setPickingSame(true)} className="cursor-pointer">
                {undated.length === 1 ? "Set a date" : "Same date for these"}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setDeadline("skip")} className="cursor-pointer">
                No date is fine
              </Button>
            </div>
          )}
        </div>
      )}

      {capture.suggestions.length === 0 ? (
        <p className="text-xs text-text-muted">No clear action items. The notes are saved and you can ask me about them.</p>
      ) : (
        <ul className="space-y-2">
          {capture.suggestions.map((s) => {
            const resolved = s.status === "accepted" || s.status === "dismissed";
            return (
              <li key={s.id} className={`rounded-xl border border-border p-3 space-y-1 ${resolved ? "opacity-60" : ""}`}>
                <p className={`text-sm text-foreground ${s.status === "dismissed" ? "line-through" : ""}`}>{s.title}</p>
                <p className="text-xs text-text-muted">
                  For {ownersOf(s)} · due {chosenDate(s) ? day(`${chosenDate(s)}T00:00:00`) : s.due_date ? day(s.due_date) : "no date"}
                </p>
                {!resolved && !isSure(s) && (
                  <div className="rounded-lg border border-amber-400/40 bg-amber-400/5 p-2 space-y-1.5" role="group" aria-label={`Who owns ${s.title}`}>
                    <p className="text-xs text-foreground">
                      {s.owner_status === "pick" ? "Which one is meant" : "Who should own this"}
                      {s.owner_text ? <span className="text-text-muted"> · the notes say “{s.owner_text}”</span> : null}
                      {s.client_side ? <span className="text-text-muted"> · customer side</span> : null}
                      {s.reason ? <span className="block text-text-muted">{s.reason}</span> : null}
                    </p>
                    {(s.owner_candidates ?? []).length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {(s.owner_candidates ?? []).map((c) => (
                          <Button key={c.email} size="sm" variant="outline" onClick={() => setOwners((prev) => ({ ...prev, [s.id]: c.email }))} className="cursor-pointer">
                            {c.name}
                          </Button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
                {!resolved && isSure(s) && s.client_side && s.owner_status === "sure" && (
                  <p className="text-xs text-text-muted">{s.reason || "Also involves the customer."}</p>
                )}
                {!resolved && s.duplicate_of && (
                  <p className="text-xs text-amber-400">Looks like a task that is already open: “{s.duplicate_of}”. Skip it unless it is new.</p>
                )}
                {!resolved && !s.due_date && s.due_note && (
                  <p className="text-xs text-text-muted">Deadline in the notes: “{s.due_note}” (no fixed date)</p>
                )}
                {/* a date the notes gave is fixed (it is shown above as "due …"); only items without a date get a field */}
                {!resolved && !s.due_date && (
                  <input
                    type="date"
                    value={shownDate(s)}
                    onChange={(e) => setDates((prev) => ({ ...prev, [s.id]: e.target.value }))}
                    aria-label={`Deadline for ${s.title}`}
                    className="rounded-lg border border-border bg-surface-light px-2 py-1 text-xs text-foreground"
                  />
                )}
                {s.status === "accepted" ? (
                  <p className="text-xs text-emerald-400 flex items-center gap-1">
                    <Check className="h-3.5 w-3.5" /> Assigned
                  </p>
                ) : s.status === "dismissed" ? (
                  <p className="text-xs text-text-muted">Skipped</p>
                ) : (
                  <div className="flex gap-2 pt-1">
                    <Button size="sm" disabled={busy !== null} onClick={() => act(s, "accept")} className="cursor-pointer">
                      {busy === s.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />} {isSure(s) ? "Assign" : "Assign to me"}
                    </Button>
                    <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => act(s, "dismiss")} className="cursor-pointer">
                      <X className="h-3.5 w-3.5" /> Skip
                    </Button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {sure.length > 0 && pending.length > 1 && (
        <div className="space-y-1">
          <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => assignAll(sure)} className="cursor-pointer">
            {open.length ? `Assign the ${sure.length} that are clear` : `Assign all ${sure.length}`}
          </Button>
          {open.length > 0 && <p className="text-xs text-text-muted">{open.length} still need{open.length === 1 ? "s" : ""} a person chosen above.</p>}
        </div>
      )}
      {finished && (
        <p className="text-sm text-emerald-400 flex items-center gap-1.5" role="status">
          <Check className="h-4 w-4" /> {summary}
        </p>
      )}
      {error && (
        <p className="text-xs text-rose-400" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
