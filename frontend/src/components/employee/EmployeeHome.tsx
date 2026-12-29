"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Check, HandHelping, Loader2, MessageCircle, RefreshCw, Users, Video } from "lucide-react";
import { Button, Modal, ModalContent, ModalFooter, ModalHeader, ModalTitle, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@/components/ui";
import DepartmentView from "@/components/employee/DepartmentView";
import MeetingDialog, { type Person } from "@/components/employee/MeetingDialog";
import { LAYOUTS, WIDGETS } from "@/components/employee/widgets/registry";
import { cn } from "@/lib/utils";
import { mergeMeetings, useTodayCalendar, type DayMeeting } from "@/lib/todayCalendar";
import { useOrgChartStore } from "@/stores/orgChartStore";
import {
  ApiProblem,
  loadEmployeeHome,
  sendStuck,
  type EmployeeHomeData,
  type HomeGoal,
  type HomeTask,
} from "@/lib/employeeDashboard";

/** "2026-12-22" as "Tue 22 Dec". Parsed by hand so the day never shifts with the time zone. */
function dayText(iso: string | null): string {
  if (!iso) return "No due date";
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
}

const PACK_NAMES: Record<string, string> = { sales: "Sales", finance: "Finance", hr: "HR" };

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
}

function lateText(days: number): string {
  return days === 1 ? "1 day late" : `${days} days late`;
}

