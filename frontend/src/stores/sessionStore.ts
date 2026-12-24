import { create } from "zustand";
import { persist } from "zustand/middleware";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

function getAuthHeaders(): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = localStorage.getItem("yesboss_id_token");
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return headers;
}

export interface BookingSlot {
  date?: string;
  start: string;
  end: string;
}

export interface BookingParams {
  attendee_emails?: string[];
  date?: string;
  date_start?: string;
  date_end?: string;
  duration_minutes?: number;
  title?: string;
  description?: string;
  preferred_time?: string;
  auto?: boolean;
  recurrence?: Record<string, any>;
  remind_before_minutes?: number;
  series_id?: string;
  /** further meetings asked for in the same request (same day, same people): [{preferred_time, duration_minutes}] */
  extra_slots?: { preferred_time: string; duration_minutes?: number }[];
  /** who is coming, for the card */
  attendee_details?: { name: string; email: string; display: string; found: boolean }[];
  available_slots?: BookingSlot[];
  booking_result?: Record<string, any>;
}

export interface DelegateAssignee {
  id: string;
  name: string;
  email?: string | null;
  role?: string | null;
  department?: string | null;
}

export interface DelegateParams {
  title: string;
  description?: string | null;
  assignee_id: string | string[];
  assignee_name: string | string[];
  assignee_email?: string | string[] | null;
  assignees?: DelegateAssignee[];
  priority: string;
  item_type: "task" | "goal" | "both";
  department?: string | null;
  /** the deadline the person said, else a suggested one (3 working days); YYYY-MM-DD */
  due_date?: string | null;
  due_is_default?: boolean;
}

export function delegateAssigneeLabel(params: DelegateParams): string {
  const names = Array.isArray(params.assignees) && params.assignees.length
    ? params.assignees.map((a) => a.name)
    : Array.isArray(params.assignee_name)
      ? params.assignee_name
      : params.assignee_name
        ? [params.assignee_name]
        : [];
  return names.filter(Boolean).join(", ");
}

export interface GeneratedSubTask {
  title: string;
  description?: string;
  priority: string;
}

/** One request found inside a message that held several (Let's Talk). */
export interface MultiRequestItem {
  id: string;
  kind: "task" | "meeting" | "other";
  text: string;
  title: string;
  description: string;
  priority: string;
  status: "ready" | "needs_answer";
  note: string;
  /** a task's deadline: the one stated in the message, else a suggested one (YYYY-MM-DD) */
  due_date?: string | null;
  due_is_default?: boolean;
  assignees: { id: string; name: string; email?: string | null; role?: string | null; department?: string | null }[];
  attendees: string[];
  meeting_title: string;
}

/** What happened to a request after the owner confirmed. */
export interface MultiRequestResult {
  /** "working" is saved before any task is created, so a reload in the middle never offers Confirm a second time */
  state: "working" | "done" | "failed" | "pick_time" | "waiting" | "skipped";
  message: string;
  /** for a meeting: the people it is with, as they were when the owner confirmed */
  attendees?: string[];
}

export interface SessionMessage {
  role: "user" | "assistant";
  content: string;
  /** a message that held several requests: the rows of the one confirmation card, and what happened to each */
  multi_requests?: MultiRequestItem[];
  multi_results?: Record<string, MultiRequestResult>;
  /** how many further requests did not fit on the card (the card says so) */
  multi_omitted?: number;
  question_data?: ClarifyingQuestion | null;
  is_question?: boolean;
  is_answer?: boolean;
  is_booking?: boolean;
  booking_params?: BookingParams;
  /** set on the message that confirms a booking: the booking card with this timestamp has been used */
  booked_card?: number;
  is_delegate?: boolean;
  delegate_params?: DelegateParams | null;
  generated_sub_tasks?: GeneratedSubTask[];
  is_loading?: boolean;
  is_streaming?: boolean;
  timestamp: number;
}

