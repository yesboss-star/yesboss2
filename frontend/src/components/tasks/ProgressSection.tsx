"use client";

import { BarChart3, Flag, PieChart as PieChartIcon, TrendingUp } from "lucide-react";
import CollapsibleSection from "@/components/owners/CollapsibleSection";
import { ChartHeading, CompletionLine, GoalBars, StatusDonut, statusCounts } from "@/components/charts/TaskCharts";
import type { Task } from "@/stores/taskStore";
import type { Goal } from "@/stores/goalStore";

/** Share of a goal's tasks that are done, for goals that do not carry a progress number of their own. */
export function goalProgress(goal: Goal): number {
  if (typeof goal.progress === "number") return goal.progress;
  const c = goal.task_counts;
  return c && c.total > 0 ? Math.round((c.completed / c.total) * 100) : 0;
}

/** Task distribution, goal progress and task completion, side by side. */
export default function ProgressSection({ tasks, goals, defaultExpanded = true }: { tasks: Task[]; goals: Goal[]; defaultExpanded?: boolean }) {
  const counts = statusCounts(tasks);
  const shown = counts.filter((d) => d.value > 0);
  const empty = (what: string) => <p className="text-sm text-text-muted">No {what} yet.</p>;

  return (
    <CollapsibleSection title="Progress" icon={BarChart3} defaultExpanded={defaultExpanded}>
      <div className="grid grid-cols-1 gap-3 p-3 sm:gap-5 sm:p-5 md:grid-cols-2 xl:grid-cols-3">
        <div className="glass task-rise rounded-3xl p-4 sm:p-5" style={{ animationDelay: "60ms" }}>
          <ChartHeading icon={PieChartIcon} title="Task Distribution" note="Real-time breakdown of all task statuses" />
          {shown.length === 0 ? (
            empty("tasks")
          ) : (
            <div className="flex flex-wrap items-center justify-center gap-5">
              <StatusDonut data={shown} />
              <ul className="space-y-1.5 text-sm">
                {shown.map((d) => (
                  <li key={d.name} className="flex items-center gap-2">
                    <i className="h-3 w-3 rounded border border-outline" style={{ background: d.color }} />
                    {d.name}
                    <b>{d.value}</b>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div className="glass task-rise rounded-3xl p-4 sm:p-5" style={{ animationDelay: "120ms" }}>
          <ChartHeading icon={Flag} title="Goal Progress" note="Completion percentage per goal" />
          {goals.length === 0 ? empty("goals") : <GoalBars goals={goals.map((g) => ({ id: g.id, title: g.title, progress: goalProgress(g) }))} />}
        </div>

        <div className="glass task-rise rounded-3xl p-4 sm:p-5 md:col-span-2 xl:col-span-1" style={{ animationDelay: "180ms" }}>
          <ChartHeading icon={TrendingUp} title="Task Completion" note="Completed vs total tasks" />
          {shown.length === 0 ? (
            empty("tasks")
          ) : (
            <CompletionLine
              points={[
                { name: "Pending", value: counts[2].value },
                { name: "In Progress", value: counts[1].value },
                { name: "Complete", value: counts[0].value },
              ]}
            />
          )}
        </div>
      </div>
    </CollapsibleSection>
  );
}