const clock = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const nameFromEmail = (e: string) => e.split("@")[0].replace(/[._-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());

function inText(mins: number): string {
  if (mins < 60) return `in ${Math.max(1, mins)}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m ? `in ${h}h ${m}m` : `in ${h}h`;
}

const endOf = (m: DayMeeting) => m.end ?? m.start + 60 * 60_000;

type NextUp =
  | { kind: "meeting"; label: string; meeting: DayMeeting }
  | { kind: "task"; label: string; task: HomeTask };

/** The one thing to look at first: the meeting on now or coming next, else the most pressing task. */
function pickNextUp(data: EmployeeHomeData, meetings: DayMeeting[], now: number): NextUp | null {
  const live = meetings.find((m) => m.start <= now && endOf(m) > now);
  if (live) return { kind: "meeting", label: "Happening now", meeting: live };
  const upcoming = meetings.find((m) => m.start > now);
  if (upcoming) return { kind: "meeting", label: `Next up · ${inText(Math.round((upcoming.start - now) / 60_000))}`, meeting: upcoming };
  const task = data.late[0] ?? data.due_today[0] ?? data.new_for_you[0] ?? data.coming_up[0];
  if (!task) return null;
  const label = data.late[0] ? "Late" : data.due_today[0] ? "Due today" : data.new_for_you[0] ? "New for you" : "Coming up";
  return { kind: "task", label, task };
}

/** The brief, with its meeting line worked out from the same list the page shows (calendar and YesBoss together). */
function liveBrief(brief: string[], meetings: DayMeeting[]): string[] {
  const rest = (brief || []).filter((l) => !l.startsWith("You have ") || !l.includes("meeting")).filter((l) => !l.startsWith("Your day is clear"));
  const lines = [...rest];
  if (meetings.length > 0) {
    const first = meetings[0];
    lines.unshift(`You have ${meetings.length} meeting${meetings.length !== 1 ? "s" : ""} today, the first at ${clock(first.start)}: ${first.title}.`);
  }
  return (lines.length ? lines : ["Your day is clear. No meetings, nothing due, nothing late."]).slice(0, 3);
}

function Stat({ label, value, colour, hint, target }: { label: string; value: number; colour: string; hint?: string; target: string }) {
  /** takes you to the matching part of the page, so each number is a shortcut */
  const go = () => {
    const el = document.getElementById(target);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.classList.remove("aura-flash");
    void el.offsetWidth;
    el.classList.add("aura-flash");
  };
  return (
    <button type="button" className="aura-card aura-card-sm aura-stat flex items-center gap-3" title={hint} onClick={go} disabled={value === 0} aria-label={`${label}: ${value}${value ? ". Show them." : ""}`}>
      <span className="aura-stat-icon" style={{ background: colour }}>{value}</span>
      <span className="text-sm font-extrabold leading-tight text-foreground">{label}</span>
    </button>
  );
}

function NextUpCard({ next, onOpen }: { next: NextUp; onOpen: (m: DayMeeting) => void }) {
  return (
    <section className="aura-card flex h-full flex-col gap-3" aria-label="Next up">
      <span className="aura-chip self-start" style={{ background: next.kind === "meeting" ? (next.label === "Happening now" ? "var(--c-green)" : "var(--c-pink)") : next.label === "Late" ? "var(--c-coral)" : "var(--c-orange)" }}>{next.label}</span>
      {next.kind === "meeting" ? (
        <>
          <div className="text-2xl font-extrabold leading-tight text-foreground sm:text-3xl">{next.meeting.title}</div>
          <div className="text-sm font-semibold text-text-muted">
            {clock(next.meeting.start)}
            {` – ${clock(endOf(next.meeting))}`}
          </div>
          <div className="mt-1 flex flex-wrap gap-2 self-start">
            {next.meeting.link && (
              <a href={next.meeting.link} target="_blank" rel="noopener noreferrer" className="aura-btn aura-btn-primary">
                <Video className="h-4 w-4" /> Join meeting
              </a>
            )}
            <button type="button" className={next.meeting.link ? "aura-btn aura-btn-outline" : "aura-btn aura-btn-primary"} onClick={() => onOpen(next.meeting)}>
              <Users className="h-4 w-4" /> See who&apos;s in it
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="text-2xl font-extrabold leading-tight text-foreground sm:text-3xl">{next.task.title}</div>
          <div className="text-sm font-semibold text-text-muted">
            {next.task.days_late ? lateText(next.task.days_late) : dayText(next.task.due)}
            {next.task.assigned_by && next.task.assigned_by !== "You" ? ` · from ${next.task.assigned_by}` : ""}
          </div>
          <Link href="/dashboard/task" className="aura-btn aura-btn-primary mt-1 self-start">Open task</Link>
        </>
      )}
    </section>
  );
}

function Group({ title, tone, id, children }: { title: string; tone: string; id: string; children: React.ReactNode }) {
  return (
    <div id={id} className="mt-4 rounded-2xl first:mt-1">
      <h3 className="aura-eyebrow mb-1 flex items-center gap-2 text-text-muted">
        <span className="inline-block h-2 w-2 rounded-full" style={{ background: tone }} aria-hidden="true" />
        {title}
      </h3>
      <div>{children}</div>
    </div>
  );
}

function TaskRow({ task, onStuck, done, today }: { task: HomeTask; onStuck?: (task: HomeTask) => void; done?: boolean; today?: boolean }) {
  const late = task.days_late !== null && task.days_late > 0;
  const hot = task.priority === "high" || task.priority === "urgent";
  return (
    <div className="aura-row flex-wrap">
      <Link href="/dashboard/task" className="flex w-full cursor-pointer items-center gap-3.5 sm:min-w-0 sm:flex-1 sm:basis-0">
        <span className={cn("aura-mark", done && "aura-mark-done")} aria-hidden="true">{done && <Check className="h-3.5 w-3.5" strokeWidth={3.5} />}</span>
        <span className="min-w-0">
          <span className={cn("block text-[15px] font-bold text-foreground sm:truncate", done && "line-through opacity-60")}>{task.title}</span>
          <span className="block text-xs font-semibold text-text-muted sm:truncate">
            {task.assigned_by && task.assigned_by !== "You" ? `from ${task.assigned_by}` : "from you"}
            {hot ? ` · ${task.priority}` : ""}
          </span>
        </span>
      </Link>
      <span className={cn("aura-chip ml-[2.5rem] sm:ml-0", !late && !today && "aura-chip-quiet")} style={late ? { background: "var(--c-coral)" } : today ? { background: "var(--c-orange)" } : undefined}>
        {late ? lateText(task.days_late as number) : today ? "Due today" : dayText(task.due)}
      </span>
      {onStuck && (
        <button type="button" className="aura-btn aura-btn-outline" onClick={() => onStuck(task)} aria-label={`I'm stuck on ${task.title}`}>
          <HandHelping className="h-3.5 w-3.5" /> Stuck
        </button>
      )}
    </div>
  );
}

