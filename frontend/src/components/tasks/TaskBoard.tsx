"use client";

import { useState } from "react";
import TaskBoardCard, { type BoardMember } from "@/components/TaskBoardCard";
import { cn } from "@/lib/utils";
import type { Task } from "@/stores/taskStore";
import type { BoardColumn } from "@/lib/taskBoard";

const COLUMN_PREVIEW = 8;

const GRID: Record<number, string> = {
  1: "lg:grid-cols-1",
  2: "lg:grid-cols-2",
  3: "lg:grid-cols-3",
};

interface Props {
  /** The columns to show (already filtered to the ones the person turned on). */
  columns: BoardColumn[];
  /** On a phone one column is shown at a time (the page has tabs for it), without its coloured heading or frame. */
  phone?: boolean;
  isOwner: boolean;
  members: BoardMember[];
  filtering: boolean;
  onError: (message: string) => void;
  onOpen: (taskId: string) => void;
  assigneeOf: (task: Task) => string;
  departmentsOf: (task: Task) => string[];
  goalTitleOf: (task: Task) => string | undefined;
  sharedLabelOf: (task: Task) => string | null;
}

/** To do / Doing / Done as cards, each column showing its first few and a "Show all" button. */
export default function TaskBoard({ columns, phone, isOwner, members, filtering, onError, onOpen, assigneeOf, departmentsOf, goalTitleOf, sharedLabelOf }: Props) {
  const [expanded, setExpanded] = useState<string[]>([]);

  if (columns.length === 0) return null;

  return (
    <div className={cn("grid grid-cols-1 items-start gap-5", GRID[columns.length] || "lg:grid-cols-3")}>
      {columns.map((col, colIndex) => {
        const open = expanded.includes(col.key);
        const shown = open ? col.tasks : col.tasks.slice(0, COLUMN_PREVIEW);
        return (
          <section key={col.key} aria-label={col.title} style={{ animationDelay: `${colIndex * 80}ms` }} className={cn("task-rise min-w-0", !phone && "glass rounded-3xl p-3.5")}>
            <header className={cn("mb-3.5 flex items-center gap-2.5 rounded-2xl border-[2.5px] border-[#111] px-4 py-2.5 text-[#111]", col.head, phone && "hidden")}>
              <h2 className="text-lg font-bold">{col.title}</h2>
              <span className="ml-auto rounded-full border-2 border-[#111] bg-white px-2.5 text-sm font-extrabold">{col.tasks.length}</span>
            </header>
            <div className={cn("space-y-3", phone && "space-y-2.5")}>
              {shown.map((task, idx) => (
                <TaskBoardCard
                  key={task.id || task._id || `task-${idx}`}
                  index={idx}
                  task={task}
                  assignee={assigneeOf(task)}
                  members={members}
                  isOwner={isOwner}
                  onError={onError}
                  onOpen={onOpen}
                  departments={departmentsOf(task)}
                  goalTitle={goalTitleOf(task)}
                  sharedLabel={sharedLabelOf(task)}
                />
              ))}
              {shown.length === 0 && <p className="py-6 text-center text-sm font-semibold text-text-muted">{filtering ? "No matching tasks" : col.empty}</p>}
            </div>
            {col.tasks.length > COLUMN_PREVIEW && (
              <button
                type="button"
                onClick={() => setExpanded((cur) => (cur.includes(col.key) ? cur.filter((k) => k !== col.key) : [...cur, col.key]))}
                className="mt-3 w-full cursor-pointer py-2 text-sm font-bold text-text-muted hover:text-foreground"
              >
                {open ? "Show fewer" : `Show all ${col.tasks.length}`}
              </button>
            )}
          </section>
        );
      })}
    </div>
  );
}