export interface ClarifyingQuestion {
  id: string;
  field_id: string;
  text: string;
  options: { value: string; label: string }[];
  allow_custom: boolean;
}

export interface ChatSession {
  id: string;
  title: string;
  organization_id: string;
  kind?: string;
  messages: SessionMessage[];
  context: Record<string, string>;
  created_at: string;
  updated_at: string;
}

interface SessionState {
  sessions: ChatSession[];
  activeSessionId: string | null;
  isLoading: boolean;

  fetchSessions: (orgId: string, kind?: "journal" | "assistant") => Promise<void>;
  createSession: (orgId: string, title?: string, kind?: "journal" | "assistant") => Promise<ChatSession>;
  deleteSession: (sessionId: string) => void;
  renameSession: (sessionId: string, title: string) => void;
  setActiveSession: (sessionId: string | null) => void;
  addMessage: (sessionId: string, message: SessionMessage) => Promise<void>;
  updateLastMessage: (sessionId: string, patch: Partial<SessionMessage>) => void;
  /** What happened to each row of a several-requests card (the message with this timestamp), kept after a reload.
   *  Resolves true only when the server stored it (always true for a chat that lives only in this browser). */
  setMessageResults: (sessionId: string, timestamp: number, results: Record<string, MultiRequestResult>) => Promise<boolean>;
  updateSessionContext: (sessionId: string, context: Record<string, string>) => void;
  getActiveSession: () => ChatSession | null;
}

const SESSIONS_KEY = "yesboss-assistant-sessions";

/**
 * A new chat is first made here under a temporary "local_" id and gets its real id when the server answers (a second or two).
 * Whatever started with the temporary id (a message, a reply still being written, a file) keeps working through this map.
 */
const idAliases = new Map<string, string>();
const realId = (id: string): string => {
  let cur = id;
  for (let i = 0; i < 3 && idAliases.has(cur); i += 1) cur = idAliases.get(cur) as string;
  return cur;
};

/** Chats made on this page. A chat list that arrives late from the server must never throw one of these away. */
const madeHere = new Set<string>();

/** The server's times have no time zone ("2026-12-23T10:00:00"), which the browser would read as local time. They are UTC. */
const timeOf = (value: string | undefined): number => {
  if (!value) return NaN;
  return Date.parse(/(?:Z|[+-]\d\d:?\d\d)$/.test(value) ? value : `${value}Z`);
};