function MeetingRow({ meeting, now, count, onOpen }: { meeting: DayMeeting; now: number; count: number; onOpen: (m: DayMeeting) => void }) {
  const over = now >= endOf(meeting);
  const live = !over && now >= meeting.start;
  const row = (
    <button type="button" className="aura-meeting" data-over={over || undefined} data-live={live || undefined} onClick={() => onOpen(meeting)} aria-label={`${meeting.title}, ${clock(meeting.start)}. ${count} ${count === 1 ? "person" : "people"}. Show who is in it.`}>
      <span className="aura-time">{clock(meeting.start)}</span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 truncate text-[15px] font-bold text-foreground">
          <span className="truncate">{meeting.title}</span>
          {live && <span className="aura-live-dot" aria-label="Happening now" />}
          {over && <Check className="h-3.5 w-3.5 shrink-0 text-green-500" strokeWidth={3.5} aria-label="Done" />}
        </span>
        <span className="block text-xs font-semibold text-text-muted">until {clock(endOf(meeting))}</span>
      </span>
      <span className="aura-count"><Users className="h-3.5 w-3.5" /> {count}</span>
    </button>
  );
  if (!meeting.link || over) return row;
  return (
    <div className="flex flex-col gap-1">
      {row}
      <a href={meeting.link} target="_blank" rel="noopener noreferrer" className="aura-btn aura-btn-outline self-start text-xs" aria-label={`Join ${meeting.title}`}>
        <Video className="h-3.5 w-3.5" /> Join meeting
      </a>
    </div>
  );
}

function GoalRow({ goal }: { goal: HomeGoal }) {
  return (
    <div className="aura-row flex-col !items-stretch !gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <div className="truncate text-[15px] font-bold text-foreground">{goal.title}</div>
        <div className="shrink-0 text-xs font-bold text-text-muted">{goal.percent === null ? "No tasks yet" : `${goal.done} of ${goal.total} done`}</div>
      </div>
      {goal.percent !== null && (
        <div className="aura-track" role="progressbar" aria-valuenow={goal.percent} aria-valuemin={0} aria-valuemax={100} aria-label={`${goal.title} progress`}>
          <div className="aura-fill" style={{ width: `${goal.percent}%`, background: "var(--c-green)" }} />
        </div>
      )}
    </div>
  );
}

