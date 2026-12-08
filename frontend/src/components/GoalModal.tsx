"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { useGoalStore } from "@/stores/goalStore";
import { useOrgChartStore } from "@/stores/orgChartStore";
import { useOrganizationStore } from "@/stores/organizationStore";
import { getAuthHeaders } from "@/lib/utils";
import { X, Loader2, Sparkles, Calendar, Users, Flag, CheckCircle2, ChevronDown, Check, GitBranch, Clock, ArrowLeft } from "lucide-react";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";
const DEPARTMENTS = ["Engineering", "Marketing", "Sales", "Operations", "Finance", "Human Resources", "Product", "Design", "Customer Support", "R&D", "Supply Chain", "Legal"];

const LABEL = "mb-1.5 block text-xs font-extrabold uppercase tracking-wider text-text-muted";
const FIELD = "w-full rounded-xl border-2 border-outline bg-surface-light px-3.5 py-2.5 text-sm outline-none transition-shadow focus:shadow-[0_0_0_3px_var(--highlight)]";
const PRIORITIES = [
  { id: "low", label: "Low" },
  { id: "medium", label: "Medium" },
  { id: "high", label: "High" },
  { id: "urgent", label: "Urgent" },
];

function PersonMultiSelect({ label, valueIds, valueNames, members, filterDept, onChange }: {
  label: string;
  valueIds: string[];
  valueNames: string[];
  members: { id: string; email: string; full_name: string; department: string; role: string }[];
  filterDept?: string | null;
  onChange: (ids: string[], names: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const ref = useRef<HTMLDivElement>(null);

  const filtered = members.filter((m) => {
    const deptMatch = !filterDept || m.department?.toLowerCase() === filterDept.toLowerCase();
    const q = query.toLowerCase();
    return deptMatch && (m.full_name.toLowerCase().includes(q) || m.email.toLowerCase().includes(q));
  });

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  const toggleMember = (email: string, name: string) => {
    if (valueIds.includes(email)) {
      onChange(valueIds.filter((id) => id !== email), valueNames.filter((n) => n !== name));
    } else {
      onChange([...valueIds, email], [...valueNames, name]);
    }
    setQuery("");
  };

  return (
    <div ref={ref} className="relative">
      <label className={LABEL}><Users className="mr-1 inline h-3.5 w-3.5" />{label}</label>
      {valueIds.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mb-2">
          {valueIds.map((id, i) => (
            <span key={id} className="inline-flex items-center gap-1 rounded-full border-2 border-outline bg-surface-light px-2.5 py-0.5 text-xs font-bold">
              {valueNames[i] || id}
              <button type="button" onClick={() => onChange(valueIds.filter((_, j) => j !== i), valueNames.filter((_, j) => j !== i))} className="cursor-pointer hover:text-primary-light">
                <X className="w-3 h-3" />
              </button>
            </span>
          ))}
        </div>
      )}
      <div className="relative">
        <input
          type="text"
          value={query}
          onChange={(e) => { setQuery(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          placeholder="Type name to search..."
          className={`${FIELD} pr-10`}
        />
        <ChevronDown className="absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-text-muted pointer-events-none" />
      </div>
      {open && (
        <div className="task-pop absolute z-50 mt-1 max-h-48 w-full overflow-y-auto rounded-2xl border-[2.5px] border-outline bg-background shadow-[4px_4px_0_var(--shadow-hard)]">
          {filtered.length > 0 ? (
            filtered.slice(0, 8).map((m) => {
              const selected = valueIds.includes(m.email);
              return (
                <button
                  key={m.email}
                  type="button"
                  onClick={() => toggleMember(m.email, m.full_name)}
                  className={`w-full text-left px-4 py-2.5 text-sm hover:bg-surface flex items-center gap-2 ${
                    selected ? "bg-primary/10 text-primary" : ""
                  }`}
                >
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center flex-shrink-0 ${
                    selected ? "bg-primary border-primary" : "border-border"
                  }`}>
                    {selected && <Check className="w-3 h-3 text-white" />}
                  </div>
                  <span className="w-7 h-7 rounded-full bg-primary/10 flex items-center justify-center text-[10px] font-medium text-primary flex-shrink-0">
                    {m.full_name.charAt(0)}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium">{m.full_name}</p>
                    <p className="text-[10px] text-text-muted truncate">{m.email} &middot; {m.department || m.role}</p>
                  </div>
                </button>
              );
            })
          ) : (
            <div className="p-3 text-xs text-text-muted">No matching members found</div>
          )}
        </div>
      )}
    </div>
  );
}

interface GoalModalProps {
  isOpen: boolean;
  onClose: () => void;
  onBack?: () => void;
}

export default function GoalModal({ isOpen, onClose, onBack }: GoalModalProps) {
  const { createGoal, loading } = useGoalStore();
  const { organization } = useOrganizationStore();
  const { members, fetchOrgMembers } = useOrgChartStore();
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
  const [existingGoals, setExistingGoals] = useState<Array<{ id: string; title: string; goal_type?: string }>>([]);
  const [parentSearchOpen, setParentSearchOpen] = useState(false);
  const [parentQuery, setParentQuery] = useState("");
  const parentRef = useRef<HTMLDivElement>(null);
  const [breakdownSuggestions, setBreakdownSuggestions] = useState<{ sub_goals: any[]; tasks: any[] }>({ sub_goals: [], tasks: [] });
  const [selectedSubGoals, setSelectedSubGoals] = useState<Set<number>>(new Set());
  const [selectedTasks, setSelectedTasks] = useState<Set<number>>(new Set());
  const [fetchingBreakdown, setFetchingBreakdown] = useState(false);
  const [showBreakdown, setShowBreakdown] = useState(false);
  const [showMore, setShowMore] = useState(false);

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
        .then((data) => setExistingGoals((data.goals || []).map((g: any) => ({ id: g._id || g.id, title: g.title, goal_type: g.goal_type }))))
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
      if (data.department && !formData.department) {
        setDetectedDept(data.department);
        setFormData((prev) => ({ ...prev, department: data.department }));
      }
    } catch {
      // silent
    } finally {
      setAnalyzing(false);
    }
  }, []);

  useEffect(() => {
    if (!formData.title.trim()) return;
    const timer = setTimeout(() => {
      analyzeDepartment(formData.title, formData.description);
    }, 800);
    return () => clearTimeout(timer);
  }, [formData.title, formData.description, analyzeDepartment]);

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
          department: formData.department || "",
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
  }, [formData.title, formData.description, formData.goal_type, formData.department, organization?.id]);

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
        department: formData.department || undefined,
        assignee_id: formData.assignee_id.length > 0 ? formData.assignee_id : undefined,
        assignee_name: formData.assignee_name.length > 0 ? formData.assignee_name : undefined,
        reviewer_id: formData.reviewer_id.length > 0 ? formData.reviewer_id : undefined,
        reviewer_name: formData.reviewer_name.length > 0 ? formData.reviewer_name : undefined,
        organization_id: organization.id,
        goal_type: formData.goal_type,
        duration: formData.duration,
        end_date: formData.end_date || undefined,
        parent_goal_id: formData.parent_goal_id || undefined,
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
              department: sg.department || formData.department || "",
              assignee_id: formData.assignee_id.length > 0 ? formData.assignee_id : undefined,
              assignee_name: formData.assignee_name.length > 0 ? formData.assignee_name : undefined,
              organization_id: orgId,
              goal_type: "short_term",
              duration: "one_time",
              parent_goal_id: goalId,
              timeline: sg.suggested_timeline || "",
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
                assignee_name: formData.assignee_name.length > 0 ? formData.assignee_name.join(", ") : (t.assignee_hint || ""),
                assignee_id: formData.assignee_id.length > 0 ? formData.assignee_id : undefined,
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

  const orgDepartments = Array.from(new Set(members.map((m) => (m.department || "").trim()).filter(Boolean))).sort((a, b) => a.localeCompare(b));
  const quickDepartments = (orgDepartments.length > 0 ? orgDepartments : DEPARTMENTS).slice(0, 8);
  const parentPool = existingGoals
    .filter((g) => g.title.toLowerCase().includes(parentQuery.toLowerCase()) && g.id !== formData.parent_goal_id)
    .filter((g) => (formData.goal_type === "short_term" ? g.goal_type === "long_term" : true));
  const choice = (on: boolean) =>
    `cursor-pointer rounded-full border-2 border-outline px-3.5 py-1 text-sm font-bold transition-transform hover:-translate-y-0.5 ${on ? "bg-highlight text-on-highlight" : "bg-surface text-foreground"}`;
  const breakdownCard = (on: boolean) =>
    `w-full cursor-pointer rounded-xl border-2 p-2.5 text-left text-xs transition-all ${on ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-400" : "border-outline bg-surface text-text-muted hover:-translate-y-0.5"}`;
  const tick = (on: boolean) => `flex h-4 w-4 flex-shrink-0 items-center justify-center rounded border-2 ${on ? "border-emerald-500 bg-emerald-500" : "border-outline"}`;

  return (
    <div className="fixed inset-0 z-50 grid place-items-start justify-center overflow-y-auto p-4 sm:p-6">
      <div className="fixed inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <div className="task-sheet relative my-auto w-full max-w-[34rem] rounded-3xl border-[2.5px] border-outline bg-surface shadow-[6px_6px_0_var(--shadow-hard)]">
        <form onSubmit={handleSubmit} className="space-y-4 p-5 sm:p-6">
          <div className="flex items-center justify-between">
            <span className="text-xs font-extrabold uppercase tracking-wider text-text-muted">New goal</span>
            <div className="flex items-center gap-1.5">
              {onBack && (
                <button type="button" onClick={onBack} aria-label="Back" className="grid h-9 w-9 cursor-pointer place-items-center rounded-full border-2 border-outline transition-transform hover:-rotate-6">
                  <ArrowLeft className="h-4 w-4" />
                </button>
              )}
              <button type="button" onClick={onClose} aria-label="Close" className="grid h-9 w-9 cursor-pointer place-items-center rounded-full border-2 border-outline transition-transform hover:rotate-90">
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          {error && <div className="rounded-xl border-2 border-outline bg-rose-500/10 p-3 text-sm text-rose-400">{error}</div>}

          <input
            type="text"
            autoFocus
            aria-label="Goal title"
            value={formData.title}
            onChange={(e) => setFormData({ ...formData, title: e.target.value })}
            placeholder="What is the goal?"
            className="w-full border-0 border-b-[2.5px] border-outline bg-transparent px-0.5 py-2 text-xl font-extrabold outline-none placeholder:font-bold placeholder:text-text-muted"
          />

          <div className="flex flex-wrap gap-x-6 gap-y-3">
            <div>
              <span className={LABEL}><GitBranch className="mr-1 inline h-3.5 w-3.5" />Goal type</span>
              <div className="flex gap-1.5" role="group" aria-label="Goal type">
                {([["short_term", "Short term"], ["long_term", "Long term"]] as const).map(([id, text]) => (
                  <button key={id} type="button" aria-pressed={formData.goal_type === id} onClick={() => setFormData({ ...formData, goal_type: id })} className={choice(formData.goal_type === id)}>{text}</button>
                ))}
              </div>
            </div>
            <div>
              <span className={LABEL}><Clock className="mr-1 inline h-3.5 w-3.5" />Duration</span>
              <div className="flex gap-1.5" role="group" aria-label="Duration">
                {([["one_time", "One time"], ["continuous", "Continuous"]] as const).map(([id, text]) => (
                  <button key={id} type="button" aria-pressed={formData.duration === id} onClick={() => setFormData({ ...formData, duration: id })} className={choice(formData.duration === id)}>{text}</button>
                ))}
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
            <div>
              <span className={LABEL}>Priority</span>
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Priority">
                {PRIORITIES.map((p) => (
                  <button key={p.id} type="button" aria-pressed={formData.priority === p.id} onClick={() => setFormData({ ...formData, priority: p.id })} className={choice(formData.priority === p.id)}>{p.label}</button>
                ))}
              </div>
            </div>
            <div className="min-w-[9rem] flex-1">
              <label className={LABEL} htmlFor="goal-deadline"><Calendar className="mr-1 inline h-3.5 w-3.5" />Deadline</label>
              <input id="goal-deadline" type="date" value={formData.due_date} onChange={(e) => setFormData({ ...formData, due_date: e.target.value })} className={FIELD} />
            </div>
            {formData.duration === "continuous" && (
              <div className="task-rise min-w-[9rem] flex-1">
                <label className={LABEL} htmlFor="goal-end"><Calendar className="mr-1 inline h-3.5 w-3.5" />End date (optional)</label>
                <input id="goal-end" type="date" value={formData.end_date} onChange={(e) => setFormData({ ...formData, end_date: e.target.value })} className={FIELD} />
              </div>
            )}
          </div>

          <div>
            <label className={LABEL} htmlFor="goal-dept"><Flag className="mr-1 inline h-3.5 w-3.5" />Department <span className="font-semibold normal-case tracking-normal">(AI detects it, you can edit)</span></label>
            <div className="mb-2 flex flex-wrap gap-1.5">
              {quickDepartments.map((d) => (
                <button
                  key={d}
                  type="button"
                  aria-pressed={formData.department === d}
                  onClick={() => setFormData({ ...formData, department: formData.department === d ? "" : d })}
                  className={`cursor-pointer rounded-full border-2 border-outline px-3 py-0.5 text-[13px] font-bold transition-transform hover:-translate-y-0.5 ${formData.department === d ? "bg-highlight text-on-highlight" : "bg-surface text-foreground"}`}
                >
                  {d}
                </button>
              ))}
            </div>
            <input id="goal-dept" type="text" value={formData.department} onChange={(e) => setFormData({ ...formData, department: e.target.value })} placeholder="or type another department" list="dept-list" className={FIELD} />
            <datalist id="dept-list">
              {DEPARTMENTS.map((d) => <option key={d} value={d} />)}
            </datalist>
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
          </div>

          <div>
            <PersonMultiSelect
              label="Defaulter (assign to)"
              valueIds={formData.assignee_id}
              valueNames={formData.assignee_name}
              members={members}
              filterDept={formData.department || null}
              onChange={(ids, names) => setFormData({ ...formData, assignee_id: ids, assignee_name: names })}
            />
            {formData.assignee_id.length > 0 && <p className="mt-1.5 text-xs text-text-muted">Tasks will be shown to these people in real-time</p>}
          </div>

          <button type="button" aria-expanded={showMore} onClick={() => setShowMore((v) => !v)} className="inline-flex cursor-pointer items-center gap-1.5 text-[13px] font-extrabold text-accent">
            <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showMore ? "rotate-180" : ""}`} strokeWidth={3} />
            {showMore ? "Fewer details" : "More details: description, parent goal, reviewer"}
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

              <PersonMultiSelect
                label="Reviewer"
                valueIds={formData.reviewer_id}
                valueNames={formData.reviewer_name}
                members={members}
                filterDept={formData.department || null}
                onChange={(ids, names) => setFormData({ ...formData, reviewer_id: ids, reviewer_name: names })}
              />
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

          <div className="flex gap-3 pt-1">
            <button type="button" onClick={onClose} className="cursor-pointer rounded-full border-[2.5px] border-outline bg-surface px-5 py-2.5 text-sm font-bold transition-transform hover:-translate-y-px">Cancel</button>
            <button
              type="submit"
              disabled={submitting || loading || fetchingBreakdown || !formData.title.trim()}
              className="flex flex-1 cursor-pointer items-center justify-center gap-2 rounded-full border-[2.5px] border-outline bg-accent px-5 py-2.5 text-sm font-bold text-white shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:cursor-not-allowed disabled:opacity-50"
            >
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
          </div>
        </form>
      </div>
    </div>
  );
}