export const useSessionStore = create<SessionState>()(
  persist(
    (set, get) => ({
      sessions: [],
      activeSessionId: null,
      isLoading: false,

      fetchSessions: async (orgId, kind) => {
        if (!orgId) return;
        set({ isLoading: true });
        try {
          const kindParam = kind ? `&kind=${kind}` : "";
          const requestedAt = Date.now();
          const res = await fetch(`${API_URL}/assistant/sessions?organization_id=${orgId}${kindParam}`, { headers: getAuthHeaders() });
          if (res.ok) {
            const data = await res.json();
            const mapped: ChatSession[] = (data.sessions || []).map((s: any) => ({
              id: s._id || s.id,
              title: s.title || "New Chat",
              organization_id: s.organization_id || orgId,
              kind: s.kind,
              messages: s.messages || [],
              context: s.context || {},
              created_at: s.created_at,
              updated_at: s.updated_at,
            }));
            // This answer can arrive after the person has already started chatting. It must not replace what they just did:
            // a chat made since the request went out, the chat that is open, and what it remembers (like the file just read).
            set((s) => {
              const here = new Map(s.sessions.map((x) => [x.id, x]));
              const onServer = new Set(mapped.map((m) => m.id));
              const merged = mapped.map((m) => {
                const mine = here.get(m.id);
                if (!mine) return m;
                return {
                  ...m,
                  context: { ...m.context, ...mine.context },
                  messages: mine.messages.length > m.messages.length ? mine.messages : m.messages,
                };
              });
              const newerHere = s.sessions.filter(
                (x) => !onServer.has(x.id) && (madeHere.has(x.id) || x.id.startsWith("local_") || timeOf(x.created_at) >= requestedAt - 1000),
              );
              const sessions = [...newerHere, ...merged];
              const currentStillValid = !!s.activeSessionId && sessions.some((x) => x.id === s.activeSessionId);
              return {
                sessions,
                activeSessionId: currentStillValid ? s.activeSessionId : (sessions[0]?.id ?? null),
              };
            });
          }
        } catch {
          // Use local sessions as fallback
        } finally {
          set({ isLoading: false });
        }
      },

      createSession: async (orgId, title, kind) => {
        const localId = `local_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const newSession: ChatSession = {
          id: localId,
          title: title || "New Chat",
          organization_id: orgId,
          kind,
          messages: [],
          context: {},
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
        madeHere.add(localId);
        set((s) => ({
          sessions: [newSession, ...s.sessions],
          activeSessionId: newSession.id,
        }));

        try {
          const res = await fetch(`${API_URL}/assistant/sessions`, {
            method: "POST",
            headers: getAuthHeaders(),
            body: JSON.stringify({ organization_id: orgId, title: title || "New Chat", kind }),
          });
          if (res.ok) {
            const serverSession = await res.json();
            const serverMapped: ChatSession = {
              id: serverSession._id || serverSession.id,
              title: serverSession.title || "New Chat",
              organization_id: orgId,
              kind: serverSession.kind,
              messages: serverSession.messages || [],
              context: serverSession.context || {},
              created_at: serverSession.created_at,
              updated_at: serverSession.updated_at,
            };
            idAliases.set(localId, serverMapped.id);
            madeHere.add(serverMapped.id);
            // The person may already have said something while the server was answering. That lives only here,
            // so it is kept on screen (not wiped by the empty server copy) and saved to the server below.
            let unsaved: SessionMessage[] = [];
            let unsavedContext: Record<string, string> = {};
            let merged = serverMapped;
            set((s) => {
              const mine = s.sessions.find((x) => x.id === localId);
              if (mine) {
                unsaved = mine.messages.slice(serverMapped.messages.length);
                unsavedContext = mine.context;
                merged = {
                  ...serverMapped,
                  messages: mine.messages.length > serverMapped.messages.length ? mine.messages : serverMapped.messages,
                  context: { ...serverMapped.context, ...mine.context },
                  title: mine.title !== (title || "New Chat") ? mine.title : serverMapped.title,
                };
              }
              return {
                sessions: s.sessions.map((sess) => (sess.id === localId ? merged : sess)),
                // only follow the chat if it is still the one open; the person may have opened another meanwhile
                activeSessionId: s.activeSessionId === localId ? merged.id : s.activeSessionId,
              };
            });
            for (const message of unsaved) {
              fetch(`${API_URL}/assistant/sessions/${merged.id}/messages`, { method: "POST", headers: getAuthHeaders(), body: JSON.stringify({ message }) }).catch(() => {});
            }
            if (Object.keys(unsavedContext).length > 0) {
              fetch(`${API_URL}/assistant/sessions/${merged.id}`, { method: "PUT", headers: getAuthHeaders(), body: JSON.stringify({ context: merged.context }) }).catch(() => {});
            }
            return merged;
          }
        } catch {
          // Use local session
        }
        return newSession;
      },

      deleteSession: async (rawId) => {
        const sessionId = realId(rawId);
        set((s) => ({
          sessions: s.sessions.filter((sess) => sess.id !== sessionId),
          activeSessionId: s.activeSessionId === sessionId ? null : s.activeSessionId,
        }));
        try {
          await fetch(`${API_URL}/assistant/sessions/${sessionId}`, { method: "DELETE", headers: getAuthHeaders() });
        } catch {
          // Local delete is enough
        }
      },

      renameSession: async (rawId, title) => {
        const sessionId = realId(rawId);
        set((s) => ({
          sessions: s.sessions.map((sess) =>
            sess.id === sessionId ? { ...sess, title, updated_at: new Date().toISOString() } : sess
          ),
        }));
        try {
          await fetch(`${API_URL}/assistant/sessions/${sessionId}`, {
            method: "PUT",
            headers: getAuthHeaders(),
            body: JSON.stringify({ title }),
          });
        } catch {
          // Local rename is enough
        }
      },

      setActiveSession: (sessionId) => {
        set({ activeSessionId: sessionId ? realId(sessionId) : null });
      },

      addMessage: async (rawId, message) => {
        const sessionId = realId(rawId);
        set((s) => ({
          sessions: s.sessions.map((sess) =>
            sess.id === sessionId
              ? {
                  ...sess,
                  messages: [...sess.messages, message],
                  updated_at: new Date().toISOString(),
                }
              : sess
          ),
        }));
        // Persist to backend
        if (!sessionId.startsWith("local_")) {
          try {
            await fetch(`${API_URL}/assistant/sessions/${sessionId}/messages`, {
              method: "POST",
              headers: getAuthHeaders(),
              body: JSON.stringify({ message }),
            });
          } catch {
            // Keep local message if persistence fails.
          }
        }
      },

      setMessageResults: async (rawId, timestamp, results) => {
        const sessionId = realId(rawId);
        set((s) => ({
          sessions: s.sessions.map((sess) =>
            sess.id !== sessionId
              ? sess
              : { ...sess, messages: sess.messages.map((m) => (m.timestamp === timestamp ? { ...m, multi_results: results } : m)) }
          ),
        }));
        if (sessionId.startsWith("local_")) return true;
        // saved on the server too, so that after a reload the card shows what happened instead of a Confirm button
        try {
          const res = await fetch(`${API_URL}/assistant/sessions/${sessionId}/multi-results`, {
            method: "PATCH",
            headers: getAuthHeaders(),
            body: JSON.stringify({ timestamp, results }),
          });
          if (!res.ok) return false;
          const body = await res.json().catch(() => ({}));
          return body.saved === true;
        } catch {
          return false;
        }
      },

      updateLastMessage: (rawId, patch) => {
        const sessionId = realId(rawId);
        set((s) => ({
          sessions: s.sessions.map((sess) => {
            if (sess.id !== sessionId) return sess;
            const msgs = [...sess.messages];
            if (msgs.length > 0) {
              msgs[msgs.length - 1] = { ...msgs[msgs.length - 1], ...patch };
            }
            return { ...sess, messages: msgs, updated_at: new Date().toISOString() };
          }),
        }));
        if (patch.content?.trim() && !sessionId.startsWith("local_")) {
          fetch(`${API_URL}/assistant/sessions/${sessionId}/messages/last`, {
            method: "PATCH",
            headers: getAuthHeaders(),
            body: JSON.stringify({ message: patch }),
          }).catch(() => {});
        }
      },

      updateSessionContext: (rawId, context) => {
        const sessionId = realId(rawId);
        set((s) => ({
          sessions: s.sessions.map((sess) =>
            sess.id === sessionId
              ? { ...sess, context: { ...sess.context, ...context }, updated_at: new Date().toISOString() }
              : sess
          ),
        }));
        if (!sessionId.startsWith("local_")) {
          fetch(`${API_URL}/assistant/sessions/${sessionId}`, {
            method: "PUT",
            headers: getAuthHeaders(),
            // the server replaces the whole context, so it gets the merged one (sending only the new keys erased the rest)
            body: JSON.stringify({ context: get().sessions.find((sess) => sess.id === sessionId)?.context ?? context }),
          }).catch(() => {});
        }
      },

      getActiveSession: () => {
        const { sessions, activeSessionId } = get();
        if (!activeSessionId) return null;
        return sessions.find((s) => s.id === activeSessionId) || null;
      },
    }),
    { name: SESSIONS_KEY }
  )
);
