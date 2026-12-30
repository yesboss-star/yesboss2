"use client";

/**
 * The parts "New goal" and "New task" share, so both windows look and behave the same:
 *  - ModalShell: a window with a header that is always visible, a body that scrolls, and a footer that stays put
 *  - Field / Segmented: a small label over a control, and a pill switch for a few choices
 *  - DraftNotice: "we brought back what you were writing" with a Start fresh link
 *  - VisibilityChoice: "Only for me" or "Share with owner" (an employee's own task or goal)
 *  - DepartmentSelect, PersonMultiSelect: the two searchable lists
 */

import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, Check, ChevronDown, Lock, Users, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useClickOutside } from "@/hooks/useClickOutside";
import { useBodyScrollLock } from "@/hooks/useBodyScrollLock";

/** A text box, date box or drop-down. */
export const FIELD =
  "w-full rounded-xl border-2 border-outline bg-surface px-3.5 py-2.5 text-sm outline-none transition-shadow placeholder:text-text-muted focus:shadow-[0_0_0_3px_var(--highlight)]";

/** The main button at the bottom: strong when it can be pressed, plainly grey when it can't. */
export const PRIMARY_BUTTON =
  "flex flex-1 cursor-pointer items-center justify-center gap-2 rounded-full border-[2.5px] border-outline bg-accent px-5 py-2.5 text-sm font-bold text-white shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:cursor-not-allowed disabled:translate-x-0 disabled:translate-y-0 disabled:bg-surface-light disabled:text-text-muted disabled:shadow-none";
export const SECONDARY_BUTTON = "cursor-pointer rounded-full border-[2.5px] border-outline bg-surface px-5 py-2.5 text-sm font-bold transition-transform hover:-translate-y-px";

export function ModalShell({
  title,
  onClose,
  onBack,
  onSubmit,
  footer,
  aside,
  wide = false,
  children,
}: {
  title: string;
  onClose: () => void;
  onBack?: () => void;
  onSubmit: (e: FormEvent) => void;
  footer: ReactNode;
  /** A second column on the right (task suggestions). */
  aside?: ReactNode;
  wide?: boolean;
  children: ReactNode;
}) {
  // the page behind must not scroll while this window is open
  useBodyScrollLock(true);

  if (typeof document === "undefined") return null;

  // Drawn straight into <body>: inside the page it could slip under the top bar (that is what cut the title off before)
  return createPortal(
    <div className="fixed inset-0 z-[80] flex items-center justify-center p-3 sm:p-6" role="dialog" aria-modal="true" aria-label={title}>
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <form
        onSubmit={onSubmit}
        className={cn(
          "task-sheet relative flex max-h-full w-full flex-col overflow-hidden rounded-3xl border-[2.5px] border-outline bg-surface shadow-[6px_6px_0_var(--shadow-hard)]",
          wide ? "max-w-[52rem]" : "max-w-[34rem]"
        )}
      >
        <header className="flex flex-shrink-0 items-center justify-between gap-3 border-b-2 border-outline px-5 py-3 sm:px-6">
          <h2 className="text-lg font-extrabold">{title}</h2>
          <div className="flex items-center gap-1.5">
            {onBack && (
              <button type="button" onClick={onBack} aria-label="Back" className="grid h-9 w-9 cursor-pointer place-items-center rounded-full border-2 border-outline transition-transform hover:-rotate-6">
                <ArrowLeft className="h-4 w-4" />
              </button>
            )}
            <button type="button" onClick={onClose} aria-label="Close" className="grid h-9 w-9 cursor-pointer place-items-center rounded-full border-2 border-outline transition-transform hover:rotate-90">
              <X className="h-4 w-4" />
            </button>
          </div>
        </header>

        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain md:flex-row md:overflow-hidden">
          <div className="min-w-0 flex-1 space-y-5 px-5 py-5 sm:px-6 md:overflow-y-auto md:overscroll-contain">{children}</div>
          {aside}
        </div>

        <footer className="flex flex-shrink-0 gap-3 border-t-2 border-outline bg-surface px-5 py-3.5 sm:px-6">{footer}</footer>
      </form>
    </div>,
    document.body
  );
}

