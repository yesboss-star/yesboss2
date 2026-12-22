"use client";

import { useState } from "react";
import Link from "next/link";
import { Check, Circle, ListChecks } from "lucide-react";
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
    <section className="aura-card space-y-3" aria-label="Getting started">
      <div className="flex items-center justify-between gap-2">
        <h2 className="aura-title flex items-center gap-2">
          <ListChecks className="h-4 w-4" /> Getting started
        </h2>
        <button type="button" className="aura-btn aura-btn-quiet" onClick={hide} disabled={hiding}>Hide</button>
      </div>
      <div className="flex items-center gap-3">
        <div className="aura-track flex-1" role="progressbar" aria-valuenow={list.done} aria-valuemin={0} aria-valuemax={list.items.length} aria-label="Getting started progress">
          <div className="aura-fill" style={{ width: `${list.items.length ? (100 * list.done) / list.items.length : 0}%`, background: "var(--c-yellow)" }} />
        </div>
        <span className="text-xs font-extrabold text-text-muted">{list.done} of {list.items.length}</span>
      </div>
      <ul className="space-y-2">
        {list.items.map((item) => {
          const label = (
            <span className={cn("text-sm font-bold", item.done ? "text-text-muted line-through" : "text-foreground")}>{item.label}</span>
          );
          return (
            <li key={item.id} className="flex items-center gap-2.5">
              {item.done ? <Check className="h-4 w-4 shrink-0 text-green-500" aria-label="Done" /> : <Circle className="h-4 w-4 shrink-0 text-text-muted" aria-label="Not done yet" />}
              {item.link && !item.done ? <Link href={item.link} className="cursor-pointer underline-offset-4 hover:underline">{label}</Link> : label}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
