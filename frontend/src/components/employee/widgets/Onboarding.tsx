"use client";

import { useState } from "react";
import Link from "next/link";
import { Check, Circle, ListChecks } from "lucide-react";
import { Button, Card } from "@/components/ui";
import { cn } from "@/lib/utils";
import { dismissOnboarding } from "@/lib/employeeDashboard";
import type { WidgetProps } from "./registry";

/** A short "getting started" list for people who joined recently. Ticks come from what the person really did. */
export default function OnboardingWidget({ home, reload }: WidgetProps) {
  const [hiding, setHiding] = useState(false);
  const list = home.onboarding;
  if (!list?.show) return null;

  const hide = async () => {
    setHiding(true);
    try {
      await dismissOnboarding();
      reload();
    } finally {
      setHiding(false);
    }
  };

  return (
    <Card className="!rounded-2xl !p-4" aria-label="Getting started">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-sm font-extrabold uppercase tracking-wide" style={{ color: "var(--c-green)" }}>
          <ListChecks className="h-4 w-4" /> Getting started
          <span className="rounded-full border-2 border-outline bg-surface px-2 text-xs text-foreground">{list.done} of {list.items.length}</span>
        </h2>
        <Button variant="ghost" size="sm" onClick={hide} disabled={hiding}>Hide</Button>
      </div>
      <ul className="space-y-1.5">
        {list.items.map((item) => {
          const label = (
            <span className={cn("text-sm font-medium", item.done ? "text-text-muted line-through" : "text-foreground")}>{item.label}</span>
          );
          return (
            <li key={item.id} className="flex items-center gap-2">
              {item.done ? <Check className="h-4 w-4 text-green-500" aria-label="Done" /> : <Circle className="h-4 w-4 text-text-muted" aria-label="Not done yet" />}
              {item.link && !item.done ? <Link href={item.link} className="cursor-pointer underline-offset-4 hover:underline">{label}</Link> : label}
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
