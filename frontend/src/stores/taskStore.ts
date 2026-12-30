import { create } from "zustand";
import { getAuthHeaders } from "@/lib/utils";
import { useOrganizationStore } from "@/stores/organizationStore";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

const taskFetchInFlight = new Map<string, Promise<any>>();

export interface Task {
  id: string;
  _id?: string;
  title: string;
  description?: string;
  priority: string;
  status: string;
  goal_id?: string;
  assignee_id?: string[];
  assignee_email?: string;
  department?: string;
  due_date?: string;
  /** Oldest first. Only moves made after this was introduced are here. */
  due_date_history?: DeadlineMove[];
  dependencies: string[];
  /** The people this task is shared with (emails). */
  reviewers: string[];
  created_by?: string;
  /** "Only for me": an employee's own task. The owner and colleagues never see it, and it needs no approval. */
  personal?: boolean;
  created_at: string;
  updated_at: string;
  zoho_sync_status?: string;
  zoho_sync_error?: string;
  zoho_personal_task_id?: string;
  zoho_group_task_id?: string;
  google_sync_status?: string;
  google_sync_error?: string;
}

/** One move of a task's deadline. `from` / `to` are calendar days (YYYY-MM-DD); null means there was no date. */
export interface DeadlineMove {
  from: string | null;
  to: string | null;
  by_name?: string | null;
  by_email?: string | null;
  /** "yesboss" for a change made here, otherwise the to-do list the change was pulled in from */
  source?: "yesboss" | "google_tasks" | "zoho_tasks";
  /** UTC, without a trailing Z */
  at: string;
}

export interface TaskComment {
  id: string;
  task_id: string;
  content: string;
  user_id: string;
  user_email: string;
  created_at: string;
  /** "cliq" when the person wrote it as a reply in Cliq rather than in YesBoss */
  source?: string;
}

interface TaskState {
  tasks: Task[];
  currentTask: Task | null;
  comments: TaskComment[];
  loading: boolean;
  error: string | null;
  setTasks: (tasks: Task[]) => void;
  setCurrentTask: (task: Task | null) => void;
  setComments: (comments: TaskComment[]) => void;
  setLoading: (loading: boolean) => void;
  setError: (error: string | null) => void;
  updateTaskFromWs: (task: any) => void;
  addTaskFromWs: (task: any) => void;
  fetchTasks: (orgId: string, filters?: { goal_id?: string; assignee_id?: string; status?: string }) => Promise<void>;
  fetchTaskWithComments: (taskId: string) => Promise<void>;
  createTask: (data: { title: string; description?: string; priority?: string; goal_id?: string; assignee_id?: string[]; assignee_email?: string; department?: string; due_date?: string; organization_id: string; personal?: boolean }) => Promise<Task>;
  updateTask: (taskId: string, data: Partial<Task>) => Promise<void>;
  deleteTask: (taskId: string) => Promise<void>;
  completeTask: (taskId: string) => Promise<void>;
  approveTask: (taskId: string) => Promise<void>;
  fetchSuggestions: (orgId: string, title: string, description?: string, department?: string) => Promise<any>;
  fetchDeadlineSuggestion: (title: string, description?: string) => Promise<any>;
  fetchWorkloadCheck: (orgId: string, email: string) => Promise<any>;
  addComment: (taskId: string, content: string) => Promise<void>;
}

