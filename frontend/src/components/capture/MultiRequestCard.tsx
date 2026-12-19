"use client";

import { useState } from "react";
import { CalendarClock, CheckCircle2, CheckSquare, HelpCircle, Loader2, TriangleAlert } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import type { MultiRequestItem, MultiRequestResult } from "@/stores/sessionStore";

export interface Member {
  full_name?: string;
  email?: string;
}

/** What the owner decided for one row before pressing the single Confirm button. */
export interface MultiChoice {
  item: MultiRequestItem;
  /** for a task: who does it (from the row itself or from the owner's pick) */
  assignee?: { id?: string; name: string; email?: string | null };
  /** for a meeting: who it is with */
  attendees?: string[];
  /** for a task: the deadline as YYYY-MM-DD, or null when the owner cleared it */
  dueDate?: string | null;
}

const ICON = { task: CheckSquare, meeting: CalendarClock, other: HelpCircle } as const;

function subject(item: MultiRequestItem, myEmail = ""): string {
  if (item.kind === "meeting") return item.attendees.length ? `Meeting with ${item.attendees.join(", ")}. I'll show free times to pick from.` : "Meeting";
  // the person asking is "you", not their email address
  if (item.assignees.length) return `Task for ${item.assignees.map((a) => (myEmail && (a.email || "").toLowerCase() === myEmail ? "you" : a.name)).join(", ")}`;
  return item.kind === "task" ? "Task" : "Not sure yet";
}

function ResultLine({ result }: { result: MultiRequestResult }) {
  const tone = result.state === "failed" ? "text-rose-400" : result.state === "done" ? "text-emerald-400" : result.state === "working" ? "text-amber-400" : "text-text-muted";
  const Icon = result.state === "failed" ? TriangleAlert : result.state === "done" ? CheckCircle2 : result.state === "pick_time" ? CalendarClock : result.state === "working" ? Loader2 : HelpCircle;
  return (
    <p className={`mt-1 flex items-start gap-1.5 text-xs ${tone}`} role="status">
      <Icon className={`mt-0.5 h-3.5 w-3.5 flex-shrink-0 ${result.state === "working" ? "animate-spin" : ""}`} />{result.message}
    </p>
  );
}

/** One confirmation card for a message that held several requests. A row that is missing something (who should do
 *  it, who it is with) asks for it right here; the owner can leave any row out. Nothing happens until Confirm. */