/** A small label over a control. */
export function Field({ label, htmlFor, icon: Icon, hint, className, children }: { label: string; htmlFor?: string; icon?: typeof Users; hint?: string; className?: string; children: ReactNode }) {
  return (
    <div className={cn("min-w-0", className)}>
      <label htmlFor={htmlFor} className="mb-1.5 flex items-center gap-1.5 text-[13px] font-bold text-text-muted">
        {Icon && <Icon className="h-3.5 w-3.5" />}
        {label}
        {hint && <span className="font-medium opacity-80">· {hint}</span>}
      </label>
      {children}
    </div>
  );
}

/** Shown when the window opened with text brought back from an earlier visit. */
export function DraftNotice({ onStartFresh }: { onStartFresh: () => void }) {
  return (
    <p className="-mb-1 flex flex-wrap items-center gap-x-2 text-xs text-text-muted" role="status">
      We brought back what you were writing.
      <button type="button" onClick={onStartFresh} className="cursor-pointer font-bold text-foreground underline underline-offset-2">
        Start fresh
      </button>
    </p>
  );
}

/** An employee decides who sees what they make: only them (the starting choice) or the owner as well. */
export function VisibilityChoice({ shared, onChange, what }: { shared: boolean; onChange: (shared: boolean) => void; what: "task" | "goal" }) {
  return (
    <Field label="Who can see this" icon={Lock}>
      <Segmented
        label="Who can see this"
        value={shared ? "share" : "me"}
        onChange={(id) => onChange(id === "share")}
        options={[{ id: "me", label: "Only for me" }, { id: "share", label: "Share with owner" }]}
      />
      <p className="mt-1.5 text-xs text-text-muted">
        {shared
          ? `The owner sees this ${what} too, and approves it when it is done.`
          : `Only you see this ${what}. No approval is needed: it moves through To do, Doing and Done on your side.`}
      </p>
    </Field>
  );
}

