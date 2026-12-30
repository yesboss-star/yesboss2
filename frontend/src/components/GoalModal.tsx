"use client";

import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { useFormDraft } from "@/hooks/useFormDraft";
import { useAuth } from "@/contexts/AuthContext";
import { useGoalStore } from "@/stores/goalStore";
import { useOrgChartStore } from "@/stores/orgChartStore";
import { useOrganizationStore } from "@/stores/organizationStore";
import { getAuthHeaders } from "@/lib/utils";
import { X, Loader2, Sparkles, Calendar, Flag, CheckCircle2, ChevronDown, Check, GitBranch, Clock } from "lucide-react";
import { DepartmentSelect, FIELD, Field, ModalShell, DraftNotice, PRIMARY_BUTTON, PersonMultiSelect, SECONDARY_BUTTON, Segmented, VisibilityChoice, departmentOptions } from "@/components/tasks/FormKit";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";
const DEPARTMENTS = ["Engineering", "Marketing", "Sales", "Operations", "Finance", "Human Resources", "Product", "Design", "Customer Support", "R&D", "Supply Chain", "Legal"];

const LABEL = "mb-1.5 flex items-center gap-1.5 text-[13px] font-bold text-text-muted";
const PRIORITIES = [
  { id: "low", label: "Low" },
  { id: "medium", label: "Medium" },
  { id: "high", label: "High" },
  { id: "urgent", label: "Urgent" },
];


interface GoalModalProps {
  isOpen: boolean;
  onClose: () => void;
  onBack?: () => void;
}

