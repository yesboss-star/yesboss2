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
  prefs: {
    engage: Engage;
    engage_set: boolean;
    days: string[];
    bubble_side: "left" | "right";
    bubble_y: number;
  };
}

/** What the bot says today, built by the backend from the owner's own history. Any part can be missing: the bot then uses its built-in line. */
export interface Script {
  source: "ai" | "rules";
  hello: string[];
  q: { mood: string; prios: string; goal: string; sug: string; open: string };
  /** Yesterday's priorities and the ones still open; null when there is nothing to follow up. */
  followup: { intro: string; ask: string; items: string[] } | null;
  yesterday_auto: "all" | null;
  mood_react: Record<string, string[]>;
  react: Record<string, string[]>;
  sample_priorities: string[];
  prio_min: number;
  skip_phases: string[];
  open_question: string;
  insight: string | null;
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
  react: (org: string, step: "mood_note" | "priorities" | "goal" | "suggestion" | "open_answer", text: string) =>
    call<{ line: string | null }>("/react", send("POST", { organization_id: org, step, text })),
  addTasks: (org: string) => call<{ created: number; already: boolean }>("/add-tasks", send("POST", { organization_id: org })),
  saveGoal: (org: string) => call<{ saved: boolean; already: boolean }>("/save-goal", send("POST", { organization_id: org })),
};
