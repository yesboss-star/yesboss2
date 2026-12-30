import type { DeadlineMove, Task } from "@/stores/taskStore";
import { daysUntil, firstAssignee, isFinished } from "@/components/TaskBoardCard";

/** Tabs above the board. Owners get Everyone / Mine / Assigned by me / Shared; employees get Mine / Assigned by me / Shared (and My team when they manage people). */
export type TabId = "everyone" | "mine" | "assigned" | "shared" | "team";

/** One filter at a time. */
export type FilterId = "all" | "approve" | "unassigned" | "high" | "late";

const lower = (v: unknown) => String(v ?? "").trim().toLowerCase();

/** Every email a task is assigned to (assignee_id is a list of emails; assignee_email is the first one, or a list on old data). */
export function assigneeEmails(task: Task): string[] {
  const out: string[] = [];
  const add = (v: unknown) => {
    const e = lower(v);
    if (e && !out.includes(e)) out.push(e);
  };
  (Array.isArray(task.assignee_id) ? task.assignee_id : []).forEach(add);
  (Array.isArray(task.assignee_email) ? (task.assignee_email as unknown[]) : [task.assignee_email]).forEach(add);
  return out;
}

export const isAssignedTo = (task: Task, email: string) => !!email && assigneeEmails(task).includes(lower(email));

/** Who made the task. The task form stores the creator's user id, Let's Talk and the meeting tools store their email, so either counts. */
export function isCreatedBy(task: Task, userId: string, email: string): boolean {
  const by = lower(task.created_by);
  return !!by && (by === lower(userId) || by === lower(email));
}

/** Tasks this person created for someone else. Tasks they made only for themselves stay under Mine. */
export function isAssignedByMe(task: Task, userId: string, email: string): boolean {
  if (!isCreatedBy(task, userId, email)) return false;
  const me = lower(email);
  return assigneeEmails(task).some((e) => e !== me);
}

/** The people a task is shared with. They can see it, comment on it and ask Task AI about it, but not change it. */
export const reviewersOf = (task: Task): string[] => (task.reviewers || []).map(lower).filter(Boolean);

export const isSharedWith = (task: Task, email: string) => !!email && reviewersOf(task).includes(lower(email));

/** A task is shared when someone reviews it, or when it is assigned to more than one person (a meeting item for two people). */
export const isSharedTask = (task: Task): boolean => reviewersOf(task).length > 0 || assigneeEmails(task).length > 1;

/** Owners see every task that has been shared; everyone else sees the ones they are part of. */
export function isInShared(task: Task, email: string, isOwner: boolean): boolean {
  return isSharedTask(task) && (isOwner || isAssignedTo(task, email) || isSharedWith(task, email));
}

/** Late = past its due date and not finished. (Due today is shown on the card but is not late yet.) */
export function isLate(task: Task): boolean {
  const days = daysUntil(task.due_date);
  return !isFinished(task) && days !== null && days < 0;
}

export function matchesFilter(task: Task, filter: FilterId): boolean {
  switch (filter) {
    case "approve":
      return task.status === "completed" && !task.personal;
    case "unassigned":
      return !isFinished(task) && !firstAssignee(task);
    case "high":
      return !isFinished(task) && (task.priority === "high" || task.priority === "urgent");
    case "late":
      return isLate(task);
    default:
      return true;
  }
}

/** The department shown on a card: the task's own, or its assignee's, plus the department of each person it is shared with. */
export function taskDepartments(task: Task, departmentOf: (email: string) => string | undefined): string[] {
  const out: string[] = [];
  const add = (d?: string) => {
    const v = (d || "").trim();
    if (v && !out.includes(v)) out.push(v);
  };
  add(task.department || departmentOf(firstAssignee(task)));
  reviewersOf(task).forEach((e) => add(departmentOf(e)));
  return out;
}

export type ColumnKey = "todo" | "doing" | "done";

export interface BoardColumn {
  key: ColumnKey;
  title: string;
  /** Tailwind colour of the column heading. */
  head: string;
  /** What the column says when it is empty. */
  empty: string;
  tasks: Task[];
}

