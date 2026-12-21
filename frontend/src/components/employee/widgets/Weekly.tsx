"use client";

import { useEffect, useState } from "react";
import { CalendarRange } from "lucide-react";
import { Card } from "@/components/ui";
import { loadWeekly, type WeeklySummary } from "@/lib/employeeDashboard";

/** My week in a few plain sentences, compared with last week. Worked out on the server from real tasks and numbers. */
export default function WeeklyWidget() {
  const [data, setData] = useState<WeeklySummary | null>(null);

  useEffect(() => {
    let live = true;
    loadWeekly().then((out) => live && setData(out)).catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  if (!data) return null;
  return (
    <Card className="!rounded-2xl !p-4" aria-label="My week">
      <h2 className="mb-2 flex items-center gap-2 text-sm font-extrabold uppercase tracking-wide" style={{ color: "var(--c-purple)" }}>
        <CalendarRange className="h-4 w-4" /> My week
      </h2>
      <ul className="space-y-1.5 text-sm font-medium text-foreground">
        {data.lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </Card>
  );
}
