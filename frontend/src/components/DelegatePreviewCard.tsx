"use client";

import { useState } from "react";
import { Sparkles } from "lucide-react";
import { Button } from "@/components/ui";
import { delegateAssigneeLabel, type DelegateParams, type GeneratedSubTask } from "@/stores/sessionStore";

/** Confirmation card shown before a task/goal is created from an AI chat. */
export default function DelegatePreviewCard({
  params,
  subTasks,
  onConfirm,
  disabled,
}: {
  params: DelegateParams;
  subTasks: GeneratedSubTask[];
  onConfirm: (selected: GeneratedSubTask[], dueDate: string | null) => void;
  disabled?: boolean;
}) {
  const [selected, setSelected] = useState<boolean[]>(subTasks.map(() => true));
  // the task always starts with a date (the one in the message, else a suggested one); the person can change or clear it
  const [due, setDue] = useState<string>((params.due_date || "").slice(0, 10));

  const typeLabel =
    params.item_type === "goal" ? "Goal" : params.item_type === "both" ? "Task + Goal" : "Task";

  const toggle = (idx: number) => {
    setSelected((prev) => prev.map((v, i) => (i === idx ? !v : v)));
  };

  const checked = selected.filter((v) => v).length;

  return (
    <div className="rounded-2xl bg-surface border border-primary/20 p-4 space-y-3 min-w-[300px] max-w-[420px]">
      <div className="flex items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-primary/10 text-primary text-[10px] font-semibold uppercase tracking-wider">
          <Sparkles className="w-3 h-3" />
          {typeLabel}
        </span>
        <span className="text-[10px] text-text-muted">Assign to {delegateAssigneeLabel(params)}</span>
      </div>

      <div>
        <p className="text-sm text-foreground font-semibold">{params.title}</p>
        {params.description && <p className="text-xs text-text-muted mt-1">{params.description}</p>}
      </div>

      <label className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-medium text-text-muted">Due date</span>
        <input
          type="date"
          value={due}
          onChange={(e) => setDue(e.target.value)}
          disabled={disabled}
          aria-label="Due date"
          className="cursor-pointer rounded-lg border border-border bg-surface-light px-2 py-1 text-xs"
        />
        {due && params.due_is_default && <span className="text-[10px] text-text-muted">suggested: 3 working days</span>}
        {!due && <span className="text-[10px] text-amber-400">no date: it will show as &quot;no due date&quot; in their To-Do</span>}
      </label>

      {subTasks.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-[10px] font-medium text-text-muted uppercase tracking-wider">
            AI-suggested sub-steps ({checked}/{subTasks.length})
          </p>
          {subTasks.map((st, idx) => (
            <label
              key={idx}
              className="flex items-start gap-2 px-3 py-2 rounded-lg bg-surface-light border border-border cursor-pointer"
            >
              <input
                type="checkbox"
                checked={selected[idx]}
                onChange={() => toggle(idx)}
                disabled={disabled}
                className="mt-0.5"
              />
              <span className="flex-1 text-xs text-foreground">{st.title}</span>
            </label>
          ))}
        </div>
      )}

      <div className="flex items-center gap-2">
        <Button
          onClick={() => onConfirm(subTasks.filter((_, i) => selected[i]), due || null)}
          disabled={disabled || (subTasks.length > 0 && checked === 0)}
          className="cursor-pointer"
          size="sm"
        >
          Assign selected
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => onConfirm([], due || null)}
          disabled={disabled}
          className="cursor-pointer"
        >
          {subTasks.length > 0 ? "Assign without sub-steps" : "Assign"}
        </Button>
      </div>
    </div>
  );
}
