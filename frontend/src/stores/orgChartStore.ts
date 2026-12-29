import { create } from "zustand";
import { getAuthHeaders } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

const memberFetchInFlight = new Map<string, Promise<any>>();

export interface OrgMember {
  id: string;
  email: string;
  full_name: string;
  role: string;
  department: string;
  /** everything the person works in, main one first (the signup lets a person pick several) */
  departments?: string[];
  manager_email?: string;
  title?: string;
  /** "primary" for the primary owner, "co" for a co-owner, null for everyone else */
  owner?: "primary" | "co" | null;
  /** false until the person has signed up; an owner cannot be made from someone without an account */
  has_account?: boolean;
  /** an owner who has an account but no row on the org chart list (shown on the chart, nothing to edit or remove) */
  virtual?: boolean;
  /** has no manager set (or the manager left the chart), so the chart shows them under the primary owner */
  unplaced?: boolean;
  children?: OrgMember[];
}

/** What the signed-in person may do on the org chart, as the server decides it. */
export interface OrgViewer {
  is_owner: boolean;
  is_primary: boolean;
}

/** The server's own words ("Only the primary owner can remove another owner.") beat a generic failure message. */
async function failureOf(response: Response, fallback: string): Promise<Error> {
  try {
    const body = await response.json();
    if (typeof body?.detail === "string" && body.detail) return new Error(body.detail);
  } catch {
    // no readable body
  }
  return new Error(fallback);
}

/** What happened to each address when the owner invited people by email. */
export interface InviteResult {
  results: { email: string; status: "sent" | "failed" | "invalid" | "is_you" | "already_has_account" | "not_configured" }[];
  email_configured: boolean;
}

export interface MemberIntegrationStatus {
  email: string;
  full_name: string;
  integrated: boolean;
  provider?: string | null;
  connected_at?: string | null;
}

interface OrgChartState {
  tree: OrgMember[];
  members: OrgMember[];
  viewer: OrgViewer;
  loading: boolean;
  error: string | null;
  memberStatus: MemberIntegrationStatus[];
  statusLoading: boolean;
  provider: string | null;
  setTree: (tree: OrgMember[]) => void;
  setMembers: (members: OrgMember[]) => void;
  setLoading: (loading: boolean) => void;
  setError: (error: string | null) => void;
  fetchOrgTree: (orgId?: string) => Promise<void>;
  fetchOrgMembers: (orgId?: string) => Promise<void>;
  fetchMemberStatus: (orgId?: string) => Promise<void>;
  sendReminder: (emails: string[], orgId?: string) => Promise<{ sent: number }>;
  uploadFile: (file: File, orgId?: string, sendInvites?: boolean) => Promise<{ inserted: number; errors: string[]; invites_queued?: number }>;
  addMember: (data: { email: string; full_name: string; role: string; department: string; manager_email?: string; title?: string; send_invite?: boolean }, orgId?: string) => Promise<void>;
  inviteByEmail: (people: { email: string; name?: string }[], orgId?: string, message?: string) => Promise<InviteResult>;
  updateMember: (memberId: string, data: Partial<OrgMember>, orgId?: string) => Promise<void>;
  deleteMember: (memberId: string, orgId?: string) => Promise<void>;
  /** Any owner can make a co-owner. They get the owner view. */
  makeOwner: (memberId: string, orgId?: string) => Promise<void>;
  /** Only the primary owner can take owner access away. */
  makeEmployee: (memberId: string, orgId?: string) => Promise<void>;
}

