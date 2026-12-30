"use client";

import { Suspense, useCallback, useEffect, useState, useMemo } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { useOrganizationStore } from "@/stores/organizationStore";
import { useTaskStore } from "@/stores/taskStore";
import { useGoalStore } from "@/stores/goalStore";
import { useOrgChartStore } from "@/stores/orgChartStore";
import { ExpandedGoalPipeline } from "@/components/owners/DashboardView";
import { firstAssignee, needsAttention } from "@/components/TaskBoardCard";
import TaskModal from "@/components/TaskModal";
import GoalModal from "@/components/GoalModal";
import TaskPanel from "@/components/TaskPanel";
import TaskBoard from "@/components/tasks/TaskBoard";
import ProgressSection from "@/components/tasks/ProgressSection";
import { ChoicePicker, ColumnPicker, DeptPicker, chip, pill } from "@/components/tasks/Pickers";
import { DeptGoalCards, DeptGoalsHeader, GoalCard, GoalHeader, NoGoals, goalDept, goalKindOf, type GoalKind } from "@/components/tasks/GoalViews";
import { Button, Input } from "@/components/ui";
import { cn } from "@/lib/utils";
import { useIsPhone } from "@/hooks/useIsPhone";
import { useScrollDown } from "@/hooks/useScrollDown";
import { buildColumns, isAssignedByMe, isAssignedTo, isInShared, matchesFilter, sharedLabel, taskDepartments, type ColumnKey, type FilterId, type TabId } from "@/lib/taskBoard";
import { ArrowRight, CheckCheck, Clock, Flag, Layers, ListFilter, Plus, Search, Send, Share2, Target, User, UserX, Users, Zap, Filter } from "lucide-react";

const TAB_META: Record<TabId, { label: string; icon: typeof User }> = {
  everyone: { label: "Everyone", icon: Layers },
  mine: { label: "Mine", icon: User },
  assigned: { label: "Assigned by me", icon: Send },
  shared: { label: "Shared", icon: Share2 },
  team: { label: "My team", icon: Users },
};

const COLUMN_DOTS: Record<ColumnKey, string> = { todo: "#FFD93D", doing: "#7CC8FF", done: "#B6F36B" };

type KindId = Exclude<GoalKind, "all">;
const ALL_KINDS: Record<KindId, boolean> = { long: true, cont: true, short: true };

const GOAL_KINDS: { id: KindId; label: string }[] = [
  { id: "long", label: "Long-term" },
  { id: "cont", label: "Continuous" },
  { id: "short", label: "Short-term" },
];

/** A row of connected choices (Tasks | Goals, Everyone | Mine | Shared, ...). */
function Segment<T extends string>({
  label,
  items,
  value,
  onChange,
  compact = false,
  fill = false,
}: {
  label: string;
  items: { id: T; label: string; count?: number; icon?: typeof User }[];
  value: T;
  onChange: (id: T) => void;
  /** Phone size: small chips in one row that scrolls sideways. */
  compact?: boolean;
  /** Share the row equally between the choices. */
  fill?: boolean;
}) {
  return (
    <div className={compact ? cn("flex min-w-0 flex-1 gap-1.5 overflow-x-auto pb-1 pr-1 no-scrollbar", fill && "w-full") : "inline-flex flex-wrap gap-2"} role="tablist" aria-label={label}>
      {items.map(({ id, label: text, count, icon: Icon }) => (
        <button
          key={id}
          type="button"
          role="tab"
          aria-selected={value === id}
          onClick={() => onChange(id)}
          className={cn(compact ? chip : pill, fill && "flex-1 justify-center", "transition-colors", value === id ? "bg-highlight text-on-highlight" : "bg-surface text-foreground")}
        >
          {Icon && <Icon className={compact ? "h-3.5 w-3.5" : "h-4 w-4"} />}
          {text}
          {count !== undefined && <span className={cn("rounded-full border-2 border-outline bg-background/60 font-extrabold text-foreground", compact ? "px-1.5 text-[11px]" : "px-2 text-xs")}>{count}</span>}
        </button>
      ))}
    </div>
  );
}