const byDue = (a: Task, b: Task) => {
  const da = a.due_date ? new Date(a.due_date).getTime() : Infinity;
  const db = b.due_date ? new Date(b.due_date).getTime() : Infinity;
  return (Number.isNaN(da) ? Infinity : da) - (Number.isNaN(db) ? Infinity : db);
};

// Done holds finished work: completed tasks (flagged "Needs your OK" until approved) come first, then approved ones.
const byRecent = (a: Task, b: Task) => (new Date(b.updated_at).getTime() || 0) - (new Date(a.updated_at).getTime() || 0);

/** To do / Doing / Done from a list of tasks. */
export function buildColumns(tasks: Task[]): BoardColumn[] {
  return [
    { key: "todo", title: "To do", head: "bg-[#FFD93D]", empty: "All clear", tasks: tasks.filter((t) => t.status !== "in_progress" && t.status !== "completed" && t.status !== "approved").sort(byDue) },
    { key: "doing", title: "Doing", head: "bg-[#7CC8FF]", empty: "Nothing in progress", tasks: tasks.filter((t) => t.status === "in_progress").sort(byDue) },
    { key: "done", title: "Done", head: "bg-[#B6F36B]", empty: "Nothing finished yet", tasks: tasks.filter((t) => t.status === "completed" || t.status === "approved").sort((a, b) => Number(b.status === "completed") - Number(a.status === "completed") || byRecent(a, b)) },
  ];
}

/** "You review this", "You and 2 more review", or "Shared with Asha +1". null when the task is not shared. */
export function sharedLabel(task: Task, myEmail: string, firstNameOf: (email: string) => string): string | null {
  const people = reviewersOf(task);
  const me = lower(myEmail);
  if (!people.length) {
    // no reviewers: shared because it is assigned to several people
    const team = assigneeEmails(task);
    if (team.length < 2) return null;
    const names = team.filter((e) => e !== me).map(firstNameOf);
    if (team.includes(me)) return `Shared with ${names[0]}${names.length > 1 ? ` +${names.length - 1}` : ""}`;
    return `Shared by ${names.length === 2 ? names.join(" and ") : `${names[0]}${names.length > 1 ? ` +${names.length - 1}` : ""}`}`;
  }
  const others = people.filter((e) => e !== me);
  if (people.includes(me)) return others.length ? `You and ${others.length} more review` : "You review this";
  return `Shared with ${firstNameOf(others[0])}${others.length > 1 ? ` +${others.length - 1}` : ""}`;
}

/** How many times a deadline was moved from one date to another (setting a first date, or removing it, is not a move). */
export const deadlineMoveCount = (task: Task): number => (task.due_date_history || []).filter((h) => h.from && h.to).length;

const dayLabel = (day: string | null): string => {
  if (!day) return "no date";
  const d = new Date(`${day}T12:00:00`);
  if (Number.isNaN(d.getTime())) return day;
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", ...(d.getFullYear() !== new Date().getFullYear() ? { year: "numeric" } : {}) });
};

/** One line of the deadline history, e.g. "22 Dec → 30 Dec" with who moved it and where it was done. */
export function describeMove(move: DeadlineMove, nameOf: (email: string) => string): { change: string; by: string; when: string } {
  const change = !move.from ? `Set to ${dayLabel(move.to)}` : !move.to ? `Removed (was ${dayLabel(move.from)})` : `${dayLabel(move.from)} → ${dayLabel(move.to)}`;
  const person = move.by_name || (move.by_email ? nameOf(move.by_email) : "");
  const by = move.source === "google_tasks" ? `Changed in Google Tasks${person ? `, in ${person}'s list` : ""}` : move.source === "zoho_tasks" ? "Changed in Zoho" : person ? `By ${person}` : "By someone";
  const at = new Date(`${move.at}Z`);
  const when = Number.isNaN(at.getTime()) ? "" : at.toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  return { change, by, when };
}