/** A few choices in one pill: one is lit. */
export function Segmented<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: { id: T; label: string }[]; onChange: (id: T) => void }) {
  return (
    <div role="group" aria-label={label} className="flex w-full rounded-full border-2 border-outline bg-background p-0.5">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          aria-pressed={value === o.id}
          onClick={() => onChange(o.id)}
          className={cn(
            "flex-1 cursor-pointer whitespace-nowrap rounded-full px-3 py-1.5 text-sm font-bold transition-colors",
            value === o.id ? "bg-highlight text-on-highlight shadow-[1px_1px_0_var(--shadow-hard)]" : "text-text-muted hover:text-foreground"
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

const menu = "task-pop absolute z-50 mt-1 max-h-52 w-full overflow-y-auto rounded-2xl border-[2.5px] border-outline bg-background shadow-[4px_4px_0_var(--shadow-hard)]";

/** One department: type it, or pick from the list (the organisation's own departments first). */
export function DepartmentSelect({ id, value, options, onChange }: { id: string; value: string; options: string[]; onChange: (dept: string) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useClickOutside<HTMLDivElement>(() => setOpen(false), open);
  const q = value.trim().toLowerCase();
  const shown = useMemo(() => {
    const exact = options.some((o) => o.toLowerCase() === q);
    return (exact || !q ? options : options.filter((o) => o.toLowerCase().includes(q))).slice(0, 10);
  }, [options, q]);

  return (
    <div ref={ref} className="relative">
      <input
        id={id}
        type="text"
        value={value}
        autoComplete="off"
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        placeholder="Pick or type a department"
        className={cn(FIELD, "pr-16")}
      />
      <div className="absolute right-2.5 top-1/2 flex -translate-y-1/2 items-center gap-1">
        {value && (
          <button type="button" aria-label="Clear department" onClick={() => onChange("")} className="grid h-6 w-6 cursor-pointer place-items-center rounded-full text-text-muted hover:text-foreground">
            <X className="h-3.5 w-3.5" />
          </button>
        )}
        <button type="button" tabIndex={-1} aria-label="Show departments" onClick={() => setOpen((v) => !v)} className="grid h-6 w-6 cursor-pointer place-items-center text-text-muted">
          <ChevronDown className={cn("h-4 w-4 transition-transform", open && "rotate-180")} />
        </button>
      </div>
      {open && shown.length > 0 && (
        <div className={menu} role="listbox" aria-label="Departments">
          {shown.map((d) => (
            <button
              key={d}
              type="button"
              role="option"
              aria-selected={d === value}
              onClick={() => {
                onChange(d);
                setOpen(false);
              }}
              className={cn("flex w-full cursor-pointer items-center gap-2 px-4 py-2.5 text-left text-sm font-semibold hover:bg-surface", d === value && "bg-highlight/40")}
            >
              <span className="flex-1">{d}</span>
              {d === value && <Check className="h-4 w-4" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

type Member = { id: string; email: string; full_name: string; department: string; departments?: string[]; role: string };

/** Pick one or more people (search by name or email). */
export function PersonMultiSelect({
  label,
  valueIds,
  valueNames,
  members,
  filterDept,
  onChange,
}: {
  label: string;
  valueIds: string[];
  valueNames: string[];
  members: Member[];
  filterDept?: string | null;
  onChange: (ids: string[], names: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const ref = useClickOutside<HTMLDivElement>(() => setOpen(false), open);

  const filtered = members.filter((m) => {
    // a person in several departments is found under each of them
    const deptMatch = !filterDept || [m.department, ...(m.departments || [])].some((d) => d?.trim().toLowerCase() === filterDept.trim().toLowerCase());
    const q = query.toLowerCase();
    return deptMatch && (m.full_name.toLowerCase().includes(q) || m.email.toLowerCase().includes(q));
  });

  const toggleMember = (email: string, name: string) => {
    if (valueIds.includes(email)) {
      onChange(valueIds.filter((x) => x !== email), valueNames.filter((n) => n !== name));
    } else {
      onChange([...valueIds, email], [...valueNames, name]);
    }
    setQuery("");
  };

  return (
    <div ref={ref} className="relative">
      <label className="mb-1.5 flex items-center gap-1.5 text-[13px] font-bold text-text-muted">
        <Users className="h-3.5 w-3.5" />
        {label}
      </label>
      {valueIds.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {valueIds.map((id, i) => (
            <span key={id} className="inline-flex items-center gap-1 rounded-full border-2 border-outline bg-highlight px-2.5 py-0.5 text-xs font-bold text-on-highlight">
              {valueNames[i] || id}
              <button type="button" aria-label={`Remove ${valueNames[i] || id}`} onClick={() => onChange(valueIds.filter((_, j) => j !== i), valueNames.filter((_, j) => j !== i))} className="cursor-pointer">
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}
      <div className="relative">
        <input
          type="text"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          placeholder="Type a name to search"
          className={cn(FIELD, "pr-10")}
        />
        <ChevronDown className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-text-muted" />
      </div>
      {open && (
        <div className={menu}>
          {filtered.length > 0 ? (
            filtered.slice(0, 8).map((m) => {
              const selected = valueIds.includes(m.email);
              return (
                <button
                  key={m.email}
                  type="button"
                  onClick={() => toggleMember(m.email, m.full_name)}
                  className={cn("flex w-full cursor-pointer items-center gap-2 px-4 py-2.5 text-left text-sm hover:bg-surface", selected && "bg-highlight/40")}
                >
                  <span className={cn("flex h-4 w-4 flex-shrink-0 items-center justify-center rounded border-2", selected ? "border-outline bg-highlight text-on-highlight" : "border-border")}>
                    {selected && <Check className="h-3 w-3" strokeWidth={4} />}
                  </span>
                  <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full bg-primary/10 text-[10px] font-medium text-primary">{m.full_name.charAt(0)}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{m.full_name}</span>
                    <span className="block truncate text-[10px] text-text-muted">
                      {m.email} &middot; {m.department || m.role}
                    </span>
                  </span>
                </button>
              );
            })
          ) : (
            <div className="p-3 text-xs text-text-muted">No matching members found</div>
          )}
        </div>
      )}
    </div>
  );
}

/** The departments to offer: the organisation's own first, then the common ones, no repeats. */
export function departmentOptions(members: { department?: string }[], common: string[]) {
  const own = Array.from(new Set(members.map((m) => (m.department || "").trim()).filter(Boolean))).sort((a, b) => a.localeCompare(b));
  const seen = new Set(own.map((d) => d.toLowerCase()));
  return [...own, ...common.filter((d) => !seen.has(d.toLowerCase()))];
}