/** Phone: two choices in one slim bar, with a highlight that slides to the chosen one. */
function PhoneSwitch<T extends string>({ label, items, value, onChange }: { label: string; items: { id: T; label: string; count?: number }[]; value: T; onChange: (id: T) => void }) {
  const index = Math.max(0, items.findIndex((i) => i.id === value));
  return (
    <div role="tablist" aria-label={label} className="relative flex rounded-full border-2 border-outline bg-surface p-0.5">
      <span
        aria-hidden
        className="absolute inset-y-0.5 left-0.5 rounded-full bg-highlight transition-transform duration-300 ease-out"
        style={{ width: `calc((100% - 4px) / ${items.length})`, transform: `translateX(${index * 100}%)` }}
      />
      {items.map(({ id, label: text, count }) => (
        <button
          key={id}
          type="button"
          role="tab"
          aria-selected={value === id}
          onClick={() => onChange(id)}
          className={cn("relative z-10 flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-full py-1.5 text-sm font-bold transition-colors", value === id ? "text-on-highlight" : "text-foreground")}
        >
          {text}
          {count !== undefined && <span className="text-xs font-extrabold opacity-70">{count}</span>}
        </button>
      ))}
    </div>
  );
}

/** Phone: light text tabs with an underline under the chosen one (All / Long-term / ..., or Everyone / Mine / ...). */
function UnderTabs<T extends string>({ label, items, value, onChange }: { label: string; items: { id: T; label: string; count?: number }[]; value: T; onChange: (id: T) => void }) {
  return (
    <div role="tablist" aria-label={label} className="flex gap-5 overflow-x-auto border-b-2 border-border no-scrollbar">
      {items.map(({ id, label: text, count }) => (
        <button
          key={id}
          type="button"
          role="tab"
          aria-selected={value === id}
          onClick={() => onChange(id)}
          className={cn(
            "-mb-0.5 shrink-0 cursor-pointer whitespace-nowrap border-b-[3px] pb-1.5 text-sm font-bold transition-colors",
            value === id ? "border-foreground text-foreground" : "border-transparent text-text-muted"
          )}
        >
          {text}
          {count !== undefined && <span className="ml-1.5 text-xs font-extrabold opacity-70">{count}</span>}
        </button>
      ))}
    </div>
  );
}

export default function TaskPage() {
  // useSearchParams needs a Suspense boundary on a statically built page
  return (
    <Suspense fallback={null}>
      <TaskPageContent />
    </Suspense>
  );
}

