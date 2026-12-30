"use client";

import { ArrowLeft, Building2, Flag, Lock, Plus, Settings2 } from "lucide-react";
import { InlineConfirm } from "@/components/ui/InlineConfirm";
import { cn } from "@/lib/utils";
import { isFinished } from "@/components/TaskBoardCard";
import { goalProgress } from "@/components/tasks/ProgressSection";
import { deptColour } from "@/components/tasks/Pickers";
import type { Goal } from "@/stores/goalStore";
import type { Task } from "@/stores/taskStore";

export type GoalKind = "all" | "long" | "cont" | "short";

/** Continuous goals have their own tab; the rest split into long term and short term. */
export function goalKindOf(goal: Goal): Exclude<GoalKind, "all"> {
  if (goal.duration === "continuous") return "cont";
  return goal.goal_type === "long_term" ? "long" : "short";
}

export const NO_DEPARTMENT = "No department";

/** The department a goal is filed under (goals without one go to "No department"). */
export const goalDept = (goal: Goal) => (goal.department || "").trim() || NO_DEPARTMENT;

const STRIPE: Record<string, string> = {
  urgent: "border-l-[#FF7A6B]",
  high: "border-l-[#FF7A6B]",
  medium: "border-l-[#FFD93D]",
  low: "border-l-[#B6F36B]",
};

const cap = (v?: string) => (v ? v.charAt(0).toUpperCase() + v.slice(1) : "");
const names = (list?: string[]) => (list && list.length ? list.join(", ") : "Nobody yet");

function dueText(goal: Goal): string {
  const raw = goal.due_date || goal.end_date;
  if (raw) {
    const d = new Date(raw);
    if (!Number.isNaN(d.getTime())) return `Due ${d.toLocaleDateString(undefined, { day: "numeric", month: "short" })}`;
  }
  return goal.duration === "continuous" ? "Ongoing" : "No deadline";
}

const tag = "inline-flex max-w-full items-center rounded-full border-2 border-outline bg-surface-light px-2 py-0.5 text-[11px] font-bold leading-tight";
const tagGoal = "inline-flex max-w-full items-center gap-1 rounded-full border-2 border-outline bg-[#FFD93D] px-2 py-0.5 text-[11px] font-bold leading-tight text-[#111]";

function GoalTags({ goal }: { goal: Goal }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      <span className={tagGoal}>{goal.goal_type === "long_term" ? "Long term" : "Short term"}</span>
      <span className={tag}>{goal.duration === "continuous" ? "Continuous" : "One time"}</span>
      {goal.personal ? <span className={cn(tag, "bg-[#C9A7FF] text-[#111]")}>Only for me</span> : goal.department && <span className={tag}>{goal.department}</span>}
      {goal.status === "pending_review" && <span className={cn(tag, "bg-[#C9A7FF] text-[#111]")}>Pending review</span>}
    </div>
  );
}

/** One goal in the list: its title, how far along it is, and who owns it. Pressing it shows the goal's tasks. */
export function GoalCard({ goal, index, onOpen }: { goal: Goal; index: number; onOpen: (id: string) => void }) {
  const pct = Math.min(100, Math.max(0, goalProgress(goal)));
  const c = goal.task_counts;
  return (
    <button
      type="button"
      onClick={() => onOpen(goal.id)}
      aria-label={`Open goal ${goal.title}`}
      style={{ animationDelay: `${Math.min(index, 10) * 50}ms` }}
      className={cn(
        "task-rise block w-full cursor-pointer rounded-2xl border-[2.5px] border-l-[9px] border-outline bg-surface p-4 text-left",
        "shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-0.5 hover:-translate-y-0.5 hover:shadow-[5px_5px_0_var(--shadow-hard)]",
        STRIPE[goal.priority] || "border-l-border-light"
      )}
    >
      <GoalTags goal={goal} />
      <h3 className="mt-2.5 text-lg font-bold leading-snug">{goal.title}</h3>
      {goal.description && <p className="mt-1 line-clamp-2 text-sm text-text-muted">{goal.description}</p>}
      <div className="mt-4 h-2.5 overflow-hidden rounded-full border-2 border-outline bg-background">
        <div className="h-full rounded-full bg-[#B6F36B] transition-[width] duration-1000" style={{ width: `${pct}%` }} />
      </div>
      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-sm font-bold">
        <span>{c && c.total > 0 ? `${c.completed} of ${c.total} tasks done` : "No tasks yet"}</span>
        <span className="text-text-muted">{dueText(goal)}</span>
      </div>
      <p className="mt-2 text-sm text-text-muted">
        Defaulter: <b className="text-foreground">{names(goal.assignee_name)}</b>
      </p>
    </button>
  );
}

