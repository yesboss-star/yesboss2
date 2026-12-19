"use client";

import { useState } from "react";
import { Building2, Check, ChevronDown, MoreHorizontal, Search, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useClickOutside } from "@/hooks/useClickOutside";
import type { ColumnKey } from "@/lib/taskBoard";

export const pill =
  "inline-flex items-center gap-2 rounded-full border-[2.5px] border-outline px-4 py-2 text-sm font-bold shadow-[3px_3px_0_var(--shadow-hard)] transition-all cursor-pointer hover:-translate-x-px hover:-translate-y-px";

/** The small version of `pill`, for phones. */
export const chip =
  "inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border-2 border-outline px-3 py-1 text-[13px] font-bold shadow-[2px_2px_0_var(--shadow-hard)] transition-all cursor-pointer active:translate-x-px active:translate-y-px";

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
  compact = false,
}: {
  options: { name: string; count: number }[];
  active: string;
  heading: string;
  onPick: (name: string) => void;
  onClear: () => void;
  compact?: boolean;
}) {
  const base = compact ? chip : pill;
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const close = () => {
    setOpen(false);
    setQuery("");
  };
  const ref = useClickOutside<HTMLDivElement>(close, open);

  if (active) {
    return (
      <button
        type="button"
        onClick={onClear}
        aria-label={`Clear the ${active} department filter`}
        style={{ background: deptColour(active) }}
        className={cn(base, "task-pop text-[#111]", compact && "max-w-[11rem]")}
      >
        <span className="truncate">{active}</span>
        <X className="h-3.5 w-3.5 flex-shrink-0" strokeWidth={3.4} />
      </button>
    );
  }

  if (options.length === 0) return null;

  // busiest departments first, then A to Z
  const sorted = [...options].sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
  const q = query.trim().toLowerCase();
  const shown = q ? sorted.filter((d) => d.name.toLowerCase().includes(q)) : sorted;

  return (
    <div ref={ref} className="relative">
      <button type="button" aria-expanded={open} onClick={() => (open ? close() : setOpen(true))} className={cn(base, "bg-surface text-foreground")}>
        <Building2 className={compact ? "h-3.5 w-3.5" : "h-4 w-4"} />
        All departments
        <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} strokeWidth={3} />
      </button>
      {open && (
        <div className={cn(menuBox, "left-0 w-[min(22rem,calc(100vw-2rem))]")}>
          <p className={menuHeading}>
            {heading} · {options.length}
          </p>
          {options.length > 6 && (
            <label className="mb-2.5 flex items-center gap-2 rounded-full border-2 border-outline bg-surface-light px-3 py-1.5">
              <Search className="h-3.5 w-3.5 flex-shrink-0 text-text-muted" />
              <input
                autoFocus
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search departments"
                aria-label="Search departments"
                className="min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-text-muted"
              />
            </label>
          )}
          <div className="flex max-h-48 flex-wrap content-start gap-1.5 overflow-y-auto pr-1">
            {shown.map((d, i) => (
              <button
                key={d.name}
                type="button"
                onClick={() => {
                  onPick(d.name);
                  close();
                }}
                style={{ animationDelay: `${Math.min(i, 12) * 25}ms` }}
                className="task-rise inline-flex cursor-pointer items-center gap-1.5 rounded-full border-2 border-outline bg-surface px-2.5 py-1 text-[13px] font-bold transition-transform hover:-translate-y-0.5"
              >
                <span className="h-2 w-2 rounded-full border border-outline" style={{ background: deptColour(d.name) }} />
                {d.name}
                <span className="font-extrabold opacity-60">{d.count}</span>
              </button>
            ))}
            {shown.length === 0 && <p className="px-1 py-3 text-sm text-text-muted">No department matches that.</p>}
          </div>
        </div>
      )}
    </div>
  );
}

/** One icon that opens a short list of choices. `multi`: tick any of them (Long-term / Continuous / Short-term); otherwise pick
 *  one (Everyone / Mine / ...). While something other than the default is chosen, the icon also says what ("Mine", "2/3"). */
export function ChoicePicker<T extends string>({
  label,
  icon: Icon,
  items,
  selected,
  multi,
  onPick,
  summary,
  filtered,
  compact = false,
}: {
  label: string;
  icon: typeof Search;
  items: { id: T; label: string; count?: number; icon?: typeof Search }[];
  selected: T[];
  multi: boolean;
  onPick: (id: T) => void;
  /** Short text beside the icon while a non-default choice is on. */
  summary: string;
  filtered: boolean;
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const ref = useClickOutside<HTMLDivElement>(() => setOpen(false), open);
  const base = compact ? chip : pill;

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-label={filtered ? `${label}: ${summary}` : label}
        title={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={cn(base, !compact && "px-3.5", open || filtered ? "bg-highlight text-on-highlight" : "bg-surface text-foreground")}
      >
        <Icon className={compact ? "h-3.5 w-3.5" : "h-4 w-4"} />
        {filtered && <span className="max-w-[9rem] truncate">{summary}</span>}
        <ChevronDown className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-180")} strokeWidth={3} />
      </button>
      {open && (
        <div className={cn(menuBox, "left-0 min-w-[15rem] max-w-[calc(100vw-2rem)]")} role="listbox" aria-label={label} aria-multiselectable={multi}>
          <p className={menuHeading}>{label}</p>
          <div className="grid gap-1.5">
            {items.map(({ id, label: text, count, icon: ItemIcon }, i) => {
              const on = selected.includes(id);
              return (
                <button
                  key={id}
                  type="button"
                  role="option"
                  aria-selected={on}
                  onClick={() => {
                    onPick(id);
                    if (!multi) setOpen(false);
                  }}
                  style={{ animationDelay: `${i * 30}ms` }}
                  className={cn(
                    "task-rise flex w-full cursor-pointer items-center gap-2.5 rounded-xl border-2 border-outline px-3 py-2 text-left text-sm font-bold transition-transform hover:-translate-y-0.5",
                    on ? "bg-highlight text-on-highlight" : "bg-surface text-foreground"
                  )}
                >
                  <span
                    aria-hidden
                    className={cn("grid h-5 w-5 flex-shrink-0 place-items-center border-2 border-outline bg-background/70", multi ? "rounded-md" : "rounded-full")}
                  >
                    {on && (multi ? <Check className="h-3.5 w-3.5" strokeWidth={4} /> : <span className="h-2.5 w-2.5 rounded-full bg-foreground" />)}
                  </span>
                  {ItemIcon && <ItemIcon className="h-4 w-4 flex-shrink-0" />}
                  <span className="flex-1">{text}</span>
                  {count !== undefined && <span className="rounded-full border-2 border-outline bg-background/60 px-2 text-xs font-extrabold text-foreground">{count}</span>}
                </button>
              );
            })}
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
