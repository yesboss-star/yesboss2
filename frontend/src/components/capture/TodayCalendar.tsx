"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Calendar, Check, Clock, Users, Video } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { getCalendarBase } from "@/lib/calendar";
import { useOrgChartStore } from "@/stores/orgChartStore";
import { cn, getAuthHeaders } from "@/lib/utils";
import { openBookInLetsTalk } from "@/lib/dashboardTalk";

interface Meeting {
  id: string;
  title: string;
  start: number;
  end: number;
  emails: string[];
  /** names the calendar itself gives for guests (used when the company's member list does not have them) */
  guestNames: Record<string, string>;
  /** the video room (Zoho Meeting / Google Meet), when the meeting has one */
  link?: string;
}

type Load = "loading" | "ok" | "not_connected" | "failed";

const timeOf = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
/** "5:00 – 6:00 PM" (the AM/PM is written once when both ends share it). */
function rangeOf(start: number, end: number) {
  const a = timeOf(start);
  const b = timeOf(end);
  const ampm = (t: string) => t.match(/\s?([AaPp][Mm])$/)?.[1]?.toLowerCase();
  return ampm(a) && ampm(a) === ampm(b) ? `${a.replace(/\s?[AaPp][Mm]$/, "")} – ${b}` : `${a} – ${b}`;
}
const MIN_FREE = 30 * 60000; // a gap shorter than this is not offered as free time
const nameFromEmail = (e: string) => e.split("@")[0].replace(/[._-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

/** Google gives "2026-12-17T14:30:00+05:30" (or a plain date for all-day events); Zoho gives "20261217T143000+0530". */
function parseWhen(value: string): number | null {
  if (!value) return null;
  const z = value.match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z|[+-]\d{4})?$/);
  if (z) {
    const zone = z[7] === "Z" ? "Z" : z[7] ? `${z[7].slice(0, 3)}:${z[7].slice(3)}` : "";
    const ms = Date.parse(`${z[1]}-${z[2]}-${z[3]}T${z[4]}:${z[5]}:${z[6]}${zone}`);
    return Number.isFinite(ms) ? ms : null;
  }
  if (!value.includes("T")) return null; // an all-day event has no meeting time to show
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

/** Today's meetings from the owner's connected calendar (Google, or Zoho when that is the one connected).
 *  Each row shows the start and end time, the name and how many people are in it, the owner included. A meeting whose time is over is
 *  only a little lighter and gets a green "Done" tick (it is not crossed out, so it never looks cancelled). Gaps of 30 minutes or more
 *  between meetings show as free time; tap one that is still ahead to book a meeting in it. Tap a row to see who is in it. Nothing here changes the calendar. */
export default function TodayCalendar() {
  const { user } = useAuth();
  const router = useRouter();
  const { members } = useOrgChartStore();
  const me = (user?.email || "").toLowerCase();
  const [meetings, setMeetings] = useState<Meeting[]>([]);
  const [load, setLoad] = useState<Load>("loading");
  const [now, setNow] = useState(() => Date.now());
  const [open, setOpen] = useState<string | null>(null);

  // the clock decides which meetings are over, so look at it again every half minute
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 30000);
    return () => window.clearInterval(t);
  }, []);

  // the day's meetings: read now, again every 5 minutes, and when the owner comes back to this tab
  useEffect(() => {
    let alive = true;
    const read = async () => {
      const from = new Date();
      from.setHours(0, 0, 0, 0);
      const to = new Date(from);
      to.setDate(to.getDate() + 1);
      const base = getCalendarBase();
      const zoho = base.includes("/zoho/");
      const ymd = (d: Date) => `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
      const qs = zoho
        ? `from=${ymd(from)}&to_date=${ymd(to)}&limit=100&detail=true`
        : `from=${encodeURIComponent(from.toISOString())}&to_date=${encodeURIComponent(to.toISOString())}&limit=100&detail=true`;
      try {
        const res = await fetch(`${base}/events?${qs}`, { headers: { ...getAuthHeaders() } });
        if (!alive) return;
        if (res.status === 400) {
          setLoad("not_connected");
          return;
        }
        if (!res.ok) throw new Error(String(res.status));
        const body = await res.json();
        const dayStart = from.getTime();
        const dayEnd = to.getTime();
        const list: Meeting[] = [];
        for (const ev of body.events || []) {
          const start = parseWhen(ev.start);
          if (start == null || start < dayStart || start >= dayEnd) continue;
          const end = parseWhen(ev.end) ?? start + 30 * 60000;
          const guests = (ev.attendees || []) as { email?: string; name?: string }[];
          const emails = guests.map((a) => String(a.email || "").toLowerCase()).filter(Boolean);
          const guestNames: Record<string, string> = {};
          for (const a of guests) if (a.email && a.name) guestNames[String(a.email).toLowerCase()] = String(a.name);
          list.push({ id: String(ev._id || ev.google_event_id || ev.zoho_event_id || `${start}-${ev.title}`), title: String(ev.title || "Meeting"), start, end, emails, guestNames, link: ev.meeting_link ? String(ev.meeting_link) : undefined });
        }
        list.sort((a, b) => a.start - b.start);
        setMeetings(list);
        setLoad("ok");
      } catch {
        if (alive) setLoad((cur) => (cur === "ok" ? cur : "failed")); // keep showing what we have if a later read fails
      }
    };
    void read();
    const t = window.setInterval(read, 5 * 60000);
    const onFocus = () => void read();
    window.addEventListener("focus", onFocus);
    return () => {
      alive = false;
      window.clearInterval(t);
      window.removeEventListener("focus", onFocus);
    };
  }, []);

  // names come from the company's members, which the Dashboard has already loaded (useMyWork); anyone else shows by email
  const nameOf = useMemo(() => {
    const byEmail = new Map<string, string>();
    for (const m of members || []) if (m.email) byEmail.set(m.email.toLowerCase(), m.full_name);
    return (email: string, calendarName?: string) => (email === me ? "You" : byEmail.get(email) || calendarName || nameFromEmail(email));
  }, [members, me]);

  if (load === "loading") return null;
  if (load !== "ok") {
    return (
      <p role="status" className="mt-3 text-xs font-semibold text-text-muted">
        {load === "not_connected" ? "Connect your calendar in Settings to see today's meetings here." : "I couldn't read today's calendar just now."}
      </p>
    );
  }

  const done = meetings.filter((m) => now >= m.end).length;

  // Free time: the gaps between two meetings that last 30 minutes or more (no working hours are assumed).
  // A gap that is still ahead can be tapped to book a meeting in it; a gap that has gone by is shown lighter.
  type Row = { kind: "meeting"; m: Meeting } | { kind: "free"; from: number; to: number };
  const rows: Row[] = [];
  let busyUntil = 0;
  meetings.forEach((m, i) => {
    if (i > 0 && m.start - busyUntil >= MIN_FREE) rows.push({ kind: "free", from: busyUntil, to: m.start });
    rows.push({ kind: "meeting", m });
    busyUntil = Math.max(busyUntil, m.end);
  });

  const bookIn = (from: number, to: number) => {
    const start = Math.max(from, Math.ceil(now / 300000) * 300000); // a gap that has already begun is booked from the next 5 minutes
    const dur = to - start >= 60 * 60000 ? "1 hour" : "30 minutes";
    openBookInLetsTalk(router, `Set up a meeting today at ${timeOf(start)} for ${dur} with `);
  };

  return (
    <section aria-label="Today's Calendar" className="mt-3 rounded-2xl border-2 border-outline bg-surface-light p-3">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <Calendar className="h-4 w-4" />
        <h3 className="text-sm font-bold">Today&apos;s Calendar</h3>
        <span className="ml-auto text-[11px] font-semibold text-text-muted">
          {new Date(now).toLocaleDateString([], { weekday: "long", day: "numeric", month: "short" })}
          {meetings.length ? ` · ${done} of ${meetings.length} done` : ""}
        </span>
      </div>
      {meetings.length === 0 ? (
        <p className="py-1 text-sm font-semibold text-text-muted">No meetings today.</p>
      ) : (
        <ul>
          {rows.map((row, i) => {
            if (row.kind === "free") {
              const startsNow = now > row.from;
              const left = row.to - Math.max(row.from, now);
              const label = startsNow && row.to > now ? `Free now – ${timeOf(row.to)}` : `Free ${rangeOf(row.from, row.to)}`;
              const line = cn("flex w-full items-center gap-2 rounded-xl px-1.5 py-1.5 text-left text-xs font-bold", i > 0 && "border-t border-dashed border-outline/40");
              if (left >= MIN_FREE) {
                return (
                  <li key={`free-${row.from}`}>
                    <button
                      type="button"
                      onClick={() => bookIn(row.from, row.to)}
                      aria-label={`${label}. Book a meeting in this time.`}
                      className={cn(line, "cursor-pointer text-emerald-600 hover:bg-emerald-500/10 dark:text-emerald-300")}
                    >
                      <Clock className="h-3.5 w-3.5 flex-shrink-0" />
                      <span className="tabular-nums">{label}</span>
                      <span className="ml-auto inline-flex items-center gap-1 rounded-full border border-emerald-500/50 px-2 py-px text-[11px] font-extrabold">
                        Book a meeting <ArrowRight className="h-3 w-3" strokeWidth={3} />
                      </span>
                    </button>
                  </li>
                );
              }
              return (
                <li key={`free-${row.from}`} className={cn(line, "text-text-muted")}>
                  <Clock className="h-3.5 w-3.5 flex-shrink-0" />
                  <span className="tabular-nums">{label}</span>
                </li>
              );
            }
            const m = row.m;
            const over = now >= m.end;
            const live = !over && now >= m.start;
            const people = Array.from(new Set([me, ...m.emails].filter(Boolean)));
            const count = Math.max(1, people.length);
            const isOpen = open === m.id;
            const panel = `who-${i}`;
            return (
              <li key={m.id} className={cn("rounded-xl", i > 0 && "border-t border-dashed border-outline/40", live && "bg-highlight/20")}>
                <button
                  type="button"
                  aria-expanded={isOpen}
                  aria-controls={panel}
                  onClick={() => setOpen(isOpen ? null : m.id)}
                  className="grid w-full cursor-pointer grid-cols-[8.5rem_minmax(0,1fr)_auto] items-center gap-2 rounded-xl px-1.5 py-2 text-left text-sm font-bold hover:bg-foreground/5 sm:grid-cols-[9.75rem_minmax(0,1fr)_auto] sm:gap-3"
                >
                  <span className={cn("whitespace-nowrap text-[13px] tabular-nums", over && "text-text-muted")}>{rangeOf(m.start, m.end)}</span>
                  <span className={cn("min-w-0 break-words", over && "text-text-muted")}>
                    {m.title}
                    {live && <span className="ml-2 rounded-full border border-outline bg-highlight px-2 py-px text-[11px] font-extrabold text-on-highlight">Now</span>}
                    {over && (
                      <span className="ml-2 inline-flex items-center gap-0.5 rounded-full bg-emerald-500/15 px-1.5 py-px align-middle text-[11px] font-extrabold text-emerald-600 dark:text-emerald-300">
                        <Check className="h-3 w-3" strokeWidth={3.5} /> Done
                      </span>
                    )}
                  </span>
                  <span
                    aria-label={`${count} ${count === 1 ? "person" : "people"}`}
                    className={cn(
                      "inline-flex items-center gap-1 rounded-full border-2 border-outline px-2 py-0.5 text-xs font-extrabold tabular-nums transition-colors",
                      isOpen && !over ? "bg-highlight text-on-highlight" : "bg-surface"
                    )}
                  >
                    <Users className="h-3.5 w-3.5" />
                    {count}
                  </span>
                </button>
                {m.link && !over && (
                  <a
                    href={m.link}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={`Join ${m.title}`}
                    className="mb-2 ml-1.5 inline-flex items-center gap-1.5 rounded-full border-2 border-outline bg-primary px-3 py-1 text-xs font-extrabold text-on-primary hover:underline sm:ml-[10.25rem]"
                  >
                    <Video className="h-3.5 w-3.5" /> Join meeting
                  </a>
                )}
                <div id={panel} className={cn("grid transition-[grid-template-rows] duration-500 ease-out", isOpen ? "grid-rows-[1fr]" : "grid-rows-[0fr]")}>
                  <div className={cn("min-h-0 overflow-hidden", !isOpen && "invisible")}>
                    <ul role="list" aria-label={`People in ${m.title}`} className="flex flex-wrap gap-2 px-1.5 pb-3 pt-0.5 sm:pl-[10.25rem]">
                      {people.map((e, k) => {
                        const nm = nameOf(e, m.guestNames[e]);
                        return (
                          <li
                            key={e}
                            style={{ transitionDelay: isOpen ? `${k * 70 + 120}ms` : "0ms" }}
                            className={cn(
                              "inline-flex items-center gap-1.5 rounded-full border-2 border-outline bg-surface py-0.5 pl-0.5 pr-2.5 text-xs font-bold transition-all duration-300",
                              isOpen ? "translate-y-0 scale-100 opacity-100" : "translate-y-2 scale-75 opacity-0"
                            )}
                          >
                            <span className="grid h-6 w-6 place-items-center rounded-full border border-outline bg-highlight text-[10px] font-extrabold text-on-highlight">
                              {nm === "You" ? "Y" : nm.split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase()}
                            </span>
                            {nm}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