export default function GoalModal({ isOpen, onClose, onBack }: GoalModalProps) {
  const { createGoal, loading } = useGoalStore();
  const { organization } = useOrganizationStore();
  const { members, fetchOrgMembers } = useOrgChartStore();
  const { user, role } = useAuth();
  const isOwner = role === "owner";
  // An employee makes goals for themselves and for their own department(s): the department is one of theirs, the goal is
  // theirs unless they pick colleagues from that department, and who reviews it stays with the owner.
  const me = members.find((m) => m.email?.toLowerCase() === ((user as { email?: string } | null)?.email || "").toLowerCase());
  const myDepts = useMemo(() => {
    const all = [me?.department, ...(me?.departments || [])].map((d) => (d || "").trim()).filter(Boolean);
    return all.filter((d, i) => all.findIndex((x) => x.toLowerCase() === d.toLowerCase()) === i);
  }, [me?.department, me?.departments]);
  const [formData, setFormData] = useState({
    title: "",
    description: "",
    priority: "medium",
    timeline: "",
    due_date: "",
    department: "",
    assignee_id: [] as string[],
    assignee_name: [] as string[],
    reviewer_id: [] as string[],
    reviewer_name: [] as string[],
    goal_type: "short_term" as "short_term" | "long_term",
    duration: "one_time" as "one_time" | "continuous",
    end_date: "",
    parent_goal_id: "",
    parent_goal_title: "",
  });
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [analyzing, setAnalyzing] = useState(false);
  const [detectedDept, setDetectedDept] = useState<string | null>(null);
  const [existingGoals, setExistingGoals] = useState<Array<{ id: string; title: string; goal_type?: string; personal?: boolean }>>([]);
  const [parentSearchOpen, setParentSearchOpen] = useState(false);
  const [parentQuery, setParentQuery] = useState("");
  const parentRef = useRef<HTMLDivElement>(null);
  const [breakdownSuggestions, setBreakdownSuggestions] = useState<{ sub_goals: any[]; tasks: any[] }>({ sub_goals: [], tasks: [] });
  const [selectedSubGoals, setSelectedSubGoals] = useState<Set<number>>(new Set());
  const [selectedTasks, setSelectedTasks] = useState<Set<number>>(new Set());
  const [fetchingBreakdown, setFetchingBreakdown] = useState(false);
  const [showBreakdown, setShowBreakdown] = useState(false);
  const [showMore, setShowMore] = useState(false);
  // An employee decides who sees the goal: only them (the starting choice) or the owner as well.
  const [shareWithOwner, setShareWithOwner] = useState(false);

  // What is typed here is kept for 5 minutes, so closing the window by accident or refreshing does not lose it.
  const blankForm = () => ({
    title: "", description: "", priority: "medium", timeline: "", due_date: "", department: "",
    assignee_id: [] as string[], assignee_name: [] as string[], reviewer_id: [] as string[], reviewer_name: [] as string[],
    goal_type: "short_term" as "short_term" | "long_term", duration: "one_time" as "one_time" | "continuous",
    end_date: "", parent_goal_id: "", parent_goal_title: "",
  });
  const draft = useFormDraft({
    kind: "goal",
    isOpen,
    value: { form: formData, shareWithOwner, showMore },
    worthKeeping: (v) => !!(v.form.title.trim() || v.form.description.trim() || v.form.due_date || v.form.end_date || v.form.assignee_id.length || v.form.reviewer_id.length || v.form.parent_goal_id),
    onRestore: (saved) => {
      setFormData({ ...blankForm(), ...saved.form });
      setShareWithOwner(!!saved.shareWithOwner);
      setShowMore(!!saved.showMore);
    },
    onBlank: () => {
      setFormData(blankForm());
      setShareWithOwner(false);
      setShowMore(false);
      setShowBreakdown(false);
      setBreakdownSuggestions({ sub_goals: [], tasks: [] });
    },
  });

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (parentRef.current && !parentRef.current.contains(e.target as Node)) setParentSearchOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  useEffect(() => {
    if (isOpen && organization?.id) {
      fetch(`${API_URL}/goals?organization_id=${organization.id}&limit=50`)
        .then((r) => r.json())
        .then((data) => setExistingGoals((data.goals || []).map((g: any) => ({ id: g._id || g.id, title: g.title, goal_type: g.goal_type, personal: !!g.personal }))))
        .catch(() => {});
    }
  }, [isOpen, organization?.id]);

  useEffect(() => {
    if (isOpen && organization?.id) {
      fetchOrgMembers(organization.id);
    }
  }, [isOpen, organization?.id, fetchOrgMembers]);

  const analyzeDepartment = useCallback(async (title: string, description: string) => {
    if (!title.trim() || title.trim().length < 5) {
      setDetectedDept(null);
      return;
    }
    setAnalyzing(true);
    try {
      const res = await fetch(`${API_URL}/goals/analyze-department`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title, description: description || title, industry: "" }),
      });
      const data = await res.json();
      if (isOwner && data.department && !formData.department) {
        setDetectedDept(data.department);
        setFormData((prev) => ({ ...prev, department: data.department }));
      }
    } catch {
      // silent
    } finally {
      setAnalyzing(false);
    }
  }, [isOwner]);

  useEffect(() => {
    if (!formData.title.trim() || !isOwner) return; // an employee's department is one of theirs, so the AI does not pick it
    const timer = setTimeout(() => {
      analyzeDepartment(formData.title, formData.description);
    }, 800);
    return () => clearTimeout(timer);
  }, [formData.title, formData.description, analyzeDepartment, isOwner]);

  const fetchBreakdown = useCallback(async () => {
    if (!formData.title.trim() || !organization?.id) return;
    setFetchingBreakdown(true);
    try {
      const res = await fetch(`${API_URL}/goals/suggest-breakdown`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: formData.title,
          description: formData.description || "",
          goal_type: formData.goal_type,
          department: formData.department || (isOwner ? "" : myDepts[0] || ""),
          industry: "",
        }),
      });
      if (res.ok) {
        const data = await res.json();
        setBreakdownSuggestions({ sub_goals: data.sub_goals || [], tasks: data.tasks || [] });
        setSelectedSubGoals(new Set());
        setSelectedTasks(new Set());
        setShowBreakdown(true);
      } else {
        setError(`Failed to generate breakdown (${res.status})`);
      }
    } catch (err) {
      setError("Network error while generating breakdown");
    } finally {
      setFetchingBreakdown(false);
    }
  }, [formData.title, formData.description, formData.goal_type, formData.department, organization?.id, isOwner, myDepts]);

  useEffect(() => {
    if (!formData.title.trim() || formData.title.trim().length < 4) {
      setBreakdownSuggestions({ sub_goals: [], tasks: [] });
      setShowBreakdown(false);
      return;
    }
    setShowBreakdown(false);
    setFetchingBreakdown(true);
    const timer = setTimeout(fetchBreakdown, 600);
    return () => clearTimeout(timer);
  }, [formData.title, formData.description, formData.goal_type, fetchBreakdown]);

  if (!isOpen) return null;

  // A sub-goal follows its parent: a personal goal's sub-goals are personal, a shared goal's are shared. With no parent an
  // employee's choice decides. The owner's goals are always shared.
  const parentGoal = formData.parent_goal_id ? existingGoals.find((g) => g.id === formData.parent_goal_id) : undefined;
  const personal = !isOwner && (parentGoal ? !!parentGoal.personal : !shareWithOwner);
  const choosable = !isOwner && !parentGoal;
  // what the form carries: an employee's department and assignee fall back to their own
  const department = formData.department || (isOwner ? "" : myDepts[0] || "");
  const selfIds = !isOwner && me ? [me.email] : [];
  const assigneeIds = formData.assignee_id.length ? formData.assignee_id : selfIds;
  const assigneeNames = formData.assignee_id.length ? formData.assignee_name : selfIds.map(() => me?.full_name || me?.email || "");
  const pickable = isOwner || department ? members : me ? [me] : []; // with no department of their own, an employee can only give a goal to themselves

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formData.title.trim()) {
      setError("Goal title is required");
      return;
    }
    if (!organization?.id) {
      setError("Organization not found");
      return;
    }

    // First click: generate breakdown instead of submitting
    if (!showBreakdown) {
      await fetchBreakdown();
      return;
    }

    setSubmitting(true);
    setError("");

    try {
      const created = await createGoal({
        title: formData.title,
        description: formData.description,
        priority: formData.priority,
        timeline: formData.timeline || undefined,
        due_date: formData.due_date || undefined,
        department: department || undefined,
        assignee_id: assigneeIds.length > 0 ? assigneeIds : undefined,
        assignee_name: assigneeNames.length > 0 ? assigneeNames : undefined,
        reviewer_id: isOwner && formData.reviewer_id.length > 0 ? formData.reviewer_id : undefined,
        reviewer_name: isOwner && formData.reviewer_name.length > 0 ? formData.reviewer_name : undefined,
        organization_id: organization.id,
        goal_type: formData.goal_type,
        duration: formData.duration,
        end_date: formData.end_date || undefined,
        parent_goal_id: formData.parent_goal_id || undefined,
        personal: personal || undefined,
      });

      const goalId = created?.id;
      const orgId = organization.id;

      // Create selected sub-goals (inherit assignee from parent)
      if (goalId && selectedSubGoals.size > 0) {
        const subGoalPromises = Array.from(selectedSubGoals).map(async (i) => {
          const sg = breakdownSuggestions.sub_goals[i];
          if (!sg) return;
          try {
            await createGoal({
              title: sg.title,
              description: sg.description || sg.title,
              priority: sg.priority || "medium",
              department: (isOwner ? sg.department : "") || department || "",
              assignee_id: assigneeIds.length > 0 ? assigneeIds : undefined,
              assignee_name: assigneeNames.length > 0 ? assigneeNames : undefined,
              organization_id: orgId,
              goal_type: "short_term",
              duration: "one_time",
              parent_goal_id: goalId,
              timeline: sg.suggested_timeline || "",
              personal: personal || undefined,
            });
          } catch {}
        });
        await Promise.all(subGoalPromises);
      }

      // Create selected tasks (inherit assignee from parent)
      if (goalId && selectedTasks.size > 0) {
        const taskPromises = Array.from(selectedTasks).map(async (i) => {
          const t = breakdownSuggestions.tasks[i];
          if (!t) return;
          try {
            await fetch(`${API_URL}/tasks`, {
              method: "POST",
              headers: { "Content-Type": "application/json", ...getAuthHeaders() },
              body: JSON.stringify({
                title: t.title,
                description: t.description || t.title,
                priority: t.priority || "medium",
                status: "pending",
                goal_id: goalId,
                organization_id: orgId,
                assignee_name: assigneeNames.length > 0 ? assigneeNames.join(", ") : (t.assignee_hint || ""),
                assignee_id: assigneeIds.length > 0 ? assigneeIds : undefined,
                personal: personal || undefined,
              }),
            });
          } catch {}
        });
        await Promise.all(taskPromises);
      }

      setFormData({
        title: "", description: "", priority: "medium", timeline: "",
        due_date: "",
        department: "", assignee_id: [], assignee_name: [],
        reviewer_id: [], reviewer_name: [],
        goal_type: "short_term", duration: "one_time", end_date: "",
        parent_goal_id: "", parent_goal_title: "",
      });
      setShareWithOwner(false);
      draft.discard();
      setDetectedDept(null);
      setBreakdownSuggestions({ sub_goals: [], tasks: [] });
      setSelectedSubGoals(new Set());
      setSelectedTasks(new Set());
      onClose();
    } catch (err: any) {
      setError(err.message || "Failed to create goal");
    } finally {
      setSubmitting(false);
    }
  };

  const deptOptions = departmentOptions(members, DEPARTMENTS);
  const parentPool = existingGoals
    .filter((g) => g.title.toLowerCase().includes(parentQuery.toLowerCase()) && g.id !== formData.parent_goal_id)
    .filter((g) => (formData.goal_type === "short_term" ? g.goal_type === "long_term" : true));
  const breakdownCard = (on: boolean) =>
    `w-full cursor-pointer rounded-xl border-2 p-2.5 text-left text-xs transition-all ${on ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-400" : "border-outline bg-surface text-text-muted hover:-translate-y-0.5"}`;
  const tick = (on: boolean) => `flex h-4 w-4 flex-shrink-0 items-center justify-center rounded border-2 ${on ? "border-emerald-500 bg-emerald-500" : "border-outline"}`;

  return (
    <ModalShell
      title="New goal"
      onClose={onClose}
      onBack={onBack}
      onSubmit={handleSubmit}
      footer={
        <>
          <button type="button" onClick={onClose} className={SECONDARY_BUTTON}>Cancel</button>
          <button type="submit" disabled={submitting || loading || fetchingBreakdown || !formData.title.trim()} className={PRIMARY_BUTTON}>
            {submitting ? (
              <><Loader2 className="h-4 w-4 animate-spin" /> Creating...</>
            ) : fetchingBreakdown ? (
              <><Loader2 className="h-4 w-4 animate-spin" /> Generating...</>
            ) : !showBreakdown ? (
              <><Sparkles className="h-4 w-4" /> Generate Breakdown</>
            ) : (selectedSubGoals.size > 0 || selectedTasks.size > 0) ? (
              <><Sparkles className="h-4 w-4" /> Create Goal
                {selectedSubGoals.size > 0 && ` (+${selectedSubGoals.size} sub-goal${selectedSubGoals.size > 1 ? "s" : ""})`}
                {selectedTasks.size > 0 && ` (+${selectedTasks.size} task${selectedTasks.size > 1 ? "s" : ""})`}
              </>
            ) : (
              <><Sparkles className="h-4 w-4" /> Create Goal</>
            )}
          </button>
        </>
      }
    >
      {error && <div className="rounded-xl border-2 border-outline bg-rose-500/10 p-3 text-sm text-rose-400">{error}</div>}
      {draft.restored && <DraftNotice onStartFresh={draft.startFresh} />}

      <input
        type="text"
        autoFocus
        aria-label="Goal title"
        value={formData.title}
        onChange={(e) => setFormData({ ...formData, title: e.target.value })}
        placeholder="What is the goal?"
        className="w-full border-0 border-b-[2.5px] border-outline bg-transparent px-0.5 py-2 text-xl font-extrabold outline-none placeholder:font-bold placeholder:text-text-muted"
      />

      {choosable && <VisibilityChoice shared={shareWithOwner} onChange={setShareWithOwner} what="goal" />}
      {!isOwner && parentGoal && (
        <p className="-mt-2 text-xs text-text-muted">
          {personal ? "This goal is only for you, like the goal it sits under." : "This goal is shared with the owner, like the goal it sits under."}
        </p>
      )}

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Goal type" icon={GitBranch}>
          <Segmented label="Goal type" value={formData.goal_type} onChange={(id) => setFormData({ ...formData, goal_type: id })} options={[{ id: "short_term", label: "Short term" }, { id: "long_term", label: "Long term" }]} />
        </Field>
        <Field label="Duration" icon={Clock}>
          <Segmented label="Duration" value={formData.duration} onChange={(id) => setFormData({ ...formData, duration: id })} options={[{ id: "one_time", label: "One time" }, { id: "continuous", label: "Continuous" }]} />
        </Field>
      </div>

      <Field label="Priority">
        <Segmented label="Priority" value={formData.priority} onChange={(id) => setFormData({ ...formData, priority: id })} options={PRIORITIES} />
      </Field>

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Deadline" icon={Calendar} htmlFor="goal-deadline">
          <input id="goal-deadline" type="date" value={formData.due_date} onChange={(e) => setFormData({ ...formData, due_date: e.target.value })} className={FIELD} />
        </Field>
        {formData.duration === "continuous" && (
          <Field label="End date" hint="optional" icon={Calendar} htmlFor="goal-end" className="task-rise">
            <input id="goal-end" type="date" value={formData.end_date} onChange={(e) => setFormData({ ...formData, end_date: e.target.value })} className={FIELD} />
          </Field>
        )}
      </div>

      {!personal && (
      <Field label="Department" icon={Flag} htmlFor="goal-dept" hint={isOwner ? "AI picks one, you can change it" : "your own department"}>
        {isOwner ? (
          <>
            <DepartmentSelect id="goal-dept" value={formData.department} options={deptOptions} onChange={(d) => setFormData({ ...formData, department: d })} />
            {analyzing && (
              <div className="mt-1.5 flex items-center gap-1.5 text-xs text-primary">
                <Loader2 className="h-3 w-3 animate-spin" /> AI analyzing...
              </div>
            )}
            {detectedDept && !analyzing && formData.department === detectedDept && (
              <div className="mt-1.5 flex items-center gap-1 text-xs text-emerald-400">
                <CheckCircle2 className="h-3 w-3" /> AI detected: {detectedDept}
              </div>
            )}
          </>
        ) : myDepts.length === 0 ? (
          <p className="text-sm text-text-muted">Your department is not set yet, so this goal is just for you.</p>
        ) : myDepts.length === 1 ? (
          <span id="goal-dept" className="inline-flex items-center rounded-full border-2 border-outline bg-surface-light px-3 py-1 text-sm font-bold">{myDepts[0]}</span>
        ) : (
          <Segmented label="Department" value={department} onChange={(d) => setFormData({ ...formData, department: d })} options={myDepts.map((d) => ({ id: d, label: d }))} />
        )}
      </Field>
      )}

      {!personal && (
      <div>
        <PersonMultiSelect
          label="Assign to"
          valueIds={assigneeIds}
          valueNames={assigneeNames}
          members={pickable}
          filterDept={department || null}
          onChange={(ids, names) => setFormData({ ...formData, assignee_id: ids, assignee_name: names })}
        />
        {assigneeIds.length > 0 && <p className="mt-1.5 text-xs text-text-muted">Tasks will be shown to these people in real-time</p>}
      </div>
      )}


          <button type="button" aria-expanded={showMore} onClick={() => setShowMore((v) => !v)} className="inline-flex cursor-pointer items-center gap-1.5 text-[13px] font-extrabold text-accent">
            <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showMore ? "rotate-180" : ""}`} strokeWidth={3} />
            {showMore ? "Fewer details" : isOwner ? "More details: description, parent goal, reviewer" : "More details: description, parent goal"}
          </button>

          {showMore && (
            <div className="task-rise space-y-4">
              <div>
                <label className={LABEL} htmlFor="goal-desc">Description</label>
                <textarea id="goal-desc" value={formData.description} onChange={(e) => setFormData({ ...formData, description: e.target.value })} placeholder="Describe the goal and its expected outcomes..." rows={2} className={`${FIELD} resize-none`} />
              </div>

              <div ref={parentRef} className="relative">
                <span className={LABEL}>
                  <GitBranch className="mr-1 inline h-3.5 w-3.5" />
                  {formData.goal_type === "short_term" ? "Link under a long-term goal (optional)" : "Parent goal (optional, makes this a sub-goal)"}
                </span>
                {formData.goal_type === "short_term" && !formData.parent_goal_id && (
                  <p className="mb-2 flex items-center gap-2 text-[11px] text-text-muted">
                    <GitBranch className="h-3.5 w-3.5 flex-shrink-0 text-primary" />
                    Short-term goals work best linked to a long-term goal.
                  </p>
                )}
                {formData.parent_goal_id && (
                  <div className="mb-1 flex items-center gap-2 rounded-full border-2 border-outline bg-surface-light px-3 py-1.5 text-sm font-bold">
                    <span className="truncate">Sub-goal of: {formData.parent_goal_title}</span>
                    <button type="button" aria-label="Remove parent goal" onClick={() => setFormData({ ...formData, parent_goal_id: "", parent_goal_title: "" })} className="ml-auto cursor-pointer">
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                )}
                {!formData.parent_goal_id && (
                  <div className="relative">
                    <input
                      type="text"
                      value={parentQuery}
                      onChange={(e) => { setParentQuery(e.target.value); setParentSearchOpen(true); }}
                      onFocus={() => setParentSearchOpen(true)}
                      placeholder={formData.goal_type === "short_term" ? "Search long-term goals..." : "Search existing goals..."}
                      className={FIELD}
                    />
                    {parentSearchOpen && (
                      <div className="task-pop absolute z-50 mt-1 max-h-48 w-full overflow-y-auto rounded-2xl border-[2.5px] border-outline bg-background shadow-[4px_4px_0_var(--shadow-hard)]">
                        {parentPool.slice(0, 8).map((g) => (
                          <button
                            key={g.id}
                            type="button"
                            onClick={() => { setFormData({ ...formData, parent_goal_id: g.id, parent_goal_title: g.title }); setParentSearchOpen(false); setParentQuery(""); }}
                            className="flex w-full cursor-pointer items-center gap-2 px-4 py-2.5 text-left text-sm hover:bg-surface"
                          >
                            <GitBranch className="h-4 w-4 flex-shrink-0 text-text-muted" />
                            <span className="truncate">{g.title}</span>
                            {g.goal_type && <span className="ml-auto text-[10px] capitalize text-text-muted">{g.goal_type.replace("_", " ")}</span>}
                          </button>
                        ))}
                        {parentPool.length === 0 && (
                          <div className="p-3 text-xs text-text-muted">
                            {formData.goal_type === "short_term" ? "No long-term goals found. Create a long-term goal first." : "No goals found"}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {isOwner && (
                <PersonMultiSelect
                  label="Reviewer"
                  valueIds={formData.reviewer_id}
                  valueNames={formData.reviewer_name}
                  members={members}
                  filterDept={formData.department || null}
                  onChange={(ids, names) => setFormData({ ...formData, reviewer_id: ids, reviewer_name: names })}
                />
              )}
            </div>
          )}

          {/* AI Suggestions */}
          {fetchingBreakdown && formData.title.trim().length >= 5 && (
            <div className="rounded-2xl border-2 border-outline bg-surface-light p-4 text-center">
              <Loader2 className="mx-auto mb-2 h-5 w-5 animate-spin text-primary" />
              <p className="text-xs text-text-muted">AI is analyzing your goal and suggesting breakdown...</p>
            </div>
          )}

          {!fetchingBreakdown && (breakdownSuggestions.sub_goals.length > 0 || breakdownSuggestions.tasks.length > 0) && (
            <div className="task-rise rounded-2xl border-2 border-outline bg-surface-light p-4">
              <h4 className="mb-3 flex items-center gap-2 text-sm font-semibold">
                <Sparkles className="h-4 w-4 text-primary" />
                AI Suggested Breakdown
                <span className="text-[10px] font-normal text-text-muted">(select items to auto-create)</span>
              </h4>

              {breakdownSuggestions.sub_goals.length > 0 && (
                <div className="mb-3">
                  <p className="mb-2 text-xs font-medium text-text-muted">Sub-Goals</p>
                  <div className="space-y-1.5">
                    {breakdownSuggestions.sub_goals.map((sg: any, i: number) => {
                      const sel = selectedSubGoals.has(i);
                      return (
                        <button
                          key={i}
                          type="button"
                          onClick={() => {
                            const next = new Set(selectedSubGoals);
                            sel ? next.delete(i) : next.add(i);
                            setSelectedSubGoals(next);
                          }}
                          className={breakdownCard(sel)}
                        >
                          <div className="flex items-center gap-2">
                            <div className={tick(sel)}>{sel && <Check className="h-3 w-3 text-white" />}</div>
                            <div className="min-w-0 flex-1">
                              <span className="font-medium text-foreground">{sg.title}</span>
                              <p className="truncate text-[10px] text-text-muted">{sg.description}</p>
                              <div className="mt-1 flex items-center gap-2">
                                {sg.department && <span className="rounded-full bg-primary/10 px-1.5 py-0.5 text-[9px] text-primary">{sg.department}</span>}
                                {sg.priority && <span className={`rounded-full px-1.5 py-0.5 text-[9px] ${sg.priority === "high" ? "bg-red-500/10 text-red-400" : "bg-amber-500/10 text-amber-400"}`}>{sg.priority}</span>}
                                {sg.suggested_timeline && <span className="text-[9px] text-text-muted">{sg.suggested_timeline}</span>}
                              </div>
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {breakdownSuggestions.tasks.length > 0 && (
                <div>
                  <p className="mb-2 text-xs font-medium text-text-muted">Tasks</p>
                  <div className="space-y-1.5">
                    {breakdownSuggestions.tasks.map((t: any, i: number) => {
                      const sel = selectedTasks.has(i);
                      return (
                        <button
                          key={i}
                          type="button"
                          onClick={() => {
                            const next = new Set(selectedTasks);
                            sel ? next.delete(i) : next.add(i);
                            setSelectedTasks(next);
                          }}
                          className={breakdownCard(sel)}
                        >
                          <div className="flex items-center gap-2">
                            <div className={tick(sel)}>{sel && <Check className="h-3 w-3 text-white" />}</div>
                            <div className="min-w-0 flex-1">
                              <span className="font-medium text-foreground">{t.title}</span>
                              <p className="truncate text-[10px] text-text-muted">{t.description}</p>
                              <div className="mt-1 flex items-center gap-2">
                                {t.priority && <span className={`rounded-full px-1.5 py-0.5 text-[9px] ${t.priority === "high" ? "bg-red-500/10 text-red-400" : "bg-amber-500/10 text-amber-400"}`}>{t.priority}</span>}
                                {t.assignee_hint && <span className="text-[9px] text-text-muted">Assignee: {t.assignee_hint}</span>}
                              </div>
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {(selectedSubGoals.size > 0 || selectedTasks.size > 0) && (
                <p className="mt-2 flex items-center gap-1 text-[10px] text-emerald-400">
                  <CheckCircle2 className="h-3 w-3" />
                  {selectedSubGoals.size} sub-goal{selectedSubGoals.size !== 1 ? "s" : ""}
                  {selectedTasks.size > 0 && (selectedSubGoals.size > 0 ? " & " : " ")}
                  {selectedTasks.size > 0 && `${selectedTasks.size} task${selectedTasks.size !== 1 ? "s" : ""}`}
                  {" "}will be created automatically
                </p>
              )}
            </div>
          )}
    </ModalShell>
  );
}
