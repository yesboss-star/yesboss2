"use client";

import { useState } from "react";
import { ArrowRight, Check, ChevronDown, Flag, Link2, Loader2, Lock, Users } from "lucide-react";
import { useTaskStore, Task } from "@/stores/taskStore";
import { cn } from "@/lib/utils";
import { useClickOutside } from "@/hooks/useClickOutside";

const AVATAR_COLOURS = ["#FFD93D", "#B6F36B", "#7CC8FF", "#FF9FD2", "#C9A7FF", "#FFB36B"];

/** Whole days from today to the due date (negative = late). null when there is no usable date. */
export function daysUntil(due?: string): number | null {
  if (!due) return null;
  const d = new Date(due);
  if (Number.isNaN(d.getTime())) return null;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  d.setHours(0, 0, 0, 0);
  return Math.round((d.getTime() - today.getTime()) / 86400000);
}

export function isFinished(task: Task) {
  return task.status === "completed" || task.status === "approved";
}

/** Late or due today and not finished. */
export function needsAttention(task: Task) {
  const days = daysUntil(task.due_date);
  return !isFinished(task) && days !== null && days <= 0;
}

/** The email of whoever the task is assigned to first, or "" when nobody owns it yet. */
export function firstAssignee(task: Task): string {
  const raw = (Array.isArray(task.assignee_id) && task.assignee_id[0]) || task.assignee_email || "";
  return String(raw).trim();
}

function dueChip(task: Task): { label: string; tone: "late" | "today" | "plain" } | null {
  const days = daysUntil(task.due_date);
  if (days === null || isFinished(task)) return null;
  if (days < 0) return { label: days === -1 ? "1 day late" : `${-days} days late`, tone: "late" };
  if (days === 0) return { label: "Due today", tone: "today" };
  if (days === 1) return { label: "Tomorrow", tone: "plain" };
  if (days < 7) return { label: `In ${days} days`, tone: "plain" };
  return { label: new Date(task.due_date as string).toLocaleDateString(undefined, { day: "numeric", month: "short" }), tone: "plain" };
}

const STRIPE: Record<string, string> = {
  urgent: "border-l-[#FF7A6B]",
  high: "border-l-[#FF7A6B]",
  medium: "border-l-[#FFD93D]",
  low: "border-l-[#B6F36B]",
};

export interface BoardMember {
  email: string;
  full_name: string;
}

interface Props {
  task: Task;
  /** First name or email prefix of whoever the task is assigned to (shown to people who cannot reassign). */
  assignee: string;
  /** Everyone in the organisation, for the owner's assignee list. */
  members: BoardMember[];
  isOwner: boolean;
  onError: (message: string) => void;
  /** Opens the task's side panel. */
  onOpen: (taskId: string) => void;
  /** Departments to show as tags (the task's own, or its assignee's, plus those of people it is shared with). */
  departments?: string[];
  /** Title of the goal this task belongs to, when the viewer is allowed to see that goal. */
  goalTitle?: string;
  /** "Shared with Asha +1" / "You review this", or null when the task is not shared. */
  sharedLabel?: string | null;
  /** Position in its column, so cards rise in one after another. */
  index?: number;
}

