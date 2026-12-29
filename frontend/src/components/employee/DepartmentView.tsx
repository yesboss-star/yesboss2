"use client";

import { useState } from "react";
import { Hourglass } from "lucide-react";
import { LAYOUTS, WIDGETS } from "@/components/employee/widgets/registry";
import type { EmployeeHomeData } from "@/lib/employeeDashboard";
import { cn } from "@/lib/utils";

const keyFor = (email: string) => `yb_view_department:${email.toLowerCase()}`;

/** The "View" tab of a person who works in more than one department: a chooser with one chip per department, and under it
 *  that department's own dashboard (Sales shows the live CRM). A department with no dashboard of its own yet says so. */
export default function DepartmentView({ data, reload }: { data: EmployeeHomeData; reload: () => void }) {
  const departments = data.me.departments ?? [];
  const [picked, setPicked] = useState<string>(() => {
    // the department chosen last time, else the first one that has a dashboard
    let saved = "";
    try {
      saved = localStorage.getItem(keyFor(data.me.email)) || "";
    } catch {
      /* private window: just start at the first one */
    }
    return departments.find((d) => d.name === saved)?.name || departments.find((d) => d.pack !== "generic")?.name || departments[0]?.name || "";
  });
  const active = departments.find((d) => d.name === picked) ?? departments[0];
  if (!active) return null;

  const choose = (name: string) => {
    setPicked(name);
    try {
      localStorage.setItem(keyFor(data.me.email), name);
    } catch {
      /* not saved: it just opens on the default next time */
    }
  };

  return (
    <>
      <div role="tablist" aria-label="Your departments" className="flex flex-wrap gap-2">
        {departments.map((d) => {
          const on = d.name === active.name;
          return (
            <button
              key={d.name}
              type="button"
              role="tab"
              aria-selected={on}
              onClick={() => choose(d.name)}
              className={cn(
                "cursor-pointer rounded-full border-2 px-4 py-1.5 text-sm font-bold transition-colors",
                on ? "border-outline bg-highlight text-on-highlight" : "border-border text-foreground hover:bg-foreground/5",
              )}
            >
              {d.name}
            </button>
          );
        })}
      </div>

      {active.pack === "generic" ? (
        <section className="aura-card flex flex-wrap items-center gap-4" aria-label={`${active.name} dashboard`}>
          <span className="grid h-12 w-12 flex-none place-items-center rounded-2xl border-2 border-outline bg-highlight text-on-highlight"><Hourglass className="h-6 w-6" aria-hidden /></span>
          <div className="min-w-0 flex-1">
            <h2 className="aura-title">{active.name} does not have its own dashboard yet</h2>
            <p className="text-sm text-text-muted">Your tasks, meetings and goals are on My Day. When a {active.name} dashboard is added, it shows up here.</p>
          </div>
        </section>
      ) : (
        LAYOUTS.pack.map((id) => {
          const Widget = WIDGETS[id];
          return <Widget key={`${active.pack}-${id}`} home={data} reload={reload} pack={active.pack} />;
        })
      )}
    </>
  );
}
