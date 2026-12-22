"use client";

import { Sunrise } from "lucide-react";
import type { WidgetProps } from "./registry";

/** The morning brief: a few plain sentences worked out from today's tasks and meetings. */
export default function BriefWidget({ home }: WidgetProps) {
  if (!home.brief?.length) return null;
  return (
    <section className="aura-card aura-card-tint flex h-full flex-col gap-3" style={{ background: "color-mix(in srgb, var(--c-yellow) 42%, var(--surface))" }} aria-label="Today in short">
      <h2 className="aura-eyebrow flex items-center gap-2 text-foreground">
        <Sunrise className="h-4 w-4" /> Today in short
      </h2>
      <ul className="space-y-1.5 text-lg font-extrabold leading-snug text-foreground">
        {home.brief.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </section>
  );
}
