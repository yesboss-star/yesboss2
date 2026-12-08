"use client";

import { useState } from "react";
import { Building2, ChevronDown, MoreHorizontal, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useClickOutside } from "@/hooks/useClickOutside";
import type { ColumnKey } from "@/lib/taskBoard";

export const pill =
  "inline-flex items-center gap-2 rounded-full border-[2.5px] border-outline px-4 py-2 text-sm font-bold shadow-[3px_3px_0_var(--shadow-hard)] transition-all cursor-pointer hover:-translate-x-px hover:-translate-y-px";

const DOT_COLOURS = ["#FFD93D", "#B6F36B", "#7CC8FF", "#FF9FD2", "#C9A7FF", "#FFB36B"];

/** The same colour for the same department name every time. */
export const deptColour = (name: string) => DOT_COLOURS[[...name].reduce((sum, ch) => sum + ch.charCodeAt(0), 0) % DOT_COLOURS.length];

const menuBox = "task-pop absolute z-40 mt-1.5 rounded-2xl border-[2.5px] border-outline bg-surface p-3 shadow-[4px_4px_0_var(--shadow-hard)]";
const menuHeading = "mb-2.5 px-1 text-xs font-extrabold uppercase tracking-wider text-text-muted";

/** "All departments" opens the list of departments; the one you pick shows as a chip you can remove with its x. */
export function DeptPicker({
  options,
  active,
  heading,
  onPick,
  onClear,
}: {
  options: { name: string; count: number }[];
  active: string;
  heading: string;
  onPick: (name: string) => void;
  onClear: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useClickOutside<HTMLDivElement>(() => setOpen(false), open);

  if (active) {
    return (
      <button
        type="button"
        onClick={onClear}
        aria-label={`Clear the ${active} department filter`}
        style={{ background: deptColour(active) }}
        className={cn(pill, "task-pop text-[#111]")}
      >
        {active}
        <X className="h-3.5 w-3.5" strokeWidth={3.4} />
      </button>
    );
  }

  if (options.length === 0) return null;

  return (
    <div ref={ref} className="relative">
      <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} className={cn(pill, "bg-surface text-foreground")}>
        <Building2 className="h-4 w-4" />
        All departments
        <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} strokeWidth={3} />
      </button>
      {open && (
        <div className={cn(menuBox, "left-0 min-w-[18rem] max-w-[min(26rem,calc(100vw-2rem))]")}>
          <p className={menuHeading}>{heading}</p>
          <div className="flex flex-wrap gap-2">
            {options.map((d, i) => (
              <button
                key={d.name}
                type="button"
                onClick={() => {
                  onPick(d.name);
                  setOpen(false);
                }}
                style={{ animationDelay: `${i * 40}ms` }}
                className="task-rise inline-flex cursor-pointer items-center gap-2 rounded-full border-2 border-outline bg-surface px-3.5 py-1.5 text-sm font-bold transition-transform hover:-translate-y-0.5"
              >
                <span className="h-2.5 w-2.5 rounded-full border-2 border-outline" style={{ background: deptColour(d.name) }} />
                {d.name}
                <span className="font-extrabold opacity-60">{d.count}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/** The three dots: choose which of To do / Doing / Done the board shows (any, all, or none). */
export function ColumnPicker({ columns, onToggle }: { columns: { key: ColumnKey; title: string; count: number; on: boolean; dot: string }[]; onToggle: (key: ColumnKey) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useClickOutside<HTMLDivElement>(() => setOpen(false), open);
  const shown = columns.filter((c) => c.on).length;
  const filtered = shown < columns.length;

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-label="Choose columns"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={cn(pill, "px-3", open || filtered ? "bg-highlight text-on-highlight" : "bg-surface text-foreground")}
      >
        <MoreHorizontal className="h-5 w-5" />
        {filtered && <span className="text-xs font-extrabold">{shown}/{columns.length}</span>}
      </button>
      {open && (
        <div className={cn(menuBox, "right-0 min-w-[17rem]")}>
          <p className={menuHeading}>Show on the board</p>
          <div className="flex flex-wrap gap-2">
            {columns.map((c, i) => (
              <button
                key={c.key}
                type="button"
                aria-pressed={c.on}
                onClick={() => onToggle(c.key)}
                style={{ animationDelay: `${i * 40}ms` }}
                className={cn(
                  "task-rise inline-flex cursor-pointer items-center gap-2 rounded-full border-2 border-outline px-3.5 py-1.5 text-sm font-bold transition-transform hover:-translate-y-0.5",
                  c.on ? "bg-highlight text-on-highlight" : "bg-surface text-foreground"
                )}
              >
                <span className="h-2.5 w-2.5 rounded-full border-2 border-outline" style={{ background: c.dot }} />
                {c.title}
                <span className="font-extrabold opacity-60">{c.count}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