export const useTaskStore = create<TaskState>()(
  (set, get) => ({
      tasks: [],
      currentTask: null,
      comments: [],
      loading: false,
      error: null,

      setTasks: (tasks) => {
        const deduped = tasks.filter((t, i, a) => a.findIndex((x) => x.id === t.id) === i);
        set({ tasks: deduped });
      },
      setCurrentTask: (task) => set({ currentTask: task }),
      setComments: (comments) => set({ comments }),
      setLoading: (loading) => set({ loading }),
      setError: (error) => set({ error }),

      updateTaskFromWs: (task) => {
        const raw = task.assignee_id;
        const mapped = {
          ...task,
          id: task._id || task.id,
          assignee_id: Array.isArray(raw) ? raw : (raw ? [raw] : []),
        };
        set((state) => ({
          tasks: state.tasks.map((t) => (t.id === mapped.id ? mapped : t)),
          currentTask: state.currentTask?.id === mapped.id ? mapped : state.currentTask,
        }));
      },

      addTaskFromWs: (task) => {
        const raw = task.assignee_id;
        const mapped = {
          ...task,
          id: task._id || task.id,
          assignee_id: Array.isArray(raw) ? raw : (raw ? [raw] : []),
        };
        set((state) => {
          if (state.tasks.find((t) => t.id === mapped.id)) {
            return { tasks: state.tasks.map((t) => (t.id === mapped.id ? mapped : t)) };
          }
          return { tasks: [mapped, ...state.tasks] };
        });
      },

      fetchTasks: async (orgId, filters = {}) => {
        const params = new URLSearchParams({ organization_id: orgId });
        if (filters.goal_id) params.append("goal_id", filters.goal_id);
        if (filters.assignee_id) params.append("assignee_id", filters.assignee_id);
        if (filters.status) params.append("status", filters.status);
        const key = `/tasks?${params}`;
        const inflight = taskFetchInFlight.get(key);
        if (inflight) { try { await inflight; } catch {} return; }
        set({ loading: true, error: null });
        const p = (async () => {
          try {
            const response = await fetch(`${API_URL}/tasks?${params}`, {
              headers: { ...getAuthHeaders() },
            });
            if (!response.ok) throw new Error("Failed to fetch tasks");
            const result = await response.json();
            const tasks = (result.tasks || []).map((t: any) => {
              const raw = t.assignee_id;
              return {
                ...t,
                id: t._id || t.id,
                assignee_id: Array.isArray(raw) ? raw : (raw ? [raw] : []),
              };
            });
            const deduped = tasks.filter((t: any, i: number, a: any[]) => a.findIndex((x: any) => x.id === t.id) === i);
            set({ tasks: deduped, loading: false });
          } catch (error: any) {
            set({ error: error.message, loading: false });
          }
        })();
        taskFetchInFlight.set(key, p);
        try {
          await p;
        } finally {
          taskFetchInFlight.delete(key);
        }
      },

      fetchTaskWithComments: async (taskId) => {
        set({ loading: true, error: null });
        try {
          const response = await fetch(`${API_URL}/tasks/${taskId}`, {
            headers: { ...getAuthHeaders() },
          });
          if (!response.ok) throw new Error("Failed to fetch task");
          const result = await response.json();
          const rawTask = result.task;
          const task = {
            ...rawTask,
            id: rawTask._id || rawTask.id,
            assignee_id: Array.isArray(rawTask.assignee_id) ? rawTask.assignee_id : (rawTask.assignee_id ? [rawTask.assignee_id] : []),
          };
          const comments = (result.comments || []).map((c: any) => ({
            ...c,
            id: c._id || c.id,
          }));
          set({
            currentTask: task,
            comments,
            loading: false,
          });
        } catch (error: any) {
          set({ error: error.message, loading: false });
        }
      },

      createTask: async (data) => {
        set({ loading: true, error: null });
        try {
          const { organization_id, ...bodyData } = data;
          const params = organization_id ? `?organization_id=${organization_id}` : "";
          const response = await fetch(`${API_URL}/tasks${params}`, {
            method: "POST",
            headers: { ...getAuthHeaders() },
            body: JSON.stringify(bodyData),
          });
          if (!response.ok) throw new Error("Failed to create task");
          const result = await response.json();
          const raw = result.task.assignee_id;
          const task = {
            ...result.task,
            id: result.task._id || result.task.id,
            assignee_id: Array.isArray(raw) ? raw : (raw ? [raw] : []),
          };
          set((state) => ({
            tasks: [task, ...state.tasks],
            loading: false,
          }));
          return task;
        } catch (error: any) {
          set({ error: error.message, loading: false });
          throw error;
        }
      },

      updateTask: async (taskId, data) => {
        set({ loading: true, error: null });
        try {
          console.warn("[taskStore] updateTask SENDING", { taskId, data });
          const response = await fetch(`${API_URL}/tasks/${taskId}`, {
            method: "PUT",
            headers: { ...getAuthHeaders() },
            body: JSON.stringify(data),
          });
          if (!response.ok) {
            const errText = await response.text();
            console.error("[taskStore] updateTask API ERROR", response.status, errText);
            throw new Error(`Failed to update task: ${response.status} ${errText}`);
          }
          const result = await response.json();
          console.warn("[taskStore] updateTask API RESPONSE", { taskId, assignee_id: result.task?.assignee_id, assignee_name: result.task?.assignee_name });
          const raw = result.task.assignee_id;
          const rawName = result.task.assignee_name;
          const task = {
            ...result.task,
            id: result.task._id || result.task.id,
            assignee_id: Array.isArray(raw) ? raw : (raw ? [raw] : []),
            assignee_name: Array.isArray(rawName) ? rawName : (rawName ? [rawName] : []),
          };
          set((state) => ({
            tasks: state.tasks.map((t) => (t.id === taskId ? task : t)),
            currentTask: state.currentTask?.id === taskId ? task : state.currentTask,
            loading: false,
          }));
        } catch (error: any) {
          console.error("[taskStore] updateTask FAILED", error);
          set({ error: error.message, loading: false });
          throw error;
        }
      },

      deleteTask: async (taskId) => {
        set({ loading: true, error: null });
        try {
          const response = await fetch(`${API_URL}/tasks/${taskId}`, {
            method: "DELETE",
            headers: { ...getAuthHeaders() },
          });
          if (!response.ok) throw new Error("Failed to delete task");
          set((state) => ({
            tasks: state.tasks.filter((t) => t.id !== taskId),
            loading: false,
          }));
        } catch (error: any) {
          set({ error: error.message, loading: false });
          throw error;
        }
      },

      completeTask: async (taskId) => {
        try {
          const response = await fetch(`${API_URL}/tasks/${taskId}/complete`, {
            method: "POST",
            headers: { ...getAuthHeaders() },
          });
          if (!response.ok) {
            const errBody = await response.json().catch(() => ({}));
            throw new Error(errBody.detail || "Failed to complete task");
          }
          const result = await response.json();
          const raw = result.task.assignee_id;
          const task = {
            ...result.task,
            // the API answers with _id only: keep `id`, or the next action on this task (Approve) posts to /tasks/undefined/...
            id: result.task._id || result.task.id,
            assignee_id: Array.isArray(raw) ? raw : (raw ? [raw] : []),
          };
          set((state) => ({
            tasks: state.tasks.map((t) => (t.id === taskId ? task : t)),
            currentTask: state.currentTask?.id === taskId ? task : state.currentTask,
          }));
        } catch (error: any) {
          set({ error: error.message });
          throw error;
        }
      },

      approveTask: async (taskId) => {
        try {
          const response = await fetch(`${API_URL}/tasks/${taskId}/approve`, {
            method: "POST",
            headers: { ...getAuthHeaders() },
          });
          if (!response.ok) {
            const errBody = await response.json().catch(() => ({}));
            throw new Error(errBody.detail || "Failed to approve task");
          }
          const result = await response.json();
          const raw = result.task.assignee_id;
          const task = {
            ...result.task,
            id: result.task._id || result.task.id,
            assignee_id: Array.isArray(raw) ? raw : (raw ? [raw] : []),
          };
          set((state) => ({
            tasks: state.tasks.map((t) => (t.id === taskId ? task : t)),
            currentTask: state.currentTask?.id === taskId ? task : state.currentTask,
          }));
        } catch (error: any) {
          set({ error: error.message });
          throw error;
        }
      },

      fetchSuggestions: async (orgId: string, title: string, description?: string, department?: string) => {
        try {
          const params = new URLSearchParams({
            title,
            organization_id: orgId,
          });
          if (description) params.append("description", description);
          if (department) params.append("department", department);
          const response = await fetch(`${API_URL}/smart/suggest-assignees?${params}`, {
            headers: { ...getAuthHeaders() },
          });
          if (!response.ok) return null;
          return await response.json();
        } catch { return null; }
      },

      fetchDeadlineSuggestion: async (title: string, description?: string) => {
        try {
          const response = await fetch(`${API_URL}/smart/suggest-deadline`, {
            method: "POST",
            headers: { "Content-Type": "application/json", ...getAuthHeaders() },
            body: JSON.stringify({ title, description: description || "" }),
          });
          if (!response.ok) return null;
          return await response.json();
        } catch { return null; }
      },

      fetchWorkloadCheck: async (orgId: string, email: string) => {
        try {
          const response = await fetch(`${API_URL}/smart/check-workload/${orgId}/${email}`, {
            headers: { ...getAuthHeaders() },
          });
          if (!response.ok) return null;
          return await response.json();
        } catch { return null; }
      },

      addComment: async (taskId, content) => {
        try {
          const response = await fetch(`${API_URL}/tasks/${taskId}/comments`, {
            method: "POST",
            headers: { ...getAuthHeaders() },
            body: JSON.stringify({ content }),
          });
          if (!response.ok) throw new Error("Failed to add comment");
          const result = await response.json();
          // the API answers with _id only; a comment without `id` has no list key and cannot be told apart
          const comment = { ...result.comment, id: result.comment._id || result.comment.id };
          set((state) => ({
            comments: [...state.comments, comment],
          }));
        } catch (error: any) {
          set({ error: error.message });
          throw error;
        }
      },
    })
  );

let lastOrgId: string | undefined;
useOrganizationStore.subscribe((state) => {
  const orgId = state.organization?.id;
  if (orgId !== lastOrgId) {
    lastOrgId = orgId;
    if (orgId) useTaskStore.setState({ tasks: [], currentTask: null, comments: [] });
  }
});