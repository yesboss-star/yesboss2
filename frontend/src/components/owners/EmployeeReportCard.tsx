"use client";

import { useState } from "react";
import { Card, CardContent } from "@/components/ui";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

interface EmployeeReport {
  employee_email: string;
  employee_name: string;
  department: string;
  period: string;
  generated_at: string;
  metrics: {
    total_tasks: number;
    completed_tasks: number;
    pending_tasks: number;
    in_progress_tasks: number;
    overdue_tasks: number;
    completion_rate: number;
    avg_completion_hours: number;
    goals_touched: number;
  };
  ai_feedback: string;
}

const rateTone = (rate: number) => (rate >= 80 ? "text-emerald-400" : rate >= 50 ? "text-amber-400" : "text-rose-400");
const rateBar = (rate: number) => (rate >= 80 ? "bg-emerald-400" : rate >= 50 ? "bg-amber-400" : "bg-rose-400");

/** One person's weekly report: name, completion, four counts, and the AI note folded away until asked for. */
export default function EmployeeReportCard({ report }: { report: EmployeeReport }) {
  const { metrics } = report;
  const [showFeedback, setShowFeedback] = useState(false);
  const name = report.employee_name || report.employee_email;
  const rate = Math.max(0, Math.min(100, metrics.completion_rate));

  const counts = [
    { label: "Done", value: metrics.completed_tasks, tone: "text-emerald-400" },
    { label: "Doing", value: metrics.in_progress_tasks, tone: "text-primary" },
    { label: "Pending", value: metrics.pending_tasks, tone: "text-yellow-400" },
    { label: "Overdue", value: metrics.overdue_tasks, tone: metrics.overdue_tasks > 0 ? "text-rose-400" : "text-text-muted" },
  ];

  return (
    <Card>
      <CardContent className="p-3.5">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-xl bg-primary/10">
            <span className="text-sm font-bold text-primary">{name.charAt(0).toUpperCase()}</span>
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold">{name}</p>
            <p className="truncate text-xs text-text-muted">{report.department || "No department"}</p>
          </div>
          <p className={cn("text-lg font-bold", rateTone(metrics.completion_rate))}>{metrics.completion_rate}%</p>
        </div>

        <div className="mt-2.5 h-1.5 overflow-hidden rounded-full bg-border" aria-hidden>
          <div className={cn("h-full rounded-full transition-all", rateBar(metrics.completion_rate))} style={{ width: `${rate}%` }} />
        </div>

        <div className="mt-2.5 grid grid-cols-4 gap-1.5 text-center">
          {counts.map((c) => (
            <div key={c.label}>
              <p className={cn("text-base font-bold leading-tight", c.tone)}>{c.value}</p>
              <p className="text-[10px] text-text-muted">{c.label}</p>
            </div>
          ))}
        </div>

        <p className="mt-2 text-[11px] text-text-muted">
          {metrics.total_tasks} task{metrics.total_tasks === 1 ? "" : "s"} · {metrics.goals_touched} goal{metrics.goals_touched === 1 ? "" : "s"} · {metrics.avg_completion_hours}h average
        </p>

        {report.ai_feedback && (
          <div className="mt-2 border-t border-border/50 pt-2">
            <button
              type="button"
              onClick={() => setShowFeedback((v) => !v)}
              aria-expanded={showFeedback}
              className="flex w-full cursor-pointer items-center justify-between text-xs font-semibold text-primary"
            >
              {showFeedback ? "Hide feedback" : "Show feedback"}
              <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", showFeedback && "rotate-180")} />
            </button>
            {showFeedback && <p className="mt-1.5 text-xs leading-relaxed text-text-muted">{report.ai_feedback}</p>}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
