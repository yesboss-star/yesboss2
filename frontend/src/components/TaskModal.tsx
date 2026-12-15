"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { useTaskStore } from "@/stores/taskStore";
import { useGoalStore } from "@/stores/goalStore";
import { useOrgChartStore } from "@/stores/orgChartStore";
import { useOrganizationStore } from "@/stores/organizationStore";
import { useAuth } from "@/contexts/AuthContext";
import { X, Loader2, Sparkles, Calendar, Users, Flag, CheckSquare, ChevronDown, Check, Clock, AlertTriangle, Zap, ArrowLeft, Info } from "lucide-react";

const LABEL = "mb-1.5 block text-xs font-extrabold uppercase tracking-wider text-text-muted";
const FIELD = "w-full rounded-xl border-2 border-outline bg-surface-light px-3.5 py-2.5 text-sm outline-none transition-shadow focus:shadow-[0_0_0_3px_var(--highlight)]";
const PRIORITIES = [
  { id: "low", label: "Low" },
  { id: "medium", label: "Medium" },
  { id: "high", label: "High" },
  { id: "urgent", label: "Urgent" },
];
const DEFAULT_DEPARTMENTS = ["Engineering", "Marketing", "Sales", "Operations", "Finance", "Human Resources", "Product", "Design", "Customer Support", "R&D", "Supply Chain", "Legal"];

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

interface TaskModalProps {
  isOpen: boolean;
  onClose: () => void;
  goalId?: string;
  onBack?: () => void;
  /** Fills the form when it opens (for example an idea from Brainstorming). Everything can still be changed before the task is created. */
  initial?: { title?: string; description?: string; assigneeEmail?: string; assigneeName?: string };
  /** Called once the task has been created (before the form closes). */
  onCreated?: () => void;
}

