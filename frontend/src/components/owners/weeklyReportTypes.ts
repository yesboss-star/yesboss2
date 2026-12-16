export type Tone = "good" | "warn" | "bad" | "neutral";

export interface Tile {
  id: string;
  label: string;
  display: string;
  tone: Tone;
  detail: string;
  available: boolean;
  change: { text: string; tone: Tone; direction: number } | null;
}

export interface MoneyLine { id: string; label: string; display: string; detail: string; tone: Tone }

export interface Money {
  error?: boolean;
  available?: boolean;
  why?: string | null;
  lines?: MoneyLine[];
  unpaid?: { customer: string; display: string }[];
  jumps?: { label: string; display: string }[];
  jumps_note?: string | null;
  notes?: string[];
}

export interface GoalRow {
  id: string;
  title: string;
  who: string;
  level: string;
  tone: Tone;
  done: number;
  total: number;
  percent: number | null;
  days_left: number | null;
  due: string | null;
  status_line: string;
  forecast: string;
  blocker: string | null;
}

export interface Goals { error?: boolean; count?: number; at_risk?: number; goals?: GoalRow[]; more?: number; note?: string }

export interface OwnerGroup { id: string; label: string; count: number; tone: Tone; items: string[] }
export interface OwnerList { error?: boolean; total?: number; groups?: OwnerGroup[] }

export interface Pulse {
  tiles: Tile[];
  needs_you: string[];
  notes: string[];
  compared: boolean;
  error?: boolean;
  sections?: { money?: Money; goals?: Goals; owner_list?: OwnerList };
}

export const TEXT: Record<Tone, string> = { good: "text-emerald-400", warn: "text-amber-400", bad: "text-red-400", neutral: "text-text-muted" };
export const BORDER: Record<Tone, string> = { good: "border-emerald-400/60", warn: "border-amber-400/60", bad: "border-red-400/60", neutral: "border-outline" };
export const SPOKEN: Record<Tone, string> = { good: "On track", warn: "Watch", bad: "Needs action", neutral: "" };
