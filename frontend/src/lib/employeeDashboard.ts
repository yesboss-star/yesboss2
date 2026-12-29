"use client";

import { useEffect, useSyncExternalStore } from "react";
import { getAuthHeaders } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

// ---------------------------------------------------------------------------------------------- types
export interface HomeTask {
  id: string;
  title: string;
  status: string;
  priority: string;
  due: string | null;
  days_late: number | null;
  assigned_by: string | null;
}

export interface HomeMeeting {
  id: string;
  title: string;
  start: string;
  end: string;
  people: number;
  /** the invited people's emails and who booked it (so the page can show names) */
  attendees?: string[];
  organizer?: string;
  meeting_link?: string;
}

export interface HomeGoal {
  id: string;
  title: string;
  due: string | null;
  status: string;
  total: number;
  done: number;
  percent: number | null;
}

/** An AI suggestion for this person's dashboard. It does nothing until the owner approves it. */
export interface PackSuggestion {
  pack: string;
  pack_label: string;
  source: string;
  confidence: number | null;
  evidence: string | null;
  reason: string | null;
  file: string | null;
  suggested_at: string | null;
}

export interface OnboardingItem {
  id: string;
  label: string;
  link: string | null;
  done: boolean;
}

export interface EmployeeHomeData {
  today: string;
  brief: string[];
  onboarding: { show: boolean; items: OnboardingItem[]; done: number };
  suggestion: PackSuggestion | null;
  me: { email: string; name: string; department: string; departments?: { name: string; pack: string }[]; pack: string; pack_label: string; extra_packs: string[] };
  manager: { email: string; name: string } | null;
  counts: { open: number; late: number; due_today: number; done_this_week: number };
  late: HomeTask[];
  due_today: HomeTask[];
  coming_up: HomeTask[];
  later: HomeTask[];
  new_for_you: HomeTask[];
  done_recently: HomeTask[];
  meetings_today: HomeMeeting[];
  goals: HomeGoal[];
}

export interface KpiCard {
  key: string;
  label: string;
  unit: "count" | "inr";
  kind: "sum" | "latest";
  period: "week" | "month";
  value: number;
  target: number | null;
  target_for: "pack" | "person" | null;
  percent: number | null;
  period_start: string;
  period_end: string;
  days: { day: string; value: number }[];
  last_entry: { id: string; value: number; day: string } | null;
}

export interface PackCards {
  pack: string;
  label: string;
  kpis: KpiCard[];
}

export interface WeeklySummary {
  week_start: string;
  done_this_week: number;
  done_last_week: number;
  late: number;
  open: number;
  lines: string[];
}

/** An error from the server with the reason it gave, so the page can show it in plain words. */
export class ApiProblem extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function readProblem(res: Response): Promise<ApiProblem> {
  const body = await res.json().catch(() => null);
  const detail = typeof body?.detail === "string" ? body.detail : "";
  return new ApiProblem(res.status, detail || "Something went wrong. Please try again.");
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { headers: getAuthHeaders(), ...init });
  if (!res.ok) throw await readProblem(res);
  return res.json();
}

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

// ---------------------------------------------------------------------------------------------- the employee's own page
export const loadEmployeeHome = () => call<EmployeeHomeData>("/employee-dashboard/home");

/** "I'm stuck": tells the person's manager (or the owner). */
export async function sendStuck(input: { taskId?: string; note?: string }): Promise<void> {
  await call("/employee-dashboard/blocked", json("POST", { task_id: input.taskId ?? null, note: input.note ?? null }));
}

export const dismissOnboarding = () => call("/employee-dashboard/onboarding/dismiss", { method: "POST" });

export const loadPacks = () => call<{ today: string; packs: PackCards[] }>("/employee-kpi/packs");
export const logNumber = (kpi: string, value: number) =>
  call<{ id: string; packs: PackCards[] }>("/employee-kpi/entries", json("POST", { kpi, value }));
export const undoNumber = (id: string) => call<{ packs: PackCards[] }>(`/employee-kpi/entries/${encodeURIComponent(id)}`, { method: "DELETE" });
export const loadWeekly = () => call<WeeklySummary>("/employee-kpi/weekly-summary");

