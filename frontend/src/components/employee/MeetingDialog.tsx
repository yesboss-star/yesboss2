"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { Clock, Users, X } from "lucide-react";
import { cn } from "@/lib/utils";
import type { DayMeeting } from "@/lib/todayCalendar";

export interface Person {
  email: string;
  name: string;
  /** "Sales · Executive" when the company's member list knows it */
  detail?: string;
  you?: boolean;
  organizer?: boolean;
}

const clock = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const initials = (name: string) => name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();

/** The pop-up for one meeting: when it is, and every person in it by name. */
export default function MeetingDialog({ meeting, people, now, onClose }: { meeting: DayMeeting | null; people: Person[]; now: number; onClose: () => void }) {
  const end = meeting?.end ?? (meeting ? meeting.start + 30 * 60_000 : 0);
  const over = !!meeting && now >= end;
  const live = !!meeting && !over && now >= meeting.start;
  const mins = meeting ? Math.max(1, Math.round((meeting.start - now) / 60_000)) : 0;
  const status = !meeting ? "" : live ? "Happening now" : over ? "Finished" : mins < 60 ? `Starts in ${mins} min` : `Starts at ${clock(meeting.start)}`;

  return (
    <Dialog.Root open={!!meeting} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="aura-overlay" />
        <Dialog.Content className="aura-dialog" aria-describedby={undefined}>
          {meeting && (
            <>
              <Dialog.Close className="aura-btn aura-btn-round aura-dialog-close" aria-label="Close">
                <X className="h-4 w-4" />
              </Dialog.Close>
              <span className={cn("aura-chip self-start")} style={{ background: live ? "var(--c-green)" : over ? undefined : "var(--c-pink)" }} data-over={over || undefined}>{status}</span>
              <Dialog.Title className="mt-3 pr-10 text-2xl font-extrabold leading-tight text-foreground">{meeting.title}</Dialog.Title>
              <p className="mt-1 flex items-center gap-2 text-sm font-semibold text-text-muted">
                <Clock className="h-4 w-4" />
                {clock(meeting.start)} – {clock(end)}
              </p>

              <h3 className="aura-eyebrow mt-5 flex items-center gap-2 text-text-muted">
                <Users className="h-4 w-4" /> {people.length} {people.length === 1 ? "person" : "people"}
              </h3>
              <ul className="mt-2 max-h-[45vh] space-y-1 overflow-y-auto pr-1" aria-label={`People in ${meeting.title}`}>
                {people.map((p, i) => (
                  <li key={p.email} className="aura-person" style={{ animationDelay: `${120 + i * 60}ms` }}>
                    <span className="aura-avatar" aria-hidden="true">{initials(p.name) || "?"}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-[15px] font-extrabold text-foreground">
                        {p.name}
                        {p.you && <span className="ml-1.5 text-xs font-bold text-text-muted">(you)</span>}
                      </span>
                      {p.detail && <span className="block truncate text-xs font-bold text-text-muted">{p.detail}</span>}
                      <span className="block truncate text-xs font-semibold text-text-muted">{p.email}</span>
                    </span>
                    {p.organizer && <span className="aura-chip aura-chip-quiet">Organizer</span>}
                  </li>
                ))}
              </ul>
            </>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
