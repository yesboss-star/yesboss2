"use client";

import { useEffect, useState } from "react";
import { getCalendarBase } from "@/lib/calendar";
import { getAuthHeaders } from "@/lib/utils";
import { useGoogleStore } from "@/stores/googleStore";
import { useZohoStore } from "@/stores/zohoStore";

export interface Guest {
  email: string;
  /** the name the calendar itself gives for this guest */
  name?: string;
}

export interface CalendarMeeting {
  id: string;
  title: string;
  start: number;
  end: number;
  guests: Guest[];
  organizer?: string;
  /** the video room (Zoho Meeting / Google Meet), when the meeting has one */
  link?: string;
}

export type CalendarState = "loading" | "ok" | "not_connected" | "failed";

/** Google gives "2026-12-17T14:30:00+05:30" (or a plain date for all-day events); Zoho gives "20261217T143000+0530". */
export function parseWhen(value: string): number | null {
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

const ymd = (d: Date) => `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;

/**
 * Today's meetings from the calendar the person connected in Settings (Google, or Zoho). Read now, then every minute,
 * and again the moment they come back to the tab, so the page follows the calendar as it changes.
 */
export function useTodayCalendar(everyMs = 60_000): { meetings: CalendarMeeting[]; state: CalendarState } {
  const [meetings, setMeetings] = useState<CalendarMeeting[]>([]);
  const [state, setState] = useState<CalendarState>("loading");

  useEffect(() => {
    let alive = true;
    let statusChecked = false;
    const read = async () => {
      try {
        if (!statusChecked) {
          // which calendar is connected decides which service to ask
          await Promise.allSettled([useZohoStore.getState().checkStatus(), useGoogleStore.getState().checkStatus()]);
          statusChecked = true;
        }
        const from = new Date();
        from.setHours(0, 0, 0, 0);
        const to = new Date(from);
        to.setDate(to.getDate() + 1);
        const base = getCalendarBase();
        const qs = base.includes("/zoho/")
          ? `from=${ymd(from)}&to_date=${ymd(to)}&limit=100&detail=true`
          : `from=${encodeURIComponent(from.toISOString())}&to_date=${encodeURIComponent(to.toISOString())}&limit=100&detail=true`;
        const res = await fetch(`${base}/events?${qs}`, { headers: { ...getAuthHeaders() } });
        if (!alive) return;
        if (res.status === 400) {
          setState("not_connected");
          return;
        }
        if (!res.ok) throw new Error(String(res.status));
        const body = await res.json();
        const list: CalendarMeeting[] = [];
        for (const ev of body.events || []) {
          const start = parseWhen(ev.start);
          if (start == null || start < from.getTime() || start >= to.getTime()) continue;
          const end = parseWhen(ev.end) ?? start + 30 * 60_000;
          const guests: Guest[] = ((ev.attendees || []) as { email?: string; name?: string }[])
            .filter((a) => a.email)
            .map((a) => ({ email: String(a.email).toLowerCase(), name: a.name ? String(a.name) : undefined }));
          const org = ev.organizer;
          const organizer = String((typeof org === "string" ? org : org?.email) || "").toLowerCase() || undefined;
          list.push({ id: String(ev._id || ev.google_event_id || ev.zoho_event_id || `${start}-${ev.title}`), title: String(ev.title || "Meeting"), start, end, guests, organizer, link: ev.meeting_link ? String(ev.meeting_link) : undefined });
        }
        list.sort((a, b) => a.start - b.start);
        setMeetings(list);
        setState("ok");
      } catch {
        if (alive) setState((cur) => (cur === "ok" ? cur : "failed")); // keep showing what we have if a later read fails
      }
    };
    void read();
    const timer = window.setInterval(() => document.visibilityState === "visible" && void read(), everyMs);
    const wake = () => document.visibilityState === "visible" && void read();
    window.addEventListener("focus", wake);
    document.addEventListener("visibilitychange", wake);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener("focus", wake);
      document.removeEventListener("visibilitychange", wake);
    };
  }, [everyMs]);

  return { meetings, state };
}

export interface DayMeeting {
  id: string;
  title: string;
  start: number;
  end: number | null;
  people: Guest[];
  organizer?: string;
  link?: string;
}

const sameTitle = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** "16:30" on today's date, as a time stamp. */
function todayAt(time: string): number | null {
  const m = /^(\d{1,2}):(\d{2})/.exec(time || "");
  if (!m) return null;
  const d = new Date();
  d.setHours(Number(m[1]), Number(m[2]), 0, 0);
  return d.getTime();
}

/**
 * The calendar's meetings plus the ones booked inside YesBoss, each meeting once. A meeting that is in both
 * (same title, starting within five minutes) keeps the calendar's version and borrows the guests it lacks.
 */
export function mergeMeetings(
  calendar: CalendarMeeting[],
  booked: { id: string; title: string; start: string; end: string; attendees?: string[]; organizer?: string; meeting_link?: string }[],
): DayMeeting[] {
  const out: DayMeeting[] = calendar.map((m) => ({ id: m.id, title: m.title, start: m.start, end: m.end, people: m.guests, organizer: m.organizer, link: m.link }));
  for (const b of booked) {
    const start = todayAt(b.start);
    if (start === null) continue;
    const end = todayAt(b.end);
    const guests: Guest[] = (b.attendees || []).map((email) => ({ email }));
    const twin = out.find((m) => sameTitle(m.title, b.title) && Math.abs(m.start - start) < 5 * 60_000);
    if (twin) {
      if (twin.people.length === 0) twin.people = guests;
      if (!twin.organizer && b.organizer) twin.organizer = b.organizer;
      if (!twin.link && b.meeting_link) twin.link = b.meeting_link;
    } else {
      out.push({ id: `yb-${b.id}`, title: b.title, start, end, people: guests, organizer: b.organizer || undefined, link: b.meeting_link || undefined });
    }
  }
  return out.sort((a, b) => a.start - b.start);
}
