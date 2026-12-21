"use client";

import { Sunrise } from "lucide-react";
import { Card } from "@/components/ui";
import type { WidgetProps } from "./registry";

/** The morning brief: a few plain sentences worked out from today's tasks and meetings. */
export default function BriefWidget({ home }: WidgetProps) {
  if (!home.brief?.length) return null;
  return (
    <Card className="!rounded-2xl !p-4" aria-label="Today in short">
      <h2 className="mb-2 flex items-center gap-2 text-sm font-extrabold uppercase tracking-wide" style={{ color: "var(--c-orange)" }}>
        <Sunrise className="h-4 w-4" /> Today in short
      </h2>
      <ul className="space-y-1.5 text-sm font-medium text-foreground">
        {home.brief.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </Card>
  );
}