export default function MultiRequestCard({
  items, results, omitted, members, disabled, onConfirm, onFindTime, auto,
}: {
  /** everything was clear: seconds left before it is assigned on its own, and a way to stop it */
  auto?: { left: number; onUndo: () => void };
  items: MultiRequestItem[];
  results?: Record<string, MultiRequestResult>;
  /** requests that did not fit on the card */
  omitted?: number;
  members: Member[];
  disabled: boolean;
  onConfirm: (choices: MultiChoice[]) => void;
  onFindTime: (item: MultiRequestItem, attendees: string[]) => void;
}) {
  const [picked, setPicked] = useState<Record<string, string>>({});   // row id -> member email
  const [left, setLeft] = useState<Record<string, boolean>>({});      // row id -> owner left it out
  const [dues, setDues] = useState<Record<string, string>>({});       // row id -> deadline the owner chose (YYYY-MM-DD, "" = none)
  const confirmed = !!results;
  const myEmail = (useAuth().user?.email || "").toLowerCase();

  // each task starts with the deadline from the message, else the suggested one; the owner can change or clear it
  const dueFor = (item: MultiRequestItem): string => (item.id in dues ? dues[item.id] : (item.due_date || "").slice(0, 10));

  const people = members.filter((m) => m.full_name);
  const personFor = (id: string) => people.find((m) => (m.email || m.full_name) === picked[id]);

  const choiceFor = (item: MultiRequestItem): MultiChoice | null => {
    if (left[item.id]) return null;
    const pick = personFor(item.id);
    if (item.kind === "meeting") {
      // A meeting with someone who could not be found (status needs_answer) never goes ahead with only the others:
      // the owner picks who it is with, or leaves the row out.
      if (item.status === "needs_answer" && !pick) return null;
      const attendees = [...new Set([...item.attendees, ...(pick?.full_name ? [pick.full_name] : [])])];
      return attendees.length ? { item, attendees } : null;
    }
    // a task, or a request I was unsure about that the owner turned into a task by choosing a person
    if (item.assignees.length) return { item, assignee: item.assignees[0], dueDate: dueFor(item) || null };
    if (pick?.full_name) return { item: { ...item, kind: "task" }, assignee: { name: pick.full_name, email: pick.email }, dueDate: dueFor(item) || null };
    return null;
  };

  const choices = items.map(choiceFor).filter((c): c is MultiChoice => c !== null);
  const waiting = items.filter((i) => !left[i.id] && !choiceFor(i));

  return (
    <section role="group" aria-label="Requests found in your message" className="rounded-2xl border-2 border-outline bg-surface p-3">
      <p className="text-sm font-bold">I found {items.length} requests in your message</p>
      {auto && !confirmed ? (
        <div className="mt-0.5 flex flex-wrap items-center gap-2" role="status">
          <p className="text-xs text-text-muted">Everything is clear, so these will be assigned in {Math.max(auto.left, 0)}s.</p>
          <button type="button" onClick={auto.onUndo} className="cursor-pointer rounded-full border border-outline px-2.5 py-0.5 text-xs font-bold hover:bg-surface-light">
            Undo
          </button>
        </div>
      ) : (
        !confirmed && <p className="mt-0.5 text-xs text-text-muted">Nothing is created until you press Confirm.</p>
      )}
      <ol className="mt-2 space-y-2">
        {items.map((item, index) => {
          const Icon = ICON[item.kind];
          const result = results?.[item.id];
          const needs = item.status === "needs_answer";
          return (
            <li key={item.id} className="rounded-xl border border-border bg-surface-light p-2.5">
              <div className="flex items-start gap-2">
                {!confirmed ? (
                  <input
                    type="checkbox"
                    checked={!left[item.id]}
                    onChange={(e) => setLeft((p) => ({ ...p, [item.id]: !e.target.checked }))}
                    aria-label={`Include request ${index + 1}`}
                    className="mt-1 h-4 w-4 cursor-pointer accent-[var(--highlight)]"
                  />
                ) : <Icon className="mt-0.5 h-4 w-4 flex-shrink-0 text-primary" />}
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-semibold">{index + 1}. {item.title}</p>
                  <p className="text-[11px] text-text-muted">{subject(item, myEmail)}</p>
                  {item.description && item.description !== item.title && (
                    <p className="mt-1 line-clamp-3 text-xs text-text-muted" title={item.description}>{item.description}</p>
                  )}
                  {!confirmed && item.kind !== "meeting" && !left[item.id] && (
                    <label className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
                      <span className="text-text-muted">Due</span>
                      <input
                        type="date"
                        value={dueFor(item)}
                        onChange={(e) => setDues((p) => ({ ...p, [item.id]: e.target.value }))}
                        disabled={disabled}
                        aria-label={`Due date for request ${index + 1}`}
                        className="cursor-pointer rounded-lg border border-border bg-surface px-2 py-1 text-xs"
                      />
                      {dueFor(item) && item.due_is_default && !(item.id in dues) && <span className="text-[10px] text-text-muted">suggested: 3 working days</span>}
                      {!dueFor(item) && <span className="text-[10px] text-amber-400">no date: it will show as &quot;no due date&quot; in their To-Do</span>}
                    </label>
                  )}
                  {!confirmed && needs && !left[item.id] && (
                    <div className="mt-1.5">
                      <p className="text-xs text-amber-400">{item.note}</p>
                      <select
                        value={picked[item.id] || ""}
                        onChange={(e) => setPicked((p) => ({ ...p, [item.id]: e.target.value }))}
                        aria-label={item.kind === "meeting" ? "Who is this meeting with?" : "Who should do this?"}
                        className="mt-1 w-full cursor-pointer rounded-lg border border-border bg-surface px-2 py-1 text-xs"
                      >
                        <option value="">{item.kind === "meeting" ? (item.attendees.length ? "Choose who it is with instead…" : "Choose who it is with…") : item.kind === "other" ? "Make it a task for…" : "Choose who should do it…"}</option>
                        {people.map((m) => <option key={m.email || m.full_name} value={m.email || m.full_name}>{m.full_name}</option>)}
                      </select>
                    </div>
                  )}
                  {result && <ResultLine result={result} />}
                  {result?.state === "pick_time" && (
                    <button
                      type="button"
                      disabled={disabled}
                      onClick={() => onFindTime(item, result.attendees?.length ? result.attendees : item.attendees)}
                      className="mt-1 cursor-pointer text-xs underline hover:text-foreground disabled:opacity-50"
                    >
                      Find a time
                    </button>
                  )}
                </div>
              </div>
            </li>
          );
        })}
      </ol>
      {!!omitted && omitted > 0 && (
        <p role="status" className="mt-2 text-xs text-amber-400">
          Your message had {omitted} more request{omitted === 1 ? "" : "s"} than fit here, so {omitted === 1 ? "it was" : "they were"} left out. Send {omitted === 1 ? "it" : "them"} in a new message.
        </p>
      )}
      {!confirmed && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={disabled || choices.length === 0}
            onClick={() => onConfirm(choices)}
            className="inline-flex cursor-pointer items-center gap-2 rounded-full border-2 border-outline bg-highlight px-4 py-1.5 text-sm font-bold text-on-highlight shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:cursor-not-allowed disabled:opacity-50"
          >
            {disabled && <Loader2 className="h-4 w-4 animate-spin" />}Confirm {choices.length === items.length ? "all" : choices.length}
          </button>
          {waiting.length > 0 && <span className="text-xs text-text-muted">{waiting.length} still need{waiting.length === 1 ? "s" : ""} an answer and will wait.</span>}
        </div>
      )}
    </section>
  );
}
