"use client";

import { useEffect, useState } from "react";
import { CalendarRange } from "lucide-react";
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
    <section className="aura-card aura-card-tint space-y-2" style={{ background: "color-mix(in srgb, var(--c-green) 40%, var(--surface))" }} aria-label="My week">
      <h2 className="aura-eyebrow flex items-center gap-2 text-foreground">
        <CalendarRange className="h-4 w-4" /> My week
      </h2>
      <ul className="space-y-1 text-base font-extrabold leading-snug text-foreground">
        {data.lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </section>
  );
}
