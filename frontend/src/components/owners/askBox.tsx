import { ArrowRight } from "lucide-react";
import type { KeyboardEvent } from "react";

/** Props that make a box tappable: it opens Let's Talk (Dashboard tag) with this box's question and numbers. */
export function askProps(go: () => void, label: string) {
  return {
    role: "button" as const,
    tabIndex: 0,
    "aria-label": `${label}. Ask in Let's Talk.`,
    onClick: go,
    onKeyDown: (e: KeyboardEvent) => {
      if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
        e.preventDefault();
        go();
      }
    },
  };
}
export const ASK_BOX = "cursor-pointer transition-all hover:-translate-x-px hover:-translate-y-px hover:border-outline focus-visible:outline-2 focus-visible:outline-highlight";
export function AskMark() {
  return (
    <span className="mt-1.5 inline-flex items-center gap-1 text-[11px] font-bold text-foreground/80">
      Ask in Let&apos;s Talk <ArrowRight className="h-3 w-3" />
    </span>
  );
}

