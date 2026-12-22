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

/**
 * Where each widget sits. On the main tab the page itself draws the next-up card, the counters and the task lists,
 * and these widgets fill the slots around them: "top" above everything, "hero" beside the next-up card, "side" in the right column.
 */
export const LAYOUTS: { main: Record<"top" | "hero" | "side", WidgetId[]>; pack: WidgetId[] } = {
  main: { top: ["suggestion"], hero: ["brief"], side: ["onboarding"] },
  pack: ["kpis", "weekly"],
};