/** "I'm stuck": a short note to the manager. With a task it can be sent without a note. */
function StuckDialog({ task, onClose, who }: { task: HomeTask | null; onClose: () => void; who: string }) {
  // Mounted only while it is open, so every opening starts with an empty note.
  const open = true;
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [sent, setSent] = useState(false);

  const send = async () => {
    setBusy(true);
    setProblem("");
    try {
      await sendStuck({ taskId: task?.id, note: note.trim() || undefined });
      setSent(true);
    } catch (e) {
      setProblem(e instanceof ApiProblem ? e.message : "Could not send that. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const canSend = !!task || note.trim().length > 0;
  return (
    <Modal open={open} onOpenChange={(o) => !o && onClose()} title="I'm stuck" size="md">
      <ModalHeader>
        <ModalTitle>{sent ? "Sent" : "I'm stuck"}</ModalTitle>
      </ModalHeader>
      <ModalContent>
        {sent ? (
          <p className="text-sm font-medium text-foreground">{who} has been told{task ? ` about "${task.title}"` : ""}. They will see it in their alerts.</p>
        ) : (
          <div className="space-y-3">
            <p className="text-sm font-medium text-text-muted">
              {task ? <>You are stuck on <span className="font-bold text-foreground">{task.title}</span>.</> : "What are you stuck on?"} {who.charAt(0).toUpperCase() + who.slice(1)} will be told.
            </p>
            <Textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={500}
              rows={4}
              placeholder={task ? "What is in the way? (optional)" : "Say what is in the way"}
              aria-label="What is in the way"
            />
            {problem && <p role="alert" className="text-sm font-bold text-rose-500">{problem}</p>}
          </div>
        )}
      </ModalContent>
      <ModalFooter>
        {sent ? (
          <Button onClick={onClose}>Done</Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>Cancel</Button>
            <Button onClick={send} disabled={busy || !canSend}>
              {busy && <Loader2 className="h-4 w-4 animate-spin" />} Tell {who}
            </Button>
          </>
        )}
      </ModalFooter>
    </Modal>
  );
}

export default function EmployeeHome() {
  const [data, setData] = useState<EmployeeHomeData | null>(null);
  const [problem, setProblem] = useState<ApiProblem | null>(null);
  const [loading, setLoading] = useState(true);
  const [stuck, setStuck] = useState<{ task: HomeTask | null } | null>(null);
  const [tab, setTab] = useState("main");
  const [now, setNow] = useState(() => Date.now());
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [openMeeting, setOpenMeeting] = useState<string | null>(null);
  const { meetings: calendar, state: calState } = useTodayCalendar();
  const members = useOrgChartStore((st) => st.members);
  const me = (data?.me.email || "").toLowerCase();

  // the clock behind "Next up", "Happening now" and "Done": looked at again every 30 seconds
  useEffect(() => {
    const tick = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(tick);
  }, []);

  // names for the people in a meeting come from the company's member list
  useEffect(() => {
    void useOrgChartStore.getState().fetchOrgMembers();
  }, []);

  const meetings = useMemo(() => mergeMeetings(calendar, data?.meetings_today ?? []), [calendar, data]);

  const fetchHome = useCallback(async () => {
    try {
      setData(await loadEmployeeHome());
      setUpdatedAt(Date.now());
      setProblem(null);
    } catch (e) {
      setProblem(e instanceof ApiProblem ? e : new ApiProblem(0, "Could not load your page. Please try again."));
    } finally {
      setLoading(false);
    }
  }, []);

  /** A refresh the person asked for (or coming back to the tab) shows the spinner; the first load already starts in it. */
  const load = useCallback(() => {
    setLoading(true);
    return fetchHome();
  }, [fetchHome]);

  useEffect(() => {
    let live = true;
    loadEmployeeHome()
      .then((home) => {
        if (!live) return;
        setData(home);
        setUpdatedAt(Date.now());
        setProblem(null);
        setLoading(false);
      })
      .catch((e) => {
        if (!live) return;
        setProblem(e instanceof ApiProblem ? e : new ApiProblem(0, "Could not load your page. Please try again."));
        setLoading(false);
      });
    const refresh = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", refresh);
    // real time: look again every 30 seconds while the page is open, without any spinner
    const poll = setInterval(() => {
      if (document.visibilityState === "visible") void fetchHome();
    }, 30_000);
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", refresh);
      clearInterval(poll);
    };
  }, [load, fetchHome]);

  if (loading && !data) {
    return (
      <div className="grid place-items-center py-24" role="status" aria-label="Loading your day">
        <Loader2 className="h-8 w-8 animate-spin text-text-muted" />
      </div>
    );
  }

  if (problem && !data) {
    return (
      <div className="mx-auto max-w-xl py-16 text-center">
        <p className="text-lg font-extrabold text-foreground">{problem.status === 403 ? "Not available yet" : "Something went wrong"}</p>
        <p className="mt-2 text-sm font-medium text-text-muted">{problem.message}</p>
        <div className="mt-6 flex justify-center gap-3">
          <Link href="/dashboard/home"><Button variant="secondary">Go to Let&apos;s Talk</Button></Link>
          {problem.status !== 403 && <Button onClick={load}>Try again</Button>}
        </div>
      </div>
    );
  }
  if (!data) return null;

  const byEmail = new Map(members.filter((m) => m.email).map((m) => [m.email.toLowerCase(), m]));
  const personFor = (email: string, calendarName: string | undefined, organizer?: string): Person => {
    const known = byEmail.get(email);
    const name = email === me ? data.me.name || "You" : known?.full_name || calendarName || nameFromEmail(email);
    const detail = [known?.department, known?.title].filter(Boolean).join(" · ") || undefined;
    return { email, name, detail, you: email === me, organizer: !!organizer && organizer === email };
  };
  /** everyone in a meeting: who booked it, you, and each guest, once */
  const peopleOf = (m: DayMeeting): Person[] => {
    const names = new Map(m.people.map((g) => [g.email, g.name]));
    const emails = Array.from(new Set([m.organizer, me, ...m.people.map((g) => g.email)].filter((e): e is string => !!e)));
    return emails.map((e) => personFor(e, names.get(e), m.organizer)).sort((a, b) => Number(!!b.organizer) - Number(!!a.organizer) || Number(!!b.you) - Number(!!a.you));
  };
  const picked = meetings.find((m) => m.id === openMeeting) ?? null;
  const liveHome: EmployeeHomeData = { ...data, brief: liveBrief(data.brief, meetings) };

  const { counts } = data;
  const first = (data.me.name || "").split(" ")[0] || "there";
  const boss = data.manager?.name || "your manager";
  const nothing = counts.open === 0 && meetings.length === 0 && data.goals.length === 0 && counts.done_this_week === 0;
  const openStuck = (task: HomeTask | null) => setStuck({ task });
  // One department with its own dashboard: a tab named after it next to "My Day". Several departments: one "View" tab,
  // with a chooser inside it (a person in Sales and Operations still gets it, because they work in more than one).
  const departments = data.me.departments ?? [];
  const multi = departments.length > 1 && departments.some((d) => d.pack !== "generic");
  const packTabs = multi ? ["view"] : [data.me.pack, ...data.me.extra_packs].filter((p, i, all) => p !== "generic" && all.indexOf(p) === i);
  const activeTab = tab === "main" || packTabs.includes(tab) ? tab : "main";

  const next = pickNextUp(data, meetings, now);
  const hasBrief = liveHome.brief.length > 0;
  const groups: { title: string; tone: string; tasks: HomeTask[]; today?: boolean }[] = [
    { title: "Late", tone: "var(--c-coral)", tasks: data.late },
    { title: "Due today", tone: "var(--c-orange)", tasks: data.due_today, today: true },
    { title: "New for you", tone: "var(--c-pink)", tasks: data.new_for_you },
    { title: "Coming up this week", tone: "var(--c-blue)", tasks: data.coming_up },
    { title: "Later", tone: "var(--c-purple)", tasks: data.later },
  ].filter((g) => g.tasks.length > 0);

  return (
    <div className="aura-page mx-auto max-w-5xl space-y-6 pb-24">
      <div className="aura-glow" aria-hidden="true" />
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 space-y-2">
          <span className="aura-pill">
            {dayText(data.today)}
            {data.me.department ? ` · ${data.me.department}` : ""}
            {data.manager ? ` · reports to ${data.manager.name}` : ""}
          </span>
          <h1 className="text-3xl font-extrabold leading-tight tracking-tight text-foreground sm:text-4xl">{greeting()}, {first}</h1>
          <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-base font-semibold text-text-muted">
            Here is what needs you today.
            {updatedAt && <span className="aura-pill" role="status"><span className="aura-live-dot" aria-hidden="true" /> Live · updated {clock(updatedAt)}</span>}
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <button type="button" className="aura-btn" onClick={() => openStuck(null)}><HandHelping className="h-4 w-4" /> I&apos;m stuck</button>
          <button type="button" className="aura-btn aura-btn-round" onClick={load} aria-label="Refresh"><RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} /></button>
        </div>
      </header>

      <Tabs value={activeTab} onValueChange={setTab} className="space-y-6">
        {packTabs.length > 0 && (
          <TabsList aria-label="Your dashboards" className="aura-tabs border-0 shadow-none">
            <TabsTrigger value="main" className="aura-tab">My Day</TabsTrigger>
            {packTabs.map((p) => (
              <TabsTrigger key={p} value={p} className="aura-tab">{p === "view" ? "View" : PACK_NAMES[p] ?? p}</TabsTrigger>
            ))}
          </TabsList>
        )}

        <TabsContent value="main" className="mt-0 space-y-5">
          {LAYOUTS.main.top.map((id) => {
            const Widget = WIDGETS[id];
            return <Widget key={id} home={liveHome} reload={load} pack="generic" />;
          })}

          {nothing ? (
            <section className="aura-card text-center">
              <p className="text-lg font-extrabold text-foreground">Nothing on your plate</p>
              <p className="mt-1 text-sm font-medium text-text-muted">New tasks, meetings and goals show up here when someone gives them to you.</p>
              <Link href="/dashboard/home" className="aura-btn aura-btn-primary mt-4"><MessageCircle className="h-4 w-4" /> Ask in Let&apos;s Talk</Link>
            </section>
          ) : (
            (next || hasBrief) && (
              <div className={cn("grid grid-cols-1 gap-5", next && hasBrief && "lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]")}>
                {next && <NextUpCard next={next} onOpen={(m) => setOpenMeeting(m.id)} />}
                {LAYOUTS.main.hero.map((id) => {
                  const Widget = WIDGETS[id];
                  return <Widget key={id} home={liveHome} reload={load} pack="generic" />;
                })}
              </div>
            )
          )}

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Stat label="Late" value={counts.late} colour="var(--c-coral)" hint="Open and past the due day" target="aura-late" />
            <Stat label="Due today" value={counts.due_today} colour="var(--c-orange)" target="aura-due-today" />
            <Stat label="Open" value={counts.open} colour="var(--c-blue)" target="aura-tasks" />
            <Stat label="Done this week" value={counts.done_this_week} colour="var(--c-green)" target="aura-done" />
          </div>

          <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
            <section id="aura-tasks" className="aura-card" aria-label="Your tasks">
              <h2 className="aura-title">Your tasks</h2>
              {groups.length === 0 ? (
                <p className="mt-2 text-sm font-medium text-text-muted">No open tasks right now.</p>
              ) : (
                groups.map((g) => (
                  <Group key={g.title} title={g.title} tone={g.tone} id={g.title === "Late" ? "aura-late" : g.title === "Due today" ? "aura-due-today" : `aura-${g.title.toLowerCase().replace(/\W+/g, "-")}`}>
                    {g.tasks.map((t) => <TaskRow key={t.id} task={t} onStuck={openStuck} today={g.today} />)}
                  </Group>
                ))
              )}
            </section>

            <div className="space-y-5">
              <section className="aura-card space-y-1" aria-label="Today">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="aura-title">Today</h2>
                  {calState === "ok" && <span className="aura-pill"><span className="aura-live-dot" aria-hidden="true" /> Calendar live</span>}
                </div>
                {meetings.length === 0 ? (
                  <p className="py-2 text-sm font-semibold text-text-muted">{calState === "loading" ? "Reading your calendar…" : "No meetings today."}</p>
                ) : (
                  <div className="space-y-0.5 pt-1">
                    {meetings.map((m) => <MeetingRow key={m.id} meeting={m} now={now} count={peopleOf(m).length} onOpen={(x) => setOpenMeeting(x.id)} />)}
                  </div>
                )}
                {calState === "not_connected" && (
                  <p className="pt-2 text-xs font-semibold text-text-muted">
                    Your calendar is not connected, so only meetings booked in YesBoss show here. <Link href="/dashboard/settings" className="font-extrabold underline underline-offset-4">Connect it in Settings</Link>
                  </p>
                )}
                {calState === "failed" && <p className="pt-2 text-xs font-semibold text-text-muted">Could not read your calendar just now. It will try again in a minute.</p>}
              </section>
              {LAYOUTS.main.side.map((id) => {
                const Widget = WIDGETS[id];
                return <Widget key={id} home={liveHome} reload={load} pack="generic" />;
              })}
            </div>
          </div>

          {(data.goals.length > 0 || data.done_recently.length > 0) && (
            <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-2">
              {data.goals.length > 0 && (
                <section className="aura-card" aria-label="My goals">
                  <h2 className="aura-title">My goals</h2>
                  <div className="mt-1">{data.goals.map((g) => <GoalRow key={g.id} goal={g} />)}</div>
                </section>
              )}
              {data.done_recently.length > 0 && (
                <section id="aura-done" className="aura-card" aria-label="Done this week">
                  <h2 className="aura-title">Done this week</h2>
                  <div className="mt-1">{data.done_recently.map((t) => <TaskRow key={t.id} task={t} done />)}</div>
                </section>
              )}
            </div>
          )}
        </TabsContent>

        {packTabs.map((p) => (
          <TabsContent key={p} value={p} className="mt-0 space-y-5">
            {p === "view" ? (
              <DepartmentView data={data} reload={load} />
            ) : (
              LAYOUTS.pack.map((id) => {
                const Widget = WIDGETS[id];
                return <Widget key={id} home={data} reload={load} pack={p} />;
              })
            )}
          </TabsContent>
        ))}
      </Tabs>

      <MeetingDialog meeting={picked} people={picked ? peopleOf(picked) : []} now={now} onClose={() => setOpenMeeting(null)} />
      {stuck && <StuckDialog task={stuck.task} onClose={() => setStuck(null)} who={boss} />}
    </div>
  );
}