export default function TaskModal({ isOpen, onClose, goalId, onBack, initial, onCreated }: TaskModalProps) {
  const { createTask, loading, fetchSuggestions, fetchDeadlineSuggestion, fetchWorkloadCheck } = useTaskStore();
  const { goals } = useGoalStore();
  const { organization } = useOrganizationStore();
  const { members, fetchOrgMembers } = useOrgChartStore();
  const { user } = useAuth();
  const [formData, setFormData] = useState({
    title: initial?.title || "",
    description: initial?.description || "",
    priority: "medium",
    due_date: "",
    department: "",
    goal_id: goalId || "",
    assignee_id: (initial?.assigneeEmail ? [initial.assigneeEmail] : []) as string[],
    assignee_name: (initial?.assigneeEmail ? [initial.assigneeName || initial.assigneeEmail] : []) as string[],
  });

  useEffect(() => {
    if (isOpen && goalId) {
      setFormData((prev) => ({ ...prev, goal_id: goalId }));
    }
  }, [isOpen, goalId]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [showMore, setShowMore] = useState(!!goalId);

  const [suggestions, setSuggestions] = useState<any>(null);
  const [suggestionsLoading, setSuggestionsLoading] = useState(false);
  const [deadlineSuggestion, setDeadlineSuggestion] = useState<any>(null);
  const [deadlineLoading, setDeadlineLoading] = useState(false);
  const [workloadWarnings, setWorkloadWarnings] = useState<Record<string, any>>({});
  const debounceRef = useRef<any>(null);

  useEffect(() => {
    if (isOpen && organization?.id) {
      fetchOrgMembers(organization.id);
    }
  }, [isOpen, organization?.id, fetchOrgMembers]);

  const fetchSuggestionsDebounced = useCallback((title: string, description: string, department: string) => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    if (!title || title.length < 3 || !organization?.id) {
      setSuggestions(null);
      return;
    }
    debounceRef.current = setTimeout(async () => {
      setSuggestionsLoading(true);
      const result = await fetchSuggestions(organization.id, title, description, department);
      setSuggestions(result);
      setSuggestionsLoading(false);
    }, 600);
  }, [fetchSuggestions, organization?.id]);

  const fetchDeadlineDebounced = useCallback((title: string, description: string) => {
    if (!title || title.length < 3) {
      setDeadlineSuggestion(null);
      return;
    }
    fetchDeadlineSuggestion(title, description).then((r) => {
      setDeadlineSuggestion(r);
      setDeadlineLoading(false);
    });
  }, [fetchDeadlineSuggestion]);

  const handleTitleChange = (title: string) => {
    setFormData((prev) => ({ ...prev, title }));
    if (title.length >= 3) {
      setDeadlineLoading(true);
      fetchDeadlineDebounced(title, formData.description);
      fetchSuggestionsDebounced(title, formData.description, formData.department);
    } else {
      setSuggestions(null);
      setDeadlineSuggestion(null);
    }
  };

  const handleDescriptionChange = (description: string) => {
    setFormData((prev) => ({ ...prev, description }));
    if (formData.title.length >= 3) {
      setDeadlineLoading(true);
      fetchDeadlineDebounced(formData.title, description);
      fetchSuggestionsDebounced(formData.title, description, formData.department);
    }
  };

  const handleDepartmentChange = (department: string) => {
    setFormData((prev) => ({ ...prev, department }));
    if (formData.title.length >= 3) {
      fetchSuggestionsDebounced(formData.title, formData.description, department);
    }
  };

  useEffect(() => {
    if (formData.assignee_id.length > 0 && organization?.id) {
      formData.assignee_id.forEach((email) => {
        if (!workloadWarnings[email]) {
          fetchWorkloadCheck(organization.id, email).then((r) => {
            if (r) setWorkloadWarnings((prev) => ({ ...prev, [email]: r }));
          });
        }
      });
    }
  }, [formData.assignee_id, organization?.id, fetchWorkloadCheck, workloadWarnings]);

  // A form opened with a title already in it gets the same suggested deadline as one where the title was just typed
  useEffect(() => {
    if (isOpen && initial?.title && initial.title.length >= 3) {
      setDeadlineLoading(true);
      fetchDeadlineDebounced(initial.title, initial.description || "");
    }
    // only when the form opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen]);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formData.title.trim()) {
      setError("Task title is required");
      return;
    }
    if (!organization?.id) {
      setError("Organization not found");
      return;
    }

    setSubmitting(true);
    setError("");

    try {
      await createTask({
        title: formData.title,
        description: formData.description || undefined,
        priority: formData.priority,
        due_date: formData.due_date || undefined,
        department: formData.department || undefined,
        goal_id: formData.goal_id || undefined,
        assignee_id: formData.assignee_id.length > 0 ? formData.assignee_id : undefined,
        assignee_email: formData.assignee_id[0] || undefined,
        organization_id: organization.id,
      });

      setFormData({
        title: "", description: "", priority: "medium", due_date: "",
        department: "", goal_id: "", assignee_id: [], assignee_name: [],
      });
      setSuggestions(null);
      setDeadlineSuggestion(null);
      setWorkloadWarnings({});
      onCreated?.();
      onClose();
    } catch (err: any) {
      setError(err.message || "Failed to create task");
    } finally {
      setSubmitting(false);
    }
  };

  const userEmail = (user as any)?.email || "";
  // quick department picks: the ones people in this organisation already belong to (or common ones), typing any other still works
  const orgDepartments = Array.from(new Set(members.map((m) => (m.department || "").trim()).filter(Boolean))).sort((a, b) => a.localeCompare(b));
  const quickDepartments = (orgDepartments.length > 0 ? orgDepartments : DEFAULT_DEPARTMENTS).slice(0, 8);
  const hasSuggestions = suggestionsLoading || (suggestions && suggestions.suggestions?.length > 0);

  return (
    <div className="fixed inset-0 z-50 grid place-items-start justify-center overflow-y-auto p-4 sm:p-6">
      <div className="fixed inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <div className={`task-sheet relative my-auto w-full overflow-visible rounded-3xl border-[2.5px] border-outline bg-surface shadow-[6px_6px_0_var(--shadow-hard)] ${hasSuggestions ? "max-w-[52rem]" : "max-w-[34rem]"}`}>
        <form onSubmit={handleSubmit} className="flex flex-col md:flex-row">
          <div className="min-w-0 flex-1 space-y-4 p-5 sm:p-6">
            <div className="flex items-center justify-between">
              <span className="text-xs font-extrabold uppercase tracking-wider text-text-muted">New task</span>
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
              aria-label="Task title"
              value={formData.title}
              onChange={(e) => handleTitleChange(e.target.value)}
              placeholder="What needs to be done?"
              className="w-full border-0 border-b-[2.5px] border-outline bg-transparent px-0.5 py-2 text-xl font-extrabold outline-none placeholder:font-bold placeholder:text-text-muted"
            />

            <div className="flex flex-wrap items-start gap-x-5 gap-y-3">
              <div>
                <span className={LABEL}>Priority</span>
                <div className="flex flex-wrap gap-1.5" role="group" aria-label="Priority">
                  {PRIORITIES.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      aria-pressed={formData.priority === p.id}
                      onClick={() => setFormData({ ...formData, priority: p.id })}
                      className={`cursor-pointer rounded-full border-2 border-outline px-3.5 py-1 text-sm font-bold transition-transform hover:-translate-y-0.5 ${formData.priority === p.id ? "bg-highlight text-on-highlight" : "bg-surface text-foreground"}`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="min-w-[10rem] flex-1">
                <label className={LABEL} htmlFor="task-deadline"><Calendar className="mr-1 inline h-3.5 w-3.5" />Deadline</label>
                <div className="flex items-center gap-2">
                  <input id="task-deadline" type="date" value={formData.due_date} onChange={(e) => setFormData({ ...formData, due_date: e.target.value })} className={FIELD} />
                  {deadlineLoading && <Loader2 className="h-5 w-5 flex-shrink-0 animate-spin text-primary" />}
                  {deadlineSuggestion && !deadlineLoading && (
                    <button
                      type="button"
                      onClick={() => setFormData((prev) => ({ ...prev, due_date: deadlineSuggestion.suggested_date }))}
                      className="inline-flex flex-shrink-0 cursor-pointer items-center gap-1 rounded-full border-2 border-outline bg-[#FFD93D] px-2.5 py-1 text-xs font-extrabold text-[#111]"
                      title={`Suggested: ${deadlineSuggestion.suggested_text} (~${deadlineSuggestion.estimated_hours}h)`}
                    >
                      <Zap className="h-3 w-3" /> Auto-fill
                    </button>
                  )}
                </div>
                {deadlineSuggestion && !deadlineLoading && (
                  <p className="mt-1 text-xs text-text-muted">
                    <Clock className="mr-1 inline h-3 w-3" />~{deadlineSuggestion.estimated_hours}h ({deadlineSuggestion.complexity}) &rarr; {deadlineSuggestion.suggested_text}
                  </p>
                )}
              </div>
            </div>

            <div>
              <label className={LABEL} htmlFor="task-dept"><Flag className="mr-1 inline h-3.5 w-3.5" />Department</label>
              <div className="mb-2 flex flex-wrap gap-1.5">
                {quickDepartments.map((d) => (
                  <button
                    key={d}
                    type="button"
                    aria-pressed={formData.department === d}
                    onClick={() => handleDepartmentChange(formData.department === d ? "" : d)}
                    className={`cursor-pointer rounded-full border-2 border-outline px-3 py-0.5 text-[13px] font-bold transition-transform hover:-translate-y-0.5 ${formData.department === d ? "bg-highlight text-on-highlight" : "bg-surface text-foreground"}`}
                  >
                    {d}
                  </button>
                ))}
              </div>
              <input id="task-dept" type="text" value={formData.department} onChange={(e) => handleDepartmentChange(e.target.value)} placeholder="or type another department" list="dept-list" className={FIELD} />
              <datalist id="dept-list">
                {DEFAULT_DEPARTMENTS.map((d) => <option key={d} value={d} />)}
              </datalist>
            </div>

            <div>
              <PersonMultiSelect
                label="Assign to"
                valueIds={formData.assignee_id}
                valueNames={formData.assignee_name}
                members={members}
                filterDept={formData.department || null}
                onChange={(ids, names) => setFormData({ ...formData, assignee_id: ids, assignee_name: names })}
              />
              {formData.assignee_id.length === 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setFormData({ ...formData, assignee_id: [userEmail], assignee_name: ["Myself"] });
                  }}
                  className="mt-1.5 cursor-pointer text-xs font-extrabold text-accent"
                >
                  Assign to myself
                </button>
              )}
              {formData.assignee_id.length > 0 && (
                <p className="mt-1.5 flex items-start gap-1.5 text-[11px] text-text-muted">
                  <Info className="mt-0.5 h-3.5 w-3.5 flex-shrink-0" />
                  The assigned person will also see this task in their own To-Do list (Zoho To-Do or Google Tasks) once they connect Zoho or Google (Settings &rarr; Integrations).
                </p>
              )}
            </div>

            {Object.entries(workloadWarnings).map(([email, w]: [string, any]) => (
              w.is_overloaded ? (
                <div key={email} className="flex items-start gap-2 rounded-xl border-2 border-outline bg-amber-500/10 p-3 text-xs text-amber-400">
                  <AlertTriangle className="mt-0.5 h-4 w-4 flex-shrink-0" />
                  <span>{w.warning}</span>
                </div>
              ) : null
            ))}

            <button type="button" aria-expanded={showMore} onClick={() => setShowMore((v) => !v)} className="inline-flex cursor-pointer items-center gap-1.5 text-[13px] font-extrabold text-accent">
              <ChevronDown className={`h-3.5 w-3.5 transition-transform ${showMore ? "rotate-180" : ""}`} strokeWidth={3} />
              {showMore ? "Fewer details" : "More details: description, related goal"}
            </button>
            {showMore && (
              <div className="task-rise space-y-4">
                <div>
                  <label className={LABEL} htmlFor="task-desc">Description</label>
                  <textarea id="task-desc" value={formData.description} onChange={(e) => handleDescriptionChange(e.target.value)} placeholder="Describe the task details, acceptance criteria, etc..." rows={2} className={`${FIELD} resize-none`} />
                </div>
                <div>
                  <label className={LABEL} htmlFor="task-goal"><CheckSquare className="mr-1 inline h-3.5 w-3.5" />Related goal (optional)</label>
                  <select id="task-goal" value={formData.goal_id} onChange={(e) => setFormData({ ...formData, goal_id: e.target.value })} className={`${FIELD} cursor-pointer appearance-none`}>
                    <option value="">No goal linked</option>
                    {goals.filter((g) => g.status === "active").map((goal) => (
                      <option key={goal.id} value={goal.id}>{goal.title}</option>
                    ))}
                  </select>
                </div>
              </div>
            )}

            <div className="flex gap-3 pt-1">
              <button type="button" onClick={onClose} className="cursor-pointer rounded-full border-[2.5px] border-outline bg-surface px-5 py-2.5 text-sm font-bold transition-transform hover:-translate-y-px">Cancel</button>
              <button
                type="submit"
                disabled={submitting || loading || !formData.title.trim()}
                className="flex flex-1 cursor-pointer items-center justify-center gap-2 rounded-full border-[2.5px] border-outline bg-accent px-5 py-2.5 text-sm font-bold text-white shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:cursor-not-allowed disabled:opacity-50"
              >
                {submitting ? <><Loader2 className="h-4 w-4 animate-spin" /> Creating...</> : <><Sparkles className="h-4 w-4" /> Create task</>}
              </button>
            </div>
          </div>

          {suggestionsLoading && (
            <div className="flex w-full items-center justify-center border-t-2 border-outline p-4 md:w-72 md:border-l-2 md:border-t-0">
              <Loader2 className="h-5 w-5 animate-spin text-primary" />
            </div>
          )}
          {suggestions && !suggestionsLoading && suggestions.suggestions?.length > 0 && (
            <div className="max-h-[70vh] w-full overflow-y-auto border-t-2 border-outline p-4 md:w-72 md:border-l-2 md:border-t-0">
              <div className="mb-3 flex items-center gap-2">
                <Zap className="h-4 w-4 text-accent" />
                <h3 className="text-sm font-semibold">AI Suggestions</h3>
              </div>
              {suggestions.analysis && (
                <p className="mb-3 text-[10px] text-text-muted">
                  Category: {suggestions.analysis.work_category} &middot; Complexity: {suggestions.analysis.complexity_level}
                </p>
              )}
              <div className="space-y-2">
                {suggestions.suggestions.map((s: any, i: number) => (
                  <button
                    key={i}
                    type="button"
                    onClick={() => {
                      setFormData((prev) => ({
                        ...prev,
                        assignee_id: [s.email],
                        assignee_name: [members.find((m) => m.email === s.email)?.full_name || s.email],
                      }));
                    }}
                    className="w-full cursor-pointer rounded-xl border-2 border-outline bg-surface p-3 text-left transition-all hover:-translate-y-0.5 hover:bg-surface-light"
                  >
                    <div className="mb-1 flex items-center justify-between">
                      <span className="truncate text-sm font-medium">{members.find((m) => m.email === s.email)?.full_name || s.email}</span>
                      <span className="text-xs font-bold text-accent">{s.match_percent}%</span>
                    </div>
                    <div className="flex items-center gap-2 text-[10px] text-text-muted">
                      <span>{s.category}</span>
                      <span>&middot;</span>
                      <span>{s.level}</span>
                    </div>
                    <div className="mt-0.5 flex items-center gap-2 text-[10px] text-text-muted">
                      <span>{s.frequency_per_week.toFixed(1)}/wk</span>
                      <span>&middot;</span>
                      <span>~{s.avg_completion_hours.toFixed(1)}h avg</span>
                      {s.active_tasks > 0 && (
                        <>
                          <span>&middot;</span>
                          <span className="text-amber-400">{s.active_tasks} active</span>
                        </>
                      )}
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </form>
      </div>
    </div>
  );
}