export const useOrgChartStore = create<OrgChartState>()(
  (set, get) => ({
    tree: [],
    members: [],
    viewer: { is_owner: false, is_primary: false },
    loading: false,
    error: null,
    memberStatus: [],
    statusLoading: false,
    provider: null,

    setTree: (tree) => set({ tree }),
    setMembers: (members) => set({ members }),
    setLoading: (loading) => set({ loading }),
    setError: (error) => set({ error }),

    fetchOrgTree: async (orgId?: string) => {
      set({ loading: true, error: null });
      try {
        const params = orgId ? `?organization_id=${orgId}` : "";
        const response = await fetch(`${API_URL}/org-chart/tree${params}`, { headers: getAuthHeaders() });
        if (!response.ok) throw new Error("Failed to fetch org tree");
        const result = await response.json();
        const normalize = (m: any) => ({ ...m, id: m.id || m._id });
        set({
          tree: (result.tree || []).map(normalize),
          members: (result.members || []).map(normalize),
          viewer: result.viewer || { is_owner: false, is_primary: false },
          loading: false,
        });
      } catch (error: any) {
        set({ error: error.message, loading: false });
      }
    },

    fetchOrgMembers: async (orgId?: string) => {
      const params = orgId ? `?organization_id=${orgId}` : "";
      const key = `/org-chart/members${params}`;
      const inflight = memberFetchInFlight.get(key);
      if (inflight) { try { await inflight; } catch {} return; }
      set({ loading: true, error: null });
      const p = (async () => {
        try {
          const response = await fetch(`${API_URL}/org-chart/members${params}`, { headers: getAuthHeaders() });
          if (!response.ok) throw new Error("Failed to fetch members");
          const result = await response.json();
          set({ members: (result.members || []).map((m: any) => ({ ...m, id: m.id || m._id })), loading: false });
        } catch (error: any) {
          set({ error: error.message, loading: false });
        }
      })();
      memberFetchInFlight.set(key, p);
      try {
        await p;
      } finally {
        memberFetchInFlight.delete(key);
      }
    },

    inviteByEmail: async (people, orgId?: string, message?: string) => {
      const response = await fetch(`${API_URL}/org-chart/invite${orgId ? `?organization_id=${orgId}` : ""}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
        body: JSON.stringify({ people, message: message || undefined }),
      });
      if (!response.ok) throw new Error(response.status === 403 ? "Only the owner can invite people." : "Could not send the invites.");
      const result = (await response.json()) as InviteResult;
      // they are on the org chart now, so refresh the list the chat and the org chart page read from
      await get().fetchOrgMembers(orgId);
      return result;
    },

    uploadFile: async (file, orgId?: string, sendInvites?: boolean) => {
      set({ loading: true, error: null });
      try {
        const formData = new FormData();
        formData.append("file", file);
        if (orgId) formData.append("organization_id", orgId);
        if (sendInvites) formData.append("send_invites", "true");
        const { "Content-Type": _ct, ...authHeaders } = getAuthHeaders();
        const response = await fetch(`${API_URL}/org-chart/upload`, {
          method: "POST",
          headers: authHeaders,
          body: formData,
        });
        if (!response.ok) throw new Error("Failed to upload file");
        const result = await response.json();
        await get().fetchOrgTree(orgId);
        set({ loading: false });
        return result;
      } catch (error: any) {
        set({ error: error.message, loading: false });
        throw error;
      }
    },

    addMember: async (data, orgId?: string) => {
      set({ loading: true, error: null });
      try {
        const response = await fetch(`${API_URL}/org-chart/members${orgId ? `?organization_id=${orgId}` : ""}`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...getAuthHeaders() },
          body: JSON.stringify(data),
        });
        if (!response.ok) throw new Error("Failed to add member");
        await get().fetchOrgTree(orgId);
        set({ loading: false });
      } catch (error: any) {
        set({ error: error.message, loading: false });
        throw error;
      }
    },

    updateMember: async (memberId, data, orgId?: string) => {
      set({ loading: true, error: null });
      try {
        const response = await fetch(`${API_URL}/org-chart/members/${memberId}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json", ...getAuthHeaders() },
          body: JSON.stringify(data),
        });
        if (!response.ok) throw new Error("Failed to update member");
        await get().fetchOrgTree(orgId);
        set({ loading: false });
      } catch (error: any) {
        set({ error: error.message, loading: false });
        throw error;
      }
    },

    deleteMember: async (memberId, orgId?: string) => {
      set({ loading: true, error: null });
      try {
        const response = await fetch(`${API_URL}/org-chart/members/${memberId}`, {
          method: "DELETE",
          headers: getAuthHeaders(),
        });
        if (!response.ok) throw await failureOf(response, "Failed to delete member");
        await get().fetchOrgTree(orgId);
        set({ loading: false });
      } catch (error: any) {
        set({ error: error.message, loading: false });
        throw error;
      }
    },

    makeOwner: async (memberId, orgId?: string) => {
      const response = await fetch(`${API_URL}/org-chart/members/${memberId}/make-owner`, { method: "POST", headers: getAuthHeaders() });
      if (!response.ok) throw await failureOf(response, "Could not make this person an owner.");
      await get().fetchOrgTree(orgId); // the chart always reads back from the database
    },

    makeEmployee: async (memberId, orgId?: string) => {
      const response = await fetch(`${API_URL}/org-chart/members/${memberId}/make-employee`, { method: "POST", headers: getAuthHeaders() });
      if (!response.ok) throw await failureOf(response, "Could not take owner access away.");
      await get().fetchOrgTree(orgId);
    },

    fetchMemberStatus: async (orgId?: string) => {
      set({ statusLoading: true });
      try {
        const params = orgId ? `?organization_id=${orgId}` : "";
        const res = await fetch(`${API_URL}/org-chart/members/status${params}`, { headers: getAuthHeaders() });
        if (!res.ok) throw new Error("Failed to fetch status");
        const data = await res.json();
        set({ memberStatus: data.members || [], provider: data.provider || null, statusLoading: false });
      } catch {
        set({ statusLoading: false });
      }
    },

    sendReminder: async (emails, orgId?: string) => {
      const res = await fetch(`${API_URL}/org-chart/members/remind`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
        body: JSON.stringify({ organization_id: orgId, emails }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || "Failed to send reminder");
      }
      return await res.json();
    },
  })
);