/** "Suggest my dashboard from my documents": saves a suggestion for the owner to approve. */
export const askForSuggestion = () =>
  call<{ status: string; suggestion: PackSuggestion | null }>("/employee-profile/suggest/me", { method: "POST" });

// ---------------------------------------------------------------------------------------------- the owner's page
export interface TeamMember {
  member_id: string;
  email: string;
  full_name: string | null;
  profile: {
    departments: string[];
    primary_department: string;
    pack: string;
    pack_label: string;
    source: string;
    suggestion: PackSuggestion | null;
  };
}

export interface TargetPack {
  pack: string;
  label: string;
  kpis: { key: string; label: string; unit: string; period: string; target: number | null; target_period: string | null }[];
}

export interface TeamRow {
  email: string;
  name: string;
  department: string;
  pack: string;
  open: number;
  late: number;
  done_this_week: number;
  kpi_percent: number | null;
}

const q = (organizationId: string) => `organization_id=${encodeURIComponent(organizationId)}`;

export const loadTeamProfiles = (orgId: string) => call<{ members: TeamMember[] }>(`/employee-profile/org?${q(orgId)}`);
export const loadSettings = (orgId: string) => call<{ enabled: boolean; landing: boolean }>(`/employee-dashboard/settings?${q(orgId)}`);
export const saveSettings = (orgId: string, change: { enabled?: boolean; landing?: boolean }) =>
  call<{ enabled: boolean; landing: boolean }>("/employee-dashboard/enabled", json("PUT", { organization_id: orgId, ...change }));
export const decideSuggestion = (memberId: string, action: "approve" | "reject") =>
  call(`/employee-profile/${encodeURIComponent(memberId)}/suggestion`, json("POST", { action }));
export const suggestFor = (memberId: string) =>
  call<{ status: string }>(`/employee-profile/suggest/${encodeURIComponent(memberId)}`, { method: "POST" });
export const choosePack = (memberId: string, pack: string) => call(`/employee-profile/${encodeURIComponent(memberId)}`, json("PUT", { pack }));
export const loadTargets = (orgId: string) => call<{ packs: TargetPack[] }>(`/employee-kpi/targets?${q(orgId)}`);
export const saveTarget = (orgId: string, pack: string, kpi: string, target: number | null) =>
  call("/employee-kpi/targets", json("PUT", { organization_id: orgId, pack, kpi, target }));
export const loadTeamSummary = (orgId: string) => call<{ week_start: string; members: TeamRow[] }>(`/employee-kpi/team-summary?${q(orgId)}`);

// ---------------------------------------------------------------------------------------------- is it on for my company?
// The answer is kept outside React so every part of the app shares one request and one answer.
type FlagState = "unknown" | "off" | "on" | "on+landing";
let flag: FlagState = "unknown";
let flagAt = 0;
let asking = false;
const FLAG_TTL_MS = 5 * 60 * 1000;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function remember(state: FlagState) {
  flag = state;
  flagAt = Date.now();
  listeners.forEach((l) => l());
}

/** Is the employee dashboard switched on for my company, and do employees open on it? Only asked when `active`
 *  (an employee is signed in), and remembered for a few minutes, so owners never make this request. `known` is false
 *  until the first answer arrives, so a redirect never fires on a guess. */
export function useEmployeeDashboardState(active: boolean): { enabled: boolean; landing: boolean; known: boolean } {
  const state = useSyncExternalStore(subscribe, () => flag, () => "unknown" as FlagState);
  useEffect(() => {
    if (!active || asking) return;
    if (flag !== "unknown" && Date.now() - flagAt < FLAG_TTL_MS) return;
    asking = true;
    fetch(`${API_URL}/employee-profile/me`, { headers: getAuthHeaders() })
      .then((res) => (res.ok ? res.json() : null))
      .then((body) => remember(body?.dashboard_enabled ? (body?.landing_is_my_day ? "on+landing" : "on") : "off"))
      .catch(() => {})
      .finally(() => {
        asking = false;
      });
  }, [active]);
  return { enabled: active && (state === "on" || state === "on+landing"), landing: active && state === "on+landing", known: active && state !== "unknown" };
}

export function useEmployeeDashboardEnabled(active: boolean): boolean {
  return useEmployeeDashboardState(active).enabled;
}