function TaskPageContent() {
  const { user, role, loading } = useAuth();
  // a phone (owner or employee) gets the app-style page: small chips, To do / Doing / Done as tabs pinned under the top bar, a floating New button
  const phone = useIsPhone();
  const scrollingDown = useScrollDown(phone);
  const [searchOpen, setSearchOpen] = useState(false);
  const [filterSheet, setFilterSheet] = useState(false);
  const [statusTab, setStatusTab] = useState<ColumnKey>("todo");
  const router = useRouter();
  const { organization } = useOrganizationStore();
  const { tasks, fetchTasks, loading: tasksLoading } = useTaskStore();
  const { goals, fetchGoals, updateGoal } = useGoalStore();
  const { members, fetchOrgMembers } = useOrgChartStore();

  // The owner lands on Goals first; an employee lands on Tasks and can switch to Goals (their own and their department's)
  const [pickedMode, setMode] = useState<"tasks" | "goals" | null>(null);
  const [tabChoice, setTabChoice] = useState<TabId | null>(null);
  const [filter, setFilter] = useState<FilterId>("all");
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [dept, setDept] = useState("");
  const [colsOn, setColsOn] = useState<Record<ColumnKey, boolean>>({ todo: true, doing: true, done: true });
  const [goalKinds, setGoalKinds] = useState<Record<KindId, boolean>>(ALL_KINDS);
  const [openGoalId, setOpenGoalId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [showTaskModal, setShowTaskModal] = useState(false);
  const [taskGoalId, setTaskGoalId] = useState("");
  const [showGoalModal, setShowGoalModal] = useState(false);
  const [showGoalDetails, setShowGoalDetails] = useState(false);
  // The open task lives in the address (/dashboard/task?task=<id>), so the old task page, emails and notification links
  // can all open it, and Back / refresh behave.
  const openId = useSearchParams().get("task");

  const isOwner = role === "owner";
  const mode = pickedMode ?? (isOwner ? "goals" : "tasks");
  const userEmail = (user as any)?.email || "";
  const userId = (user as any)?.uid || (user as any)?.id || "";

  const directReports = useMemo(() => {
    return members.filter((m) => m.manager_email?.toLowerCase() === userEmail.toLowerCase());
  }, [members, userEmail]);

  const directReportEmails = useMemo(() => {
    return new Set(directReports.map((m) => m.email.toLowerCase()));
  }, [directReports]);

  useEffect(() => {
    if (!loading && !user) {
      router.push("/login");
    }
  }, [user, loading, router]);

  useEffect(() => {
    if (loading || !user || organization) return;
    const existingPersist = localStorage.getItem("yesboss-organization");
    if (existingPersist) {
      try {
        const parsed = JSON.parse(existingPersist);
        if (parsed?.state?.organization) {
          useOrganizationStore.getState().setOrganization(parsed.state.organization);
          return;
        }
      } catch {}
    }
    useOrganizationStore.getState().fetchOrganizationByEmail(user.email!);
  }, [user, loading, organization]);

  useEffect(() => {
    if (organization?.id) {
      // Goals for everyone: the goal tag on a card only appears for goals the person is allowed to see
      fetchGoals(organization.id);
      fetchTasks(organization.id);
      fetchOrgMembers(organization.id);
    }
  }, [organization?.id, fetchGoals, fetchTasks, fetchOrgMembers]);

  // Refresh tasks and goals from the backend when the user returns to this tab, so statuses
  // flipped by the Google Tasks sync-back (or goals made elsewhere) reflect immediately.
  useEffect(() => {
    if (!organization?.id) return;
    const onFocus = () => {
      fetchTasks(organization.id);
      fetchGoals(organization.id);
    };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [organization?.id, fetchTasks, fetchGoals]);

  // Next keeps useSearchParams in step with history.replaceState, so this opens and closes the panel without a page load.
  const openTask = useCallback((id: string) => {
    window.history.replaceState(null, "", `${window.location.pathname}?task=${encodeURIComponent(id)}`);
  }, []);
  const closeTask = useCallback(() => {
    window.history.replaceState(null, "", window.location.pathname);
  }, []);

  const tabs: TabId[] = isOwner ? ["everyone", "mine", "assigned", "shared"] : directReports.length > 0 ? ["mine", "assigned", "shared", "team"] : ["mine", "assigned", "shared"];
  const tab: TabId = tabChoice && tabs.includes(tabChoice) ? tabChoice : tabs[0];

  const inTab = useCallback(
    (t: (typeof tasks)[number], which: TabId) => {
      if (which === "everyone") return true;
      if (which === "mine") return isAssignedTo(t, userEmail);
      if (which === "assigned") return isAssignedByMe(t, userId, userEmail);
      if (which === "shared") return isInShared(t, userEmail, isOwner);
      const reports = directReportEmails;
      return [...(t.assignee_id || []), t.assignee_email || ""].some((e) => reports.has(String(e).toLowerCase()));
    },
    [userEmail, userId, isOwner, directReportEmails]
  );

  const tabCounts = useMemo(() => {
    const out = {} as Record<TabId, number>;
    (["everyone", "mine", "assigned", "shared", "team"] as TabId[]).forEach((k) => {
      out[k] = tasks.filter((t) => inTab(t, k)).length;
    });
    return out;
  }, [tasks, inTab]);

  const tabTasks = useMemo(() => tasks.filter((t) => inTab(t, tab)), [tasks, inTab, tab]);

  const emailToName = useMemo(() => {
    const map = new Map<string, string>();
    members.forEach((m) => map.set(m.email.toLowerCase(), (m.full_name || "").trim()));
    return map;
  }, [members]);

  const emailToDept = useMemo(() => {
    const map = new Map<string, string>();
    members.forEach((m) => m.department && map.set(m.email.toLowerCase(), m.department));
    return map;
  }, [members]);
  const departmentOf = useCallback((email: string) => emailToDept.get((email || "").toLowerCase()), [emailToDept]);

  const goalTitles = useMemo(() => new Map(goals.map((g) => [g.id, g.title])), [goals]);

  const nameOfEmail = useCallback((email: string) => emailToName.get((email || "").toLowerCase()) || (email || "").split("@")[0], [emailToName]);
  const firstNameOf = useCallback(
    (email: string) => {
      const first = nameOfEmail(email).split(/[\s._-]+/)[0] || "";
      return first ? first.charAt(0).toUpperCase() + first.slice(1) : "";
    },
    [nameOfEmail]
  );

  const assigneeOf = (t: (typeof tasks)[number]) => firstNameOf(firstAssignee(t));

  // Goals: everyone has a Goals view. The server decides which goals a person sees (the owner: all; an employee: their own and their department's).
  const goalsMode = mode === "goals";
  const openGoal = goalsMode ? goals.find((g) => g.id === openGoalId) : undefined;
  const kindsOn = GOAL_KINDS.filter((k) => goalKinds[k.id]);
  const allKinds = kindsOn.length === GOAL_KINDS.length;
  const goalPool = useMemo(() => goals.filter((g) => goalKinds[goalKindOf(g)]), [goals, goalKinds]);
  // tick or untick a goal type; at least one stays ticked
  const toggleKind = (id: KindId) => setGoalKinds((cur) => (cur[id] && GOAL_KINDS.filter((k) => cur[k.id]).length === 1 ? cur : { ...cur, [id]: !cur[id] }));
  const goalKindCounts = useMemo(() => {
    const out: Record<GoalKind, number> = { all: goals.length, long: 0, cont: 0, short: 0 };
    goals.forEach((g) => {
      out[goalKindOf(g)] += 1;
    });
    return out;
  }, [goals]);

  // Departments present in this tab (or in these goals), for the department filter.
  const deptOptions = useMemo(() => {
    const counts = new Map<string, number>();
    if (goalsMode) {
      goalPool.forEach((g) => {
        const d = goalDept(g);
        counts.set(d, (counts.get(d) || 0) + 1);
      });
    } else {
      tabTasks.forEach((t) => taskDepartments(t, departmentOf).forEach((d) => counts.set(d, (counts.get(d) || 0) + 1)));
    }
    return Array.from(counts, ([name, count]) => ({ name, count })).sort((a, b) => a.name.localeCompare(b.name));
  }, [goalsMode, goalPool, tabTasks, departmentOf]);
  const activeDept = dept && deptOptions.some((d) => d.name === dept) ? dept : "";

  // Everything the header counts and filter chips count: this tab, this department.
  const visibleTasks = useMemo(
    () => (activeDept ? tabTasks.filter((t) => taskDepartments(t, departmentOf).includes(activeDept)) : tabTasks),
    [tabTasks, activeDept, departmentOf]
  );

  const counts: Record<FilterId, number> = {
    all: visibleTasks.length,
    approve: visibleTasks.filter((t) => matchesFilter(t, "approve")).length,
    unassigned: visibleTasks.filter((t) => matchesFilter(t, "unassigned")).length,
    high: visibleTasks.filter((t) => matchesFilter(t, "high")).length,
    late: visibleTasks.filter((t) => matchesFilter(t, "late")).length,
  };
  const attentionCount = visibleTasks.filter(needsAttention).length;

  const filteredTasks = visibleTasks.filter((task) => {
    if (!matchesFilter(task, filter)) return false;
    if (searchQuery && !task.title.toLowerCase().includes(searchQuery.toLowerCase())) return false;
    return true;
  });

  const goalTasks = useMemo(() => (openGoal ? tasks.filter((t) => t.goal_id === openGoal.id) : []), [tasks, openGoal]);
  const goalsShown = goalPool.filter((g) => (!activeDept || goalDept(g) === activeDept) && (!searchQuery || g.title.toLowerCase().includes(searchQuery.toLowerCase())));

  const columns = buildColumns(openGoal ? goalTasks : filteredTasks);
  const shownColumns = phone ? columns.filter((c) => c.key === statusTab) : openGoal ? columns : columns.filter((c) => colsOn[c.key]);

  const filterChips: { id: FilterId; text: string; icon: typeof Zap; on: string; show: boolean }[] = [
    { id: "all", text: "All", icon: ListFilter, on: "bg-highlight text-on-highlight", show: true },
    { id: "approve", text: "Needs your OK", icon: CheckCheck, on: "bg-[#C9A7FF] text-[#111]", show: isOwner },
    { id: "unassigned", text: "Nobody yet", icon: UserX, on: "bg-[#FF9FD2] text-[#111]", show: isOwner },
    { id: "high", text: "High priority", icon: Flag, on: "bg-[#FFD93D] text-[#111]", show: true },
    { id: "late", text: "Late", icon: Clock, on: "bg-[#FF7A6B] text-[#111]", show: true },
  ];
  const activeChip = filterChips.find((c) => c.id === filter && c.id !== "all");

  const captions: Record<TabId, string> = {
    everyone: "Everything your team is working on, in one place.",
    mine: "Tasks assigned to you.",
    assigned: "Tasks you created and gave to someone else.",
    shared: "Tasks that have a reviewer, or that you share with someone.",
    team: `Tasks from your ${directReports.length} direct report${directReports.length !== 1 ? "s" : ""}.`,
  };
  const caption = openGoal ? "Every task that belongs to this goal." : goalsMode ? "Long-term, continuous and short-term goals. Open one to see its tasks." : captions[tab];

  if (loading || !user) {
    return null;
  }

  const filtering = !!searchQuery || filter !== "all" || !!activeDept;
  const showReview = isOwner && !phone && counts.approve > 0;

  const newTask = (goalId = "") => {
    setTaskGoalId(goalId);
    setShowTaskModal(true);
  };
  const chooseMode = (next: "tasks" | "goals") => {
    setMode(next);
    setDept("");
    setFiltersOpen(false);
    setOpenGoalId("");
  };

  // One icon each: whose tasks (pick one) and which goal types (tick any)
  const whosePicker = (compact: boolean) => (
    <ChoicePicker
      label="Whose tasks"
      icon={Users}
      compact={compact}
      multi={false}
      selected={[tab]}
      items={tabs.map((key) => ({ id: key, label: TAB_META[key].label, icon: TAB_META[key].icon, count: tabCounts[key] }))}
      onPick={(id) => {
        setTabChoice(id);
        setDept("");
      }}
      summary={TAB_META[tab].label}
      filtered={tab !== tabs[0]}
    />
  );
  const kindPicker = (compact: boolean) => (
    <ChoicePicker
      label="Goal type"
      icon={Flag}
      compact={compact}
      multi
      selected={kindsOn.map((k) => k.id)}
      items={GOAL_KINDS.map((k) => ({ id: k.id, label: k.label, count: goalKindCounts[k.id] }))}
      onPick={toggleKind}
      summary={kindsOn.length === 1 ? kindsOn[0].label : `${kindsOn.length} of ${GOAL_KINDS.length}`}
      filtered={!allKinds}
    />
  );

  const chipsRow = (
    <div className="flex flex-wrap items-center gap-3" role="group" aria-label="Show">
      {filterChips
        .filter((c) => c.show)
        .map(({ id, text, icon: Icon, on }, i) => (
          <button
            key={id}
            type="button"
            aria-pressed={filter === id}
            onClick={() => setFilter(id)}
            style={{ animationDelay: `${i * 40}ms` }}
            className={cn(pill, "task-rise shrink-0 whitespace-nowrap px-3.5 py-1.5", filter === id ? on : "bg-surface text-foreground")}
          >
            <Icon className="h-3.5 w-3.5" />
            {text} · {counts[id]}
          </button>
        ))}
      {attentionCount > 0 && filter === "all" && (
        <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-text-muted">
          <Zap className="h-4 w-4" />
          {attentionCount} due today or late
        </span>
      )}
    </div>
  );

  return (
    <>
      <div className={cn("animate-in fade-in slide-in-from-bottom-2 duration-300", phone ? "space-y-3 pb-24" : "space-y-6")}>
        <div className={cn("flex justify-between gap-4", phone ? "items-center" : "flex-col items-start sm:flex-row sm:items-center")}>
          <div>
            <h1 className="text-xl font-bold md:text-3xl">{openGoal ? "Goal" : goalsMode ? "Goals" : "Tasks"}</h1>
            {!phone && <p className="mt-1 text-text-muted">{caption}</p>}
          </div>
          {phone && !openGoal && (
            <button
              type="button"
              aria-label={searchOpen || searchQuery ? "Hide search" : "Search"}
              aria-expanded={searchOpen || !!searchQuery}
              onClick={() => {
                if (searchOpen || searchQuery) setSearchQuery("");
                setSearchOpen((v) => !v);
              }}
              className={cn(chip, "h-9 w-9 justify-center !px-0", searchOpen || searchQuery ? "bg-highlight text-on-highlight" : "bg-surface text-foreground")}
            >
              <Search className="h-4 w-4" />
            </button>
          )}
          <div className={cn("flex flex-wrap gap-3", phone && "hidden")}>
            <button type="button" onClick={() => setShowGoalModal(true)} className={cn(pill, "bg-surface text-foreground")}>
              <Target className="h-4 w-4" />
              New goal
            </button>
            <Button onClick={() => newTask()} className="flex cursor-pointer items-center gap-2">
              <Plus className="h-4 w-4" />
              New task
            </Button>
          </div>
        </div>

        {openGoal ? (
          <GoalHeader
            goal={openGoal}
            tasks={goalTasks}
            onBack={() => setOpenGoalId("")}
            onNewTask={() => newTask(openGoal.id)}
            onDetails={isOwner ? () => setShowGoalDetails(true) : undefined}
            onShare={() => {
              // sharing a personal goal also shares its tasks, so load them again afterwards
              void updateGoal(openGoal.id, { personal: false })
                .then(() => { if (organization?.id) void fetchTasks(organization.id); })
                .catch((e: Error) => setError(e.message || "Could not share this goal."));
            }}
          />
        ) : (
          phone ? (
            // phone: a slim switch, light tabs, and one row for department and filters
            <div className="space-y-3">
              {(searchOpen || !!searchQuery) && (
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 z-10 h-4 w-4 -translate-y-1/2 text-text-muted" />
                  <Input
                    type="text"
                    autoFocus
                    placeholder={goalsMode ? "Search goals..." : "Search tasks..."}
                    aria-label={goalsMode ? "Search goals" : "Search tasks"}
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="h-10 pl-10 text-sm"
                  />
                </div>
              )}
              <PhoneSwitch
                label="Show"
                value={mode}
                onChange={chooseMode}
                items={[
                  { id: "goals", label: "Goals", count: goals.length },
                  { id: "tasks", label: "Tasks", count: tasks.length },
                ]}
              />
              {goalsMode ? (
                <UnderTabs
                  label="Goal type"
                  // a phone shows one type at a time (the web icon can tick several): "All" = every type
                  value={allKinds || kindsOn.length !== 1 ? "all" : kindsOn[0].id}
                  onChange={(id) => setGoalKinds(id === "all" ? ALL_KINDS : { long: false, cont: false, short: false, [id]: true })}
                  items={[{ id: "all" as "all" | KindId, label: "All" }, ...GOAL_KINDS].map((k) => ({ id: k.id, label: k.label, count: goalKindCounts[k.id] }))}
                />
              ) : (
                <UnderTabs
                  label="Whose tasks"
                  value={tab}
                  onChange={(id) => {
                    setTabChoice(id);
                    setDept("");
                  }}
                  items={tabs.map((key) => ({ id: key, label: TAB_META[key].label, count: tabCounts[key] }))}
                />
              )}
              <div className="flex flex-wrap items-center gap-2">
                <DeptPicker
                  compact
                  options={deptOptions}
                  active={activeDept}
                  heading={goalsMode ? "Departments of these goals" : "Departments in this tab"}
                  onPick={setDept}
                  onClear={() => setDept("")}
                />
                {!goalsMode && (
                  <>
                    <button
                      type="button"
                      aria-haspopup="dialog"
                      onClick={() => setFilterSheet(true)}
                      className={cn(chip, filter !== "all" ? "bg-highlight text-on-highlight" : "bg-surface text-foreground")}
                    >
                      <Filter className="h-3.5 w-3.5" />
                      Filters
                      {filter !== "all" && <span className="grid h-4 min-w-4 place-items-center rounded-full bg-[#111] px-1 text-[10px] font-extrabold leading-none text-white">1</span>}
                    </button>
                    {activeChip && (
                      <button type="button" onClick={() => setFilter("all")} aria-label={`Clear the ${activeChip.text} filter`} className={cn(chip, "task-pop", activeChip.on)}>
                        {activeChip.text}
                        <span aria-hidden className="text-sm leading-none">×</span>
                      </button>
                    )}
                  </>
                )}
              </div>
            </div>
          ) : (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <Segment
                label="Show"
                value={mode}
                onChange={chooseMode}
                items={[
                  { id: "goals", label: "Goals", count: goals.length },
                  { id: "tasks", label: "Tasks", count: tasks.length },
                ]}
              />
              <div className="relative ml-auto w-full sm:w-64">
                <Search className="pointer-events-none absolute left-3 top-1/2 z-10 h-4 w-4 -translate-y-1/2 text-text-muted" />
                <Input
                  type="text"
                  placeholder={goalsMode ? "Search goals..." : "Search tasks..."}
                  aria-label={goalsMode ? "Search goals" : "Search tasks"}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="pl-10"
                />
              </div>
            </div>

            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-3">
                {goalsMode ? kindPicker(false) : whosePicker(false)}
                <DeptPicker
                  options={deptOptions}
                  active={activeDept}
                  heading={goalsMode ? "Departments of these goals" : "Departments in this tab"}
                  onPick={setDept}
                  onClear={() => setDept("")}
                />
                {!goalsMode && (
                  <>
                    <button
                      type="button"
                      aria-expanded={filtersOpen}
                      onClick={() => setFiltersOpen((v) => !v)}
                      className={cn(pill, filtersOpen || filter !== "all" ? "bg-highlight text-on-highlight" : "bg-surface text-foreground")}
                    >
                      <Filter className="h-4 w-4" />
                      Filters
                    </button>
                    {showReview && (
                      <button
                        type="button"
                        aria-label={`Review, ${counts.approve} waiting for your OK`}
                        onClick={() => {
                          setFilter("approve");
                          setFiltersOpen(true);
                        }}
                        className={cn(pill, "task-pop relative mr-1.5 bg-[#C9A7FF] text-[#111]")}
                      >
                        Review
                        <ArrowRight className="h-3.5 w-3.5" strokeWidth={3} />
                        <span className="task-pulse absolute -right-2.5 -top-2.5 grid h-[22px] min-w-[22px] place-items-center rounded-full border-2 border-outline bg-[#FF3B5C] px-1.5 text-xs font-extrabold leading-none text-white">
                          {counts.approve}
                        </span>
                      </button>
                    )}
                    {activeChip && (
                      <button type="button" onClick={() => setFilter("all")} aria-label="Clear filter" className={cn(pill, "task-pop", activeChip.on)}>
                        {activeChip.text}
                        <span aria-hidden className="text-base leading-none">×</span>
                      </button>
                    )}
                    <div className="ml-auto">
                      <ColumnPicker
                        columns={columns.map((c) => ({ key: c.key, title: c.title, count: c.tasks.length, on: colsOn[c.key], dot: COLUMN_DOTS[c.key] }))}
                        onToggle={(key) => setColsOn((cur) => ({ ...cur, [key]: !cur[key] }))}
                      />
                    </div>
                  </>
                )}
              </div>
              {!goalsMode && filtersOpen && <div className="task-rise rounded-2xl border-2 border-dashed border-outline px-3 py-2.5">{chipsRow}</div>}
            </div>
          </>
          )
        )}

        {/* phone: To do / Doing / Done as tabs, pinned under the top bar while the cards scroll */}
        {phone && !goalsMode && (
          <div className="sticky z-20 -mx-4 bg-background px-4 py-1.5 transition-[top] duration-200" style={{ top: "var(--hdr, 0px)" }}>
            <div role="tablist" aria-label="Task status" className="flex gap-1 rounded-full border-[2.5px] border-outline bg-surface p-1 shadow-[2px_2px_0_var(--shadow-hard)]">
              {columns.map((c) => (
                <button
                  key={c.key}
                  type="button"
                  role="tab"
                  aria-selected={statusTab === c.key}
                  onClick={() => setStatusTab(c.key)}
                  className={cn(
                    "flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-full px-2 py-1.5 text-[13px] font-bold transition-colors",
                    statusTab === c.key ? "bg-highlight text-on-highlight" : "text-foreground"
                  )}
                >
                  <i className="h-2 w-2 rounded-full border border-outline" style={{ background: COLUMN_DOTS[c.key] }} />
                  {c.title}
                  <span className="opacity-70">{c.tasks.length}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {error && (
          <p className="rounded-2xl border-2 border-outline bg-rose-500/10 px-4 py-2 text-sm text-rose-400" role="alert">
            {error}
          </p>
        )}

        {goalsMode && !openGoal ? (
          goalsShown.length === 0 ? (
            <NoGoals onNew={() => setShowGoalModal(true)} />
          ) : allKinds && !activeDept && !searchQuery ? (
            // All goals: one card per department; pressing a card shows that department's goals
            <DeptGoalCards goals={goalsShown} onOpen={setDept} />
          ) : (
            <>
              {allKinds && activeDept && <DeptGoalsHeader name={activeDept} count={goalsShown.length} onBack={() => setDept("")} />}
              <div className="grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
                {goalsShown.map((g, i) => (
                  <GoalCard key={g.id} goal={g} index={i} onOpen={setOpenGoalId} />
                ))}
              </div>
            </>
          )
        ) : tasksLoading && tasks.length === 0 ? (
          <div className="py-12 text-center text-text-muted">Loading tasks...</div>
        ) : (
          <TaskBoard
            columns={shownColumns}
            phone={phone}
            isOwner={isOwner}
            members={members}
            filtering={!openGoal && filtering}
            onError={setError}
            onOpen={openTask}
            assigneeOf={assigneeOf}
            departmentsOf={(t) => taskDepartments(t, departmentOf)}
            goalTitleOf={(t) => (t.goal_id ? goalTitles.get(t.goal_id) : undefined)}
            sharedLabelOf={(t) => sharedLabel(t, userEmail, firstNameOf)}
          />
        )}

        {/* task counts, goal progress and task completion: moved here from the Dashboard */}
        {isOwner && !goalsMode && <ProgressSection tasks={tasks} goals={goals} defaultExpanded={!phone} />}
      </div>

      {phone && !openGoal && (
        <button
          type="button"
          aria-label={goalsMode ? "New goal" : "New task"}
          onClick={() => (goalsMode ? setShowGoalModal(true) : newTask())}
          className="fixed right-4 z-30 flex h-12 cursor-pointer items-center gap-2 rounded-[18px] border-[2.5px] border-[#111] bg-[#FFD93D] px-3.5 font-extrabold text-[#111] shadow-[4px_4px_0_#111] transition-all active:translate-x-0.5 active:translate-y-0.5 active:shadow-[2px_2px_0_#111]"
          style={{ bottom: "calc(6.25rem + env(safe-area-inset-bottom, 0px))" }}
        >
          <Plus className="h-5 w-5 flex-shrink-0" />
          <span className={cn("overflow-hidden whitespace-nowrap transition-all duration-200", scrollingDown ? "max-w-0 opacity-0" : "max-w-28")}>{goalsMode ? "New goal" : "New task"}</span>
        </button>
      )}

      {phone && filterSheet && !goalsMode && (
        <div className="fixed inset-0 z-[60] flex items-end" role="dialog" aria-modal="true" aria-label="Filter tasks">
          <button type="button" aria-label="Close" onClick={() => setFilterSheet(false)} className="absolute inset-0 cursor-default bg-black/50" />
          <div
            className="task-sheet relative w-full rounded-t-3xl border-[2.5px] border-b-0 border-outline bg-surface px-4 pt-3"
            style={{ paddingBottom: "calc(1.25rem + env(safe-area-inset-bottom, 0px))" }}
          >
            <div className="mx-auto mb-3 h-1.5 w-10 rounded-full bg-border" />
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-lg font-bold">Show tasks</h2>
              {filter !== "all" && (
                <button
                  type="button"
                  onClick={() => {
                    setFilter("all");
                    setFilterSheet(false);
                  }}
                  className="cursor-pointer text-sm font-bold text-text-muted"
                >
                  Clear
                </button>
              )}
            </div>
            <div className="grid gap-2">
              {filterChips
                .filter((c) => c.show)
                .map(({ id, text, icon: Icon, on }) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={filter === id}
                    onClick={() => {
                      setFilter(id);
                      setFilterSheet(false);
                    }}
                    className={cn("flex w-full cursor-pointer items-center gap-3 rounded-2xl border-2 border-outline px-4 py-3 text-left text-base font-bold", filter === id ? on : "bg-surface-light text-foreground")}
                  >
                    <Icon className="h-4 w-4 flex-shrink-0" />
                    <span className="flex-1">{text}</span>
                    <span className="rounded-full border-2 border-outline bg-background/60 px-2 text-sm font-extrabold text-foreground">{counts[id]}</span>
                  </button>
                ))}
            </div>
          </div>
        </div>
      )}

      {showTaskModal && <TaskModal isOpen onClose={() => setShowTaskModal(false)} goalId={taskGoalId || undefined} />}
      {showGoalModal && <GoalModal isOpen onClose={() => setShowGoalModal(false)} />}
      {showGoalDetails && openGoal && <ExpandedGoalPipeline goal={openGoal} onClose={() => setShowGoalDetails(false)} orgId={organization?.id} />}
      {openId && (
        <TaskPanel
          taskId={openId}
          onClose={closeTask}
          isOwner={isOwner}
          userEmail={userEmail}
          userId={userId}
          members={members}
          goals={goals}
        />
      )}
    </>
  );
}
