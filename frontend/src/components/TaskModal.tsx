"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { useTaskStore } from "@/stores/taskStore";
import { useGoalStore } from "@/stores/goalStore";
import { useOrgChartStore } from "@/stores/orgChartStore";
import { useOrganizationStore } from "@/stores/organizationStore";
import { useAuth } from "@/contexts/AuthContext";
import { Loader2, Sparkles, Calendar, Flag, CheckSquare, ChevronDown, Clock, AlertTriangle, Zap, Info } from "lucide-react";
import { useFormDraft } from "@/hooks/useFormDraft";
import { DepartmentSelect, FIELD, Field, ModalShell, DraftNotice, PRIMARY_BUTTON, PersonMultiSelect, SECONDARY_BUTTON, Segmented, VisibilityChoice, departmentOptions } from "@/components/tasks/FormKit";

const LABEL = "mb-1.5 flex items-center gap-1.5 text-[13px] font-bold text-text-muted";
const PRIORITIES = [
  { id: "low", label: "Low" },
  { id: "medium", label: "Medium" },
  { id: "high", label: "High" },
  { id: "urgent", label: "Urgent" },
];
const DEFAULT_DEPARTMENTS = ["Engineering", "Marketing", "Sales", "Operations", "Finance", "Human Resources", "Product", "Design", "Customer Support", "R&D", "Supply Chain", "Legal"];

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
  const { user, role } = useAuth();
  const isOwner = role === "owner";
  // An employee decides who sees the task: only them (the starting choice) or the owner as well.
  const [shareWithOwner, setShareWithOwner] = useState(false);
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

  // What is typed here is kept for 5 minutes, so closing the window by accident or refreshing does not lose it.
  const blankForm = () => ({
    title: "", description: "", priority: "medium", due_date: "", department: "", goal_id: goalId || "",
    assignee_id: [] as string[], assignee_name: [] as string[],
  });
  const draft = useFormDraft({
    kind: "task",
    isOpen,
    value: { form: formData, shareWithOwner, showMore },
    skipRestore: !!initial?.title, // opened with an idea already in it: that text wins
    worthKeeping: (v) => !!(v.form.title.trim() || v.form.description.trim() || v.form.due_date || v.form.department || v.form.assignee_id.length),
    onRestore: (saved) => {
      setFormData({ ...blankForm(), ...saved.form, goal_id: goalId || saved.form.goal_id });
      setShareWithOwner(!!saved.shareWithOwner);
      setShowMore(!!saved.showMore || !!goalId);
      if ((saved.form.title || "").length >= 3) {
        setDeadlineLoading(true);
        fetchDeadlineDebounced(saved.form.title, saved.form.description || "");
      }
    },
    onBlank: () => {
      setFormData(blankForm());
      setShareWithOwner(false);
      setShowMore(!!goalId);
      setSuggestions(null);
      setDeadlineSuggestion(null);
    },
  });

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

  // A task under a goal follows that goal: a personal goal's tasks are personal, a shared goal's tasks are shared.
  // With no goal picked, an employee's choice decides. The owner's tasks are always shared.
  const pickedGoal = formData.goal_id ? goals.find((g) => g.id === formData.goal_id) : undefined;
  const personal = !isOwner && (pickedGoal ? !!pickedGoal.personal : !shareWithOwner);
  const choosable = !isOwner && !pickedGoal;
  const goalOptions = goals.filter((g) => g.status === "active" && (isOwner || !!g.personal === personal || g.id === formData.goal_id));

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
        // a personal task is the person's own: nobody else is assigned
        assignee_id: !personal && formData.assignee_id.length > 0 ? formData.assignee_id : undefined,
        assignee_email: (!personal && formData.assignee_id[0]) || undefined,
        organization_id: organization.id,
        personal: personal || undefined,
      });

      setFormData({
        title: "", description: "", priority: "medium", due_date: "",
        department: "", goal_id: "", assignee_id: [], assignee_name: [],
      });
      setShareWithOwner(false);
      setSuggestions(null);
      setDeadlineSuggestion(null);
      setWorkloadWarnings({});
      draft.discard();
      onCreated?.();
      onClose();
    } catch (err: any) {
      setError(err.message || "Failed to create task");
    } finally {
      setSubmitting(false);
    }
  };

  const userEmail = (user as any)?.email || "";
  const deptOptions = departmentOptions(members, DEFAULT_DEPARTMENTS);
  // who-should-do-it suggestions are for tasks that go to somebody; a personal task is the person's own
  const hasSuggestions = !personal && (suggestionsLoading || (suggestions && suggestions.suggestions?.length > 0));

  return (
    <ModalShell
      title="New task"
      onClose={onClose}
      onBack={onBack}
      onSubmit={handleSubmit}
      wide={!!hasSuggestions}
      footer={
        <>
          <button type="button" onClick={onClose} className={SECONDARY_BUTTON}>Cancel</button>
          <button type="submit" disabled={submitting || loading || !formData.title.trim()} className={PRIMARY_BUTTON}>
            {submitting ? <><Loader2 className="h-4 w-4 animate-spin" /> Creating...</> : <><Sparkles className="h-4 w-4" /> Create task</>}
          </button>
        </>
      }
      aside={
        <>
          {!personal && suggestionsLoading && (
            <div className="flex w-full items-center justify-center border-t-2 border-outline p-4 md:w-72 md:flex-shrink-0 md:border-l-2 md:border-t-0">
              <Loader2 className="h-5 w-5 animate-spin text-primary" />
            </div>
          )}
          {!personal && suggestions && !suggestionsLoading && suggestions.suggestions?.length > 0 && (
            <div className="w-full border-t-2 border-outline p-4 md:w-72 md:flex-shrink-0 md:overflow-y-auto md:border-l-2 md:border-t-0">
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
        </>
      }
    >
      {error && <div className="rounded-xl border-2 border-outline bg-rose-500/10 p-3 text-sm text-rose-400">{error}</div>}
      {draft.restored && <DraftNotice onStartFresh={draft.startFresh} />}

      <input
        type="text"
        autoFocus
        aria-label="Task title"
        value={formData.title}
        onChange={(e) => handleTitleChange(e.target.value)}
        placeholder="What needs to be done?"
        className="w-full border-0 border-b-[2.5px] border-outline bg-transparent px-0.5 py-2 text-xl font-extrabold outline-none placeholder:font-bold placeholder:text-text-muted"
      />

      {choosable && <VisibilityChoice shared={shareWithOwner} onChange={setShareWithOwner} what="task" />}
      {!isOwner && pickedGoal && (
        <p className="-mt-2 text-xs text-text-muted">
          {personal ? "This task is only for you, like its goal." : "This task is shared with the owner, like its goal."}
        </p>
      )}

      <Field label="Priority">
        <Segmented label="Priority" value={formData.priority} onChange={(id) => setFormData({ ...formData, priority: id })} options={PRIORITIES} />
      </Field>

      <Field label="Deadline" icon={Calendar} htmlFor="task-deadline">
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
      </Field>

      {!personal && (
      <Field label="Department" icon={Flag} htmlFor="task-dept">
        <DepartmentSelect id="task-dept" value={formData.department} options={deptOptions} onChange={handleDepartmentChange} />
      </Field>
      )}

      {!personal && (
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
      )}


            {!personal && Object.entries(workloadWarnings).map(([email, w]: [string, any]) => (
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
                    {goalOptions.map((goal) => (
                      <option key={goal.id} value={goal.id}>{goal.title}</option>
                    ))}
                  </select>
                </div>
              </div>
            )}
    </ModalShell>
  );
}
