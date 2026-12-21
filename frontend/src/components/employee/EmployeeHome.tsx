"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, CalendarClock, CheckCircle2, HandHelping, Loader2, MessageCircle, RefreshCw, Target, Video } from "lucide-react";
import { Button, Card, Modal, ModalContent, ModalFooter, ModalHeader, ModalTitle, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@/components/ui";
import { LAYOUTS, WIDGETS } from "@/components/employee/widgets/registry";
import { cn } from "@/lib/utils";
import {
  ApiProblem,
  loadEmployeeHome,
  sendStuck,
  type EmployeeHomeData,
  type HomeGoal,
  type HomeMeeting,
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

function Stat({ label, value, colour, hint }: { label: string; value: number; colour: string; hint?: string }) {
  return (
    <div className="rounded-2xl border-2 border-outline bg-surface p-3 shadow-[3px_3px_0_var(--shadow-hard)]" title={hint}>
      <div className="text-3xl font-extrabold leading-none" style={{ color: value > 0 ? colour : undefined }}>{value}</div>
      <div className="mt-1 text-xs font-bold text-text-muted">{label}</div>
    </div>
  );
}

function Section({ title, icon, tone, count, children }: { title: string; icon: React.ReactNode; tone?: string; count?: number; children: React.ReactNode }) {
  return (
    <section aria-label={title}>
      <h2 className="mb-2 flex items-center gap-2 text-sm font-extrabold uppercase tracking-wide" style={{ color: tone }}>
        {icon}
        {title}
        {count !== undefined && <span className="rounded-full border-2 border-outline bg-surface px-2 text-xs text-foreground">{count}</span>}
      </h2>
      <div className="space-y-2">{children}</div>
    </section>
  );
}

function TaskRow({ task, onStuck, done }: { task: HomeTask; onStuck?: (task: HomeTask) => void; done?: boolean }) {
  const late = task.days_late !== null && task.days_late > 0;
  return (
    <Card className="flex items-start gap-3 !rounded-2xl !p-3">
      <Link href="/dashboard/task" className="min-w-0 flex-1 cursor-pointer">
        <div className={cn("truncate font-bold text-foreground", done && "line-through opacity-60")}>{task.title}</div>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs font-medium text-text-muted">
          <span>{dayText(task.due)}</span>
          {late && <span className="font-extrabold text-rose-500">{lateText(task.days_late as number)}</span>}
          {task.assigned_by && task.assigned_by !== "You" && <span>from {task.assigned_by}</span>}
          {task.priority === "high" || task.priority === "urgent" ? <span className="font-bold text-orange-500">{task.priority}</span> : null}
        </div>
      </Link>
      {onStuck && (
        <Button variant="ghost" size="sm" onClick={() => onStuck(task)} aria-label={`I'm stuck on ${task.title}`}>
          <HandHelping className="h-4 w-4" /> Stuck
        </Button>
      )}
    </Card>
  );
}

function MeetingRow({ meeting }: { meeting: HomeMeeting }) {
  return (
    <Card className="flex items-center gap-3 !rounded-2xl !p-3">
      <div className="grid h-10 w-16 shrink-0 place-items-center rounded-xl border-2 border-outline text-sm font-extrabold" style={{ background: "var(--c-blue)", color: "#111" }}>
        {meeting.start || "--:--"}
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate font-bold text-foreground">{meeting.title}</div>
        <div className="text-xs font-medium text-text-muted">
          {meeting.end ? `until ${meeting.end} · ` : ""}
          {meeting.people} {meeting.people === 1 ? "person" : "people"}
        </div>
      </div>
    </Card>
  );
}

function GoalRow({ goal }: { goal: HomeGoal }) {
  return (
    <Card className="!rounded-2xl !p-3">
      <div className="flex items-baseline justify-between gap-2">
        <div className="truncate font-bold text-foreground">{goal.title}</div>
        <div className="shrink-0 text-xs font-bold text-text-muted">{goal.percent === null ? "No tasks yet" : `${goal.done} of ${goal.total} done`}</div>
      </div>
      {goal.percent !== null && (
        <div className="mt-2 h-2.5 overflow-hidden rounded-full border-2 border-outline bg-surface-light" role="progressbar" aria-valuenow={goal.percent} aria-valuemin={0} aria-valuemax={100} aria-label={`${goal.title} progress`}>
          <div className="h-full" style={{ width: `${goal.percent}%`, background: "var(--c-green)" }} />
        </div>
      )}
    </Card>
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

  const fetchHome = useCallback(async () => {
    try {
      setData(await loadEmployeeHome());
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
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [load]);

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

  const { counts } = data;
  const first = (data.me.name || "").split(" ")[0] || "there";
  const boss = data.manager?.name || "your manager";
  const nothing = counts.open === 0 && data.meetings_today.length === 0 && data.goals.length === 0 && counts.done_this_week === 0;
  const openStuck = (task: HomeTask | null) => setStuck({ task });
  // A person in Sales (or in Sales and Finance) gets a tab per department next to the general "My Day" tab.
  const packTabs = [data.me.pack, ...data.me.extra_packs].filter((p, i, all) => p !== "generic" && all.indexOf(p) === i);
  const activeTab = tab === "main" || packTabs.includes(tab) ? tab : "main";

  return (
    <div className="mx-auto max-w-3xl space-y-6 pb-24">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold text-foreground">{greeting()}, {first}</h1>
          <p className="mt-1 text-sm font-medium text-text-muted">
            {dayText(data.today)}
            {data.me.department ? ` · ${data.me.department}` : ""}
            {data.manager ? ` · reports to ${data.manager.name}` : ""}
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="secondary" size="sm" onClick={() => openStuck(null)}><HandHelping className="h-4 w-4" /> I&apos;m stuck</Button>
          <Button variant="ghost" size="iconSm" onClick={load} aria-label="Refresh"><RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} /></Button>
        </div>
      </header>

      <Tabs value={activeTab} onValueChange={setTab} className="space-y-6">
        {packTabs.length > 0 && (
          <TabsList aria-label="Your dashboards" className="max-w-full overflow-x-auto">
            <TabsTrigger value="main">My Day</TabsTrigger>
            {packTabs.map((p) => (
              <TabsTrigger key={p} value={p}>{PACK_NAMES[p] ?? p}</TabsTrigger>
            ))}
          </TabsList>
        )}

        <TabsContent value="main" className="space-y-6">
          {LAYOUTS.main.map((id) => {
            const Widget = WIDGETS[id];
            return <Widget key={id} home={data} reload={load} pack="generic" />;
          })}

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label="Late" value={counts.late} colour="var(--c-coral)" hint="Open and past the due day" />
          <Stat label="Due today" value={counts.due_today} colour="var(--c-orange)" />
          <Stat label="Open" value={counts.open} colour="var(--c-blue)" />
          <Stat label="Done this week" value={counts.done_this_week} colour="var(--c-green)" />
        </div>

        {nothing && (
          <Card className="text-center">
            <p className="text-lg font-extrabold text-foreground">Nothing on your plate</p>
            <p className="mt-1 text-sm font-medium text-text-muted">New tasks, meetings and goals show up here when someone gives them to you.</p>
            <Link href="/dashboard/home" className="mt-4 inline-block"><Button><MessageCircle className="h-4 w-4" /> Ask in Let&apos;s Talk</Button></Link>
          </Card>
        )}

        {data.late.length > 0 && (
          <Section title="Late" tone="var(--c-coral)" icon={<AlertTriangle className="h-4 w-4" />} count={counts.late}>
            {data.late.map((t) => <TaskRow key={t.id} task={t} onStuck={openStuck} />)}
          </Section>
        )}

        {(data.due_today.length > 0 || data.meetings_today.length > 0) && (
          <Section title="Today" tone="var(--c-orange)" icon={<CalendarClock className="h-4 w-4" />}>
            {data.meetings_today.map((m) => <MeetingRow key={m.id} meeting={m} />)}
            {data.due_today.map((t) => <TaskRow key={t.id} task={t} onStuck={openStuck} />)}
          </Section>
        )}

        {data.new_for_you.length > 0 && (
          <Section title="New for you" icon={<Video className="h-4 w-4" />} count={data.new_for_you.length}>
            {data.new_for_you.map((t) => <TaskRow key={t.id} task={t} onStuck={openStuck} />)}
          </Section>
        )}

        {data.coming_up.length > 0 && (
          <Section title="Coming up this week" icon={<CalendarClock className="h-4 w-4" />}>
            {data.coming_up.map((t) => <TaskRow key={t.id} task={t} onStuck={openStuck} />)}
          </Section>
        )}

        {data.later.length > 0 && (
          <Section title="Later" icon={<CalendarClock className="h-4 w-4" />}>
            {data.later.map((t) => <TaskRow key={t.id} task={t} onStuck={openStuck} />)}
          </Section>
        )}

        {data.goals.length > 0 && (
          <Section title="My goals" tone="var(--c-purple)" icon={<Target className="h-4 w-4" />}>
            {data.goals.map((g) => <GoalRow key={g.id} goal={g} />)}
          </Section>
        )}

        {data.done_recently.length > 0 && (
          <Section title="Done this week" tone="var(--c-green)" icon={<CheckCircle2 className="h-4 w-4" />} count={counts.done_this_week}>
            {data.done_recently.map((t) => <TaskRow key={t.id} task={t} done />)}
          </Section>
        )}
        </TabsContent>

        {packTabs.map((p) => (
          <TabsContent key={p} value={p} className="space-y-6">
            {LAYOUTS.pack.map((id) => {
              const Widget = WIDGETS[id];
              return <Widget key={id} home={data} reload={load} pack={p} />;
            })}
          </TabsContent>
        ))}
      </Tabs>

      {stuck && <StuckDialog task={stuck.task} onClose={() => setStuck(null)} who={boss} />}
    </div>
  );
}