export default function TaskBoardCard({ task, assignee, members, isOwner, onError, onOpen, departments = [], goalTitle, sharedLabel, index = 0 }: Props) {
  const { completeTask, approveTask, updateTask } = useTaskStore();
  const [busy, setBusy] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useClickOutside<HTMLDivElement>(() => setMenuOpen(false), menuOpen);

  const personal = !!task.personal; // "Only for me": nobody else sees it and there is no approval, so finished means done
  const awaiting = task.status === "completed" && !personal;
  const approved = task.status === "approved" || (personal && task.status === "completed");
  const started = task.status === "in_progress";
  const chip = dueChip(task);
  const moves = (task.due_date_history || []).filter((h) => h.from && h.to).length; // deadline moved from one date to another
  const colour = AVATAR_COLOURS[(assignee.charCodeAt(0) || 0) % AVATAR_COLOURS.length];
  const deps = task.dependencies?.length || 0;
  const current = firstAssignee(task);

  /** Runs one change, showing the spinner and reporting a failure instead of throwing it. */
  const run = async (work: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      await work();
    } catch (err) {
      onError((err as Error).message || "Could not update this task.");
    } finally {
      setBusy(false);
    }
  };

  const stop = (e: React.SyntheticEvent) => e.stopPropagation();
  const open = () => onOpen(task.id);

  // Finished work is approved by the owner with the button; anything else is completed with the tick.
  const showTick = !awaiting;

  const options = current && !members.some((m) => m.email.toLowerCase() === current.toLowerCase()) ? [{ email: current, full_name: current }, ...members] : members;

  // Start (a task nobody has begun) or Approve (finished work waiting for the owner)
  const actionClass = "inline-flex cursor-pointer items-center gap-1.5 rounded-full border-2 border-outline px-3 py-0.5 text-sm font-bold transition-all hover:-translate-x-px hover:-translate-y-px disabled:opacity-60 lg:px-3.5 lg:py-1";
  const action =
    !approved && !awaiting && !started ? (
      <button
        type="button"
        disabled={busy}
        onClick={(e) => {
          stop(e);
          void run(() => updateTask(task.id, { status: "in_progress" }));
        }}
        className={cn(actionClass, "bg-surface text-foreground")}
      >
        Start <ArrowRight className="h-3.5 w-3.5" />
      </button>
    ) : awaiting && isOwner ? (
      <button
        type="button"
        disabled={busy}
        onClick={(e) => {
          stop(e);
          void run(() => approveTask(task.id));
        }}
        className={cn(actionClass, "bg-foreground text-background")}
      >
        {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null} Approve <ArrowRight className="h-3.5 w-3.5" />
      </button>
    ) : null;

  return (
    <article
      role="button"
      tabIndex={0}
      aria-label={`Open ${task.title}`}
      onClick={open}
      onKeyDown={(e) => {
        if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          open();
        }
      }}
      style={{ animationDelay: `${Math.min(index, 10) * 40}ms` }}
      className={cn(
        "task-rise relative cursor-pointer rounded-2xl border-[2.5px] border-l-[7px] border-outline bg-surface p-3.5 lg:border-l-[9px] lg:p-4",
        menuOpen && "z-30",
        "shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-0.5 hover:-translate-y-0.5 hover:shadow-[5px_5px_0_var(--shadow-hard)]",
        STRIPE[task.priority] || "border-l-border-light"
      )}
    >
      {showTick && (
        <button
          type="button"
          onClick={(e) => {
            stop(e);
            if (!approved) void run(() => completeTask(task.id));
          }}
          disabled={busy || approved}
          aria-label={approved ? (personal ? "Done" : "Approved") : "Mark as done"}
          title={approved ? (personal ? "Done" : "Approved") : "Mark as done"}
          className={cn(
            "absolute right-2.5 top-2.5 grid h-7 w-7 place-items-center lg:right-3 lg:top-3 lg:h-8 lg:w-8 rounded-full border-[2.5px] border-outline transition-colors",
            approved ? "bg-[#B6F36B] text-[#111] cursor-default" : "cursor-pointer text-transparent hover:bg-[#B6F36B] hover:text-[#111]"
          )}
        >
          {busy ? <Loader2 className="h-4 w-4 animate-spin text-foreground" /> : <Check className="h-4 w-4" />}
        </button>
      )}

      {awaiting && (
        <p className="mb-2 inline-block rounded-lg border-2 border-[#111] bg-[#FFD93D] px-2.5 py-0.5 text-xs font-extrabold text-[#111]">
          {isOwner ? "Needs your OK" : "Waiting for approval"}
        </p>
      )}

      <h3 className={cn("text-base font-bold leading-snug", showTick && "pr-9 lg:pr-10", approved && "line-through opacity-60")}>{task.title}</h3>

      {(departments.length > 0 || goalTitle || sharedLabel || personal) && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {personal && (
            <span title="Only you see this task" className="inline-flex items-center gap-1 rounded-full border-2 border-outline bg-[#C9A7FF] px-2 py-0.5 text-[11px] font-bold leading-tight text-[#111]">
              <Lock className="h-3 w-3 flex-shrink-0" />
              Only for me
            </span>
          )}
          {goalTitle && (
            <span
              title={`Goal: ${goalTitle}`}
              className="inline-flex max-w-full items-center gap-1 rounded-full border-2 border-outline bg-[#FFD93D] px-2 py-0.5 text-[11px] font-bold leading-tight text-[#111]"
            >
              <Flag className="h-3 w-3 flex-shrink-0" />
              <span className="truncate">{goalTitle}</span>
            </span>
          )}
          {departments.slice(0, 2).map((d) => (
            <span key={d} className="rounded-full border-2 border-outline bg-surface-light px-2 py-0.5 text-[11px] font-bold leading-tight">
              {d}
            </span>
          ))}
          {departments.length > 2 && (
            <span title={departments.slice(2).join(", ")} className="rounded-full border-2 border-outline px-2 py-0.5 text-[11px] font-bold leading-tight text-text-muted">
              +{departments.length - 2}
            </span>
          )}
          {sharedLabel && (
            <span className="inline-flex max-w-[11rem] items-center gap-1 rounded-full border-2 border-outline bg-surface-light px-2 py-0.5 text-[11px] font-bold leading-tight">
              <Users className="h-3 w-3 flex-shrink-0" />
              <span className="truncate">{sharedLabel}</span>
            </span>
          )}
        </div>
      )}

      <div className="mt-2.5 flex flex-wrap items-center gap-2 lg:mt-3 lg:gap-2.5">
        {isOwner && !approved ? (
          // The owner can hand the task to anyone, or take it back to "Nobody yet"
          <div ref={menuRef} className="relative mr-auto" onClick={stop} onKeyDown={stop}>
            <button
              type="button"
              disabled={busy}
              aria-haspopup="listbox"
              aria-expanded={menuOpen}
              aria-label={`Assign "${task.title}"`}
              onClick={() => setMenuOpen((v) => !v)}
              className={cn(
                "inline-flex max-w-[11rem] cursor-pointer items-center gap-1.5 rounded-full border-2 border-outline py-0.5 pl-1 pr-2 text-sm font-bold transition-transform hover:-translate-y-px disabled:opacity-60",
                current ? "bg-surface text-foreground" : "bg-[#FF9FD2] text-[#111]"
              )}
            >
              <span
                className={cn("grid h-5 w-5 flex-shrink-0 place-items-center rounded-full border-2 border-outline text-[9px] font-bold text-[#111]", !current && "border-dashed")}
                style={{ background: current ? colour : "transparent" }}
                aria-hidden
              >
                {(assignee[0] || "?").toUpperCase()}
              </span>
              <span className="truncate">{assignee || "Nobody yet"}</span>
              {busy ? <Loader2 className="h-3 w-3 flex-shrink-0 animate-spin" /> : <ChevronDown className="h-3 w-3 flex-shrink-0" />}
            </button>
            {menuOpen && (
              <ul role="listbox" className="task-pop absolute left-0 top-full z-40 mt-1.5 max-h-64 min-w-[13rem] overflow-y-auto rounded-2xl border-[2.5px] border-outline bg-surface p-1.5 shadow-[4px_4px_0_var(--shadow-hard)]">
                {[{ email: "", full_name: "Nobody yet" }, ...options].map((m) => {
                  const selected = m.email.toLowerCase() === current.toLowerCase();
                  return (
                    <li key={m.email || "nobody"} role="option" aria-selected={selected}>
                      <button
                        type="button"
                        onClick={() => {
                          setMenuOpen(false);
                          if (!selected) void run(() => updateTask(task.id, { assignee_id: m.email ? [m.email] : [] }));
                        }}
                        className={cn("flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm font-bold hover:bg-surface-light", selected && "bg-surface-light")}
                      >
                        <span className="min-w-0 flex-1 truncate">{m.full_name || m.email}</span>
                        {selected && <Check className="h-4 w-4 flex-shrink-0" />}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        ) : (
          <span className="mr-auto inline-flex items-center gap-2 text-sm font-semibold">
            <span
              className="grid h-6 w-6 place-items-center rounded-full border-2 border-outline text-[10px] font-bold text-[#111]"
              style={{ background: colour }}
              aria-hidden
            >
              {(assignee[0] || "?").toUpperCase()}
            </span>
            {assignee || "Nobody yet"}
          </span>
        )}
        {deps > 0 && (
          <span className="inline-flex items-center gap-1 text-xs font-bold text-text-muted" title="Depends on other tasks">
            <Link2 className="h-3.5 w-3.5" />
            {deps}
          </span>
        )}
        {chip && (
          <span
            className={cn(
              "rounded-full border-2 border-outline px-2.5 py-0.5 text-xs font-extrabold",
              chip.tone === "late" && "bg-[#FF7A6B] text-[#111]",
              chip.tone === "today" && "bg-[#FFD93D] text-[#111]",
              chip.tone === "plain" && "bg-surface text-foreground"
            )}
          >
            {chip.label}
          </span>
        )}
        {moves >= 2 && (
          <span
            title={`The deadline has been moved ${moves} times`}
            className="rounded-full border-2 border-outline bg-surface px-2 py-0.5 text-xs font-extrabold text-foreground"
          >
            Moved {moves}×
          </span>
        )}
        {/* on a phone the action shares this row, so the card is one row shorter */}
        {action && <span className="lg:hidden">{action}</span>}
      </div>

      {action && <div className="mt-3 hidden justify-end lg:flex">{action}</div>}
    </article>
  );
}