/** The header over a single goal's tasks: progress ring, tags, people, and the two things you can do from here. */
export function GoalHeader({
  goal,
  tasks,
  onBack,
  onNewTask,
  onDetails,
  onShare,
}: {
  goal: Goal;
  tasks: Task[];
  onBack: () => void;
  onNewTask: () => void;
  /** the owner's goal details panel; left out for everyone else */
  onDetails?: () => void;
  /** for a goal that is "Only for me": shares it (with its tasks) with the owner. One way: it cannot be made private again. */
  onShare?: () => void;
}) {
  const done = tasks.filter(isFinished).length;
  const doing = tasks.filter((t) => t.status === "in_progress").length;
  const pct = tasks.length ? Math.round((done / tasks.length) * 100) : Math.min(100, Math.max(0, goalProgress(goal)));
  const circumference = 2 * Math.PI * 26;
  return (
    <section className={cn("task-rise glass rounded-3xl border-l-[9px] p-5", STRIPE[goal.priority] || "border-l-border-light")}>
      <button type="button" onClick={onBack} className="mb-3 inline-flex cursor-pointer items-center gap-1.5 text-sm font-bold text-text-muted hover:text-foreground">
        <ArrowLeft className="h-4 w-4" /> All goals
      </button>
      <div className="flex flex-wrap items-center gap-5">
        <svg viewBox="0 0 64 64" className="h-20 w-20 flex-shrink-0" role="img" aria-label={`${pct} percent done`}>
          <circle cx="32" cy="32" r="26" fill="none" strokeWidth="8" className="stroke-surface-light" />
          <circle
            className="task-draw"
            cx="32"
            cy="32"
            r="26"
            fill="none"
            strokeWidth="8"
            strokeLinecap="round"
            stroke="#B6F36B"
            transform="rotate(-90 32 32)"
            strokeDasharray={`${(circumference * pct) / 100} ${circumference}`}
          />
          <text x="32" y="37" textAnchor="middle" fontSize="15" fontWeight="800" fill="currentColor">
            {pct}%
          </text>
        </svg>
        <div className="min-w-[14rem] flex-1">
          <GoalTags goal={goal} />
          <div className="mt-2 flex flex-wrap gap-1.5">
            <span className={tag}>{cap(goal.priority)} priority</span>
            <span className={tag}>{dueText(goal)}</span>
          </div>
          <h2 className="mt-2 text-2xl font-bold leading-tight">{goal.title}</h2>
          {goal.description && <p className="mt-1 text-sm text-text-muted">{goal.description}</p>}
          <p className="mt-2 text-sm text-text-muted">
            <b className="text-foreground">Defaulter:</b> {names(goal.assignee_name)} &nbsp;·&nbsp; <b className="text-foreground">Reviewer:</b> {names(goal.reviewer_name)} &nbsp;·&nbsp;{" "}
            {tasks.length ? `${done} of ${tasks.length} tasks done${doing ? ` · ${doing} doing` : ""}` : "No tasks yet"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          {goal.personal && onShare && (
            <InlineConfirm
              label="Share"
              keepLabel="Keep it private"
              warning="The owner will see this goal and all its tasks. You cannot make it private again."
              onConfirm={onShare}
              trigger={(arm) => (
                <button type="button" onClick={arm} className="inline-flex cursor-pointer items-center gap-2 rounded-full border-[2.5px] border-outline bg-surface px-4 py-2 text-sm font-bold shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px">
                  <Lock className="h-4 w-4" /> Share with owner
                </button>
              )}
            />
          )}
          {onDetails && (
            <button
              type="button"
              onClick={onDetails}
              className="inline-flex cursor-pointer items-center gap-2 rounded-full border-[2.5px] border-outline bg-surface px-4 py-2 text-sm font-bold shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px"
            >
              <Settings2 className="h-4 w-4" /> Goal details
            </button>
          )}
          <button
            type="button"
            onClick={onNewTask}
            className="inline-flex cursor-pointer items-center gap-2 rounded-full border-[2.5px] border-outline bg-highlight px-4 py-2 text-sm font-bold text-on-highlight shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px"
          >
            <Plus className="h-4 w-4" /> New task
          </button>
        </div>
      </div>
    </section>
  );
}

export function NoGoals({ onNew }: { onNew: () => void }) {
  return (
    <div className="task-rise rounded-3xl border-2 border-dashed border-outline px-6 py-12 text-center">
      <Flag className="mx-auto mb-2 h-6 w-6 text-text-muted" />
      <p className="text-lg font-bold">No goals here yet</p>
      <p className="mb-4 mt-1 text-sm text-text-muted">Create one and it will show up in this list.</p>
      <button
        type="button"
        onClick={onNew}
        className="inline-flex cursor-pointer items-center gap-2 rounded-full border-[2.5px] border-outline bg-highlight px-4 py-2 text-sm font-bold text-on-highlight shadow-[3px_3px_0_var(--shadow-hard)]"
      >
        <Plus className="h-4 w-4" /> New goal
      </button>
    </div>
  );
}

/** One card per department, showing how many goals it holds and how far along they are. Pressing a card opens that department's goals. */
export function DeptGoalCards({ goals, onOpen }: { goals: Goal[]; onOpen: (department: string) => void }) {
  const groups = new Map<string, Goal[]>();
  goals.forEach((g) => {
    const key = goalDept(g);
    groups.set(key, [...(groups.get(key) || []), g]);
  });
  const list = Array.from(groups, ([name, items]) => ({ name, items })).sort((a, b) => b.items.length - a.items.length || a.name.localeCompare(b.name));

  return (
    <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 xl:grid-cols-3">
      {list.map(({ name, items }, i) => {
        const avg = Math.round(items.reduce((sum, g) => sum + Math.min(100, Math.max(0, goalProgress(g))), 0) / items.length);
        return (
          <button
            key={name}
            type="button"
            onClick={() => onOpen(name)}
            aria-label={`Open ${name} goals`}
            style={{ animationDelay: `${Math.min(i, 12) * 45}ms` }}
            className="task-rise block w-full cursor-pointer rounded-2xl border-[2.5px] border-outline bg-surface p-4 text-left shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-0.5 hover:-translate-y-0.5 hover:shadow-[5px_5px_0_var(--shadow-hard)]"
          >
            <div className="flex items-center gap-3">
              <span className="grid h-10 w-10 flex-shrink-0 place-items-center rounded-xl border-2 border-outline text-[#111]" style={{ background: deptColour(name) }}>
                <Building2 className="h-5 w-5" />
              </span>
              <div className="min-w-0 flex-1">
                <h3 className="truncate text-lg font-bold leading-tight">{name}</h3>
                <p className="text-sm text-text-muted">
                  {items.length} goal{items.length === 1 ? "" : "s"}
                </p>
              </div>
              <span className="rounded-full border-2 border-outline bg-background/60 px-2.5 text-sm font-extrabold">{items.length}</span>
            </div>
            <ul className="mt-3 space-y-1 text-sm text-text-muted">
              {items.slice(0, 2).map((g) => (
                <li key={g.id} className="truncate">• {g.title}</li>
              ))}
              {items.length > 2 && <li className="font-bold">+{items.length - 2} more</li>}
            </ul>
            <div className="mt-3 h-2.5 overflow-hidden rounded-full border-2 border-outline bg-background">
              <div className="h-full rounded-full bg-[#B6F36B] transition-[width] duration-1000" style={{ width: `${avg}%` }} />
            </div>
            <p className="mt-1.5 text-xs font-bold text-text-muted">{avg}% average progress</p>
          </button>
        );
      })}
    </div>
  );
}

/** Heading over one department's goals, with the way back to the department cards. */
export function DeptGoalsHeader({ name, count, onBack }: { name: string; count: number; onBack: () => void }) {
  return (
    <div className="task-rise flex flex-wrap items-center gap-3">
      <button type="button" onClick={onBack} className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border-[2.5px] border-outline bg-surface px-3.5 py-1.5 text-sm font-bold shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px">
        <ArrowLeft className="h-4 w-4" /> All departments
      </button>
      <h2 className="text-xl font-bold">{name}</h2>
      <span className="text-sm text-text-muted">{count} goal{count === 1 ? "" : "s"}</span>
    </div>
  );
}
