import type { ComponentType } from "react";
import type { EmployeeHomeData } from "@/lib/employeeDashboard";
import BriefWidget from "./Brief";
import KpiWidget from "./KpiPack";
import OnboardingWidget from "./Onboarding";
import SuggestionWidget from "./Suggestion";
import WeeklyWidget from "./Weekly";

export interface WidgetProps {
  home: EmployeeHomeData;
  /** reload the whole page's data */
  reload: () => void;
  /** which pack's tab this widget is drawn in ("generic" on the main tab) */
  pack: string;
}

/** Every widget a dashboard can show. A widget that has nothing to say draws nothing. */
export const WIDGETS = {
  brief: BriefWidget,
  onboarding: OnboardingWidget,
  suggestion: SuggestionWidget,
  kpis: KpiWidget,
  weekly: WeeklyWidget,
} satisfies Record<string, ComponentType<WidgetProps>>;

export type WidgetId = keyof typeof WIDGETS;

/** What each tab shows, top to bottom. The main tab's task sections are drawn by the page itself, below these. */
export const LAYOUTS: Record<"main" | "pack", WidgetId[]> = {
  main: ["suggestion", "onboarding", "brief"],
  pack: ["kpis", "weekly"],
};
