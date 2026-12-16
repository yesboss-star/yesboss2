import { getAuthHeaders } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

export type Mood = "great" | "good" | "meh" | "rough";
export type Engage = "every_day" | "custom";
export type SnoozeMode = "hour" | "tomorrow" | "skip";
export type SugSource = "own" | "A" | "B" | "C" | "other";

/** What the bot has saved for today. */
export interface CheckIn {
  engage?: Engage;
  days?: string[];
  mood?: Mood;
  mood_note?: string;
  priorities?: string[];
  weekly_goal?: string;
  suggestion?: string;
  suggestion_source?: SugSource;
  open_answer?: string;
  yesterday_result?: "all" | "some" | "none";
  carried_over?: string[];
  goal_check?: "changed" | "other" | "same";
  goal_check_note?: string;
  focus_answer?: string;
  /** Questions asked and passed on today (skipped or nothing to answer): not asked again today. */
  seen?: string[];
  completed?: boolean;
  tasks_added?: boolean;
  goal_saved?: boolean;
}

export interface CheckInState {
  date: string;
  due: boolean;
  completed: boolean;
  checkin: CheckIn | null;
  streak: number;
  /** This week's goal as the owner last said it, or null. */
  week_goal: string | null;
  prefs: {
    engage: Engage;
    engage_set: boolean;
    days: string[];
    bubble_side: "left" | "right";
    bubble_y: number;
  };
}

/** What the bot says today, built by the backend from the owner's own history. Any part can be missing: the bot then uses its built-in line. */
/** A change the bot proposes. Nothing happens until the owner says yes. */
export type ProposedAction =
  | { kind: "add_priority"; text: string }
  | { kind: "create_task"; title: string }
  | { kind: "reschedule"; task_id: string; task_title: string; date: string };

export interface Script {
  source: "ai" | "rules";
  hello: string[];
  q: { mood: string; prios: string; goal: string; sug: string; open: string };
  /** Yesterday's priorities and the ones still open; null when there is nothing to follow up. */
  followup: { intro: string; ask: string; items: string[] } | null;
  yesterday_auto: "all" | null;
  /** Today's plan: the topics to cover and their order (planned by the AI from real data, or the standard order). */
  order?: string[];
  /** One direct question about a real item or the company numbers, when the data gives a reason. */
  focus?: { question: string; fact: string; options: string[] } | null;
  plan_source?: "ai" | "rules";
  mood_react: Record<string, string[]>;
  react: Record<string, string[]>;
  sample_priorities: string[];
  prio_min: number;
  skip_phases: string[];
  open_question: string;
  insight: string | null;
  /** New tasks that belong to no goal; the bot asks whether the owner's goal changed. Null when there are none. */
  goal_check: { count: number; intro: string; ask: string } | null;
  /** How many people look like they are falling behind (the names come from `team`). */
  team: { count: number };
  /** Whether Roger has related tasks or goals worth looking at (the suggestions themselves come from `goalLinks`). */
  links: { possible: boolean };
}

/** Roger's idea: group related tasks into one new goal, or merge one task into an existing goal. */
export interface LinkSuggestion {
  id: string;
  kind: "group" | "merge";
  /** The proposed name of the new goal (group) or the title of the existing goal (merge). */
  title: string;
  goal_title: string | null;
  reason: string;
  tasks: { id: string; title: string; who: string }[];
}

export interface TeamPerson {
  email: string;
  name: string;
  department: string;
  manager_email: string | null;
  manager_name: string | null;
  assigned: number;
  done: number;
  open: number;
  overdue: number;
  blocked: number;
  stuck: number;
  oldest_overdue_days: number;
  completion: number;
  rca: string[];
  ideas: string[];
  pip: { goal: string; steps: string[]; review_date: string };
}

export interface TeamState {
  people: TeamPerson[];
  members: { email: string; name: string }[];
  source: "ai" | "rules";
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}/daily-checkin${path}`, { ...init, headers: { ...getAuthHeaders(), ...(init?.headers || {}) } });
  if (!res.ok) throw new Error(`daily-checkin ${path} failed (${res.status})`);
  return res.json();
}

const send = (method: string, body: unknown) => ({ method, body: JSON.stringify(body) });

export const checkinApi = {
  today: (org: string) => call<CheckInState>(`/today?organization_id=${encodeURIComponent(org)}`),
  save: (org: string, fields: Partial<CheckIn> & { engage?: Engage; days?: string[] }) =>
    call<{ checkin: CheckIn }>("/progress", send("PUT", { organization_id: org, ...fields })),
  complete: (org: string) => call<{ streak: number }>("/complete", send("POST", { organization_id: org })),
  snooze: (org: string, mode: SnoozeMode) => call<unknown>("/snooze", send("POST", { organization_id: org, mode })),
  savePrefs: (org: string, prefs: { bubble_side?: "left" | "right"; bubble_y?: number }) =>
    call<unknown>("/prefs", send("PUT", { organization_id: org, ...prefs })),
  suggestions: (org: string, body: { mood?: string; priorities?: string[]; weekly_goal?: string; idea?: string }) =>
    call<{ options: string[]; source: "ai" | "fallback" }>("/suggestions", send("POST", { organization_id: org, ...body })),
  script: (org: string) => call<{ script: Script }>(`/script?organization_id=${encodeURIComponent(org)}`).then((r) => r.script),
  react: (org: string, step: "mood_note" | "priorities" | "goal" | "suggestion" | "open_answer" | "focus_answer", text: string) =>
    call<{ line: string | null; action: ProposedAction | null }>("/react", send("POST", { organization_id: org, step, text })),
  /** Carry out ONE change the owner said yes to (the backend checks it all again). */
  applyAction: (org: string, a: ProposedAction) =>
    call<{ done: boolean; message: string; priorities?: string[] }>("/apply-action", send("POST", {
      organization_id: org, kind: a.kind,
      text: a.kind === "add_priority" ? a.text : a.kind === "create_task" ? a.title : undefined,
      task_id: a.kind === "reschedule" ? a.task_id : undefined, date: a.kind === "reschedule" ? a.date : undefined,
    })),
  addTasks: (org: string) => call<{ created: number; existing?: number; already: boolean }>("/add-tasks", send("POST", { organization_id: org })),
  team: (org: string) => call<TeamState>(`/team-watch?organization_id=${encodeURIComponent(org)}`),
  teamNotify: (org: string, employee_email: string, to: "manager" | "employee") =>
    call<{ sent: boolean; already: boolean; to: string }>("/team-watch/notify", send("POST", { organization_id: org, employee_email, to })),
  teamAssignManager: (org: string, employee_email: string, manager_email: string) =>
    call<{ assigned: boolean; manager_name: string }>("/team-watch/assign-manager", send("POST", { organization_id: org, employee_email, manager_email })),
  goalLinks: (org: string) => call<{ suggestions: LinkSuggestion[]; source: "ai" | "rules" }>(`/goal-links?organization_id=${encodeURIComponent(org)}`),
  goalLinkApply: (org: string, suggestion_id: string, title?: string) =>
    call<{ applied: number; already: boolean; gone?: boolean; goal_id?: string; goal_title?: string }>("/goal-links/apply", send("POST", { organization_id: org, suggestion_id, title })),
  goalLinkDismiss: (org: string, suggestion_id: string) => call<{ dismissed: boolean }>("/goal-links/dismiss", send("POST", { organization_id: org, suggestion_id })),
  saveGoal: (org: string) => call<{ saved: boolean; already: boolean }>("/save-goal", send("POST", { organization_id: org })),
};
