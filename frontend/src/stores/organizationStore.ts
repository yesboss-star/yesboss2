import { create } from "zustand";
import { getAuthHeaders } from "@/lib/utils";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

interface Organization {
  id: string;
  name: string;
  domain: string;
  website_url?: string;
  industry: string;
  industries?: string[];
  size: string;
  micro_vertical?: string;
  micro_verticals?: string[];
  logo?: string;
  createdAt: string;
  owner_id?: string;
  co_owners?: string[];
  ownerRank?: number;
  social_links?: Record<string, string>;
}

interface SocialLinks {
  linkedin?: string;
  twitter?: string;
  instagram?: string;
  facebook?: string;
  youtube?: string;
  [key: string]: string | undefined;
}

interface OrganizationState {
  organization: Organization | null;
  organizations: Organization[];
  loading: boolean;
  error: string | null;
  socialLinks: SocialLinks;
  avatarUrl?: string;
  avatarStyle: string;
  setOrganization: (org: Organization) => void;
  setOrganizations: (orgs: Organization[]) => void;
  updateOrganization: (updates: Partial<Organization>) => void;
  clearOrganization: () => void;
  setLoading: (loading: boolean) => void;
  setError: (error: string | null) => void;
  setSocialLinks: (links: SocialLinks) => void;
  setAvatarUrl: (url: string | undefined) => void;
  setAvatarStyle: (style: string) => void;
  createOrganization: (data: { name: string; domain: string; industry: string; industries?: string[]; size: string; micro_vertical?: string; micro_verticals?: string[]; website_url?: string; confirm_distinct?: boolean }) => Promise<Organization>;
  updateSocialLinks: (orgId: string, links: SocialLinks) => Promise<void>;
  detectSocialPresence: (domain: string, company_name?: string) => Promise<SocialLinks>;
  fetchOrganizationByEmail: (email: string) => Promise<Organization | null>;
}

export const useOrganizationStore = create<OrganizationState>()(
  (set, get) => ({
      organization: null,
      organizations: [],
      loading: false,
      error: null,
      socialLinks: {},
      avatarUrl: undefined,
      avatarStyle: "lorelei",

      setOrganization: (org) => set({ organization: org, error: null }),
      setOrganizations: (orgs) => set({ organizations: orgs }),
      updateOrganization: (updates) =>
        set((state) => ({
          organization: state.organization
            ? { ...state.organization, ...updates }
            : null,
        })),
      clearOrganization: () => set({ organization: null }),
      setLoading: (loading) => set({ loading }),
      setError: (error) => set({ error }),
      setSocialLinks: (links) => set({ socialLinks: links }),
      setAvatarUrl: (url) => set({ avatarUrl: url }),
      setAvatarStyle: (style) => set({ avatarStyle: style }),

      createOrganization: async (data) => {
        set({ loading: true, error: null });
        try {
          const storedUser = localStorage.getItem("yesboss_user");
          const user = storedUser ? JSON.parse(storedUser) : {};
          
          const token = localStorage.getItem("yesboss_id_token");
          const response = await fetch(`${API_URL}/organizations`, {
            method: "POST",
            headers: { 
              "Content-Type": "application/json",
              ...(token ? { "Authorization": `Bearer ${token}` } : {}),
            },
            body: JSON.stringify({ ...data, owner_id: user?.uid }),
          });
          
          if (!response.ok) {
            const errorText = await response.text();
            const failure: Error & { status?: number; detail?: unknown } = new Error(errorText || "Failed to create organization");
            // keep what the server said, so the page can tell "this name is taken" apart from other failures
            failure.status = response.status;
            try { failure.detail = JSON.parse(errorText)?.detail; } catch { /* plain text error */ }
            throw failure;
          }

          const result = await response.json();
          const orgId = result?.organization?._id || result?.organization?.id || result?.id;
          const orgData = result?.organization || result;
          const coOwners = orgData.co_owners || [];
          const org = {
            id: orgId,
            name: orgData.name || data.name,
            domain: orgData.domain || data.domain,
            industry: orgData.industry || data.industry,
            size: orgData.size || data.size,
            website_url: orgData.website_url || data.website_url,
            createdAt: orgData.created_at || new Date().toISOString(),
            owner_id: orgData.owner_id,
            co_owners: coOwners,
            ownerRank: orgData.owner_id === (JSON.parse(localStorage.getItem("yesboss_user") || "{}").uid) ? 1 : undefined,
          };
          set({ organization: org, loading: false });
          return org;
        } catch (error: any) {
          set({ error: error.message, loading: false });
          throw error;
        }
      },

      updateSocialLinks: async (orgId, links) => {
        set({ loading: true, error: null });
        try {
          await fetch(`${API_URL}/organizations/${orgId}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ social_links: links }),
          });
          set({ socialLinks: links, loading: false });
        } catch (error: any) {
          set({ error: error.message, loading: false });
          throw error;
        }
      },

      detectSocialPresence: async (domain, company_name = "") => {
        set({ loading: true, error: null });
        try {
          const response = await fetch(`${API_URL}/social/detect`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ domain, company_name }),
          });
          if (!response.ok) throw new Error("Failed to detect social presence");
          const result = await response.json();

          const links: SocialLinks = {};
          if (Array.isArray(result.social_links)) {
            result.social_links.forEach((item: any) => {
              if (item.url) {
                links[item.platform] = item.url;
              }
            });
          } else if (result.social_links) {
            Object.assign(links, result.social_links);
          }

          set({ socialLinks: links, loading: false });
          return links;
        } catch (error: any) {
          set({ error: error.message, loading: false });
          return {};
        }
      },

      fetchOrganizationByEmail: async (email: string) => {
        set({ loading: true, error: null });
        try {
          let orgData: any = null;

          // Prefer the authenticated user's own org (owner_id / co_owners match).
          // Domain-based lookup below fails when the user's email domain differs from
          // the org domain (e.g. a gmail owner of a company with its own domain).
          try {
            const meResponse = await fetch(`${API_URL}/organizations/me`, {
              headers: getAuthHeaders(),
            });
            if (meResponse.ok) {
              const me = await meResponse.json();
              if (me.organization) orgData = me.organization;
            }
          } catch {}

          // Fall back to domain-based lookup for employees / non-owners.
          if (!orgData && email) {
            const domain = email.split("@")[1];
            const response = await fetch(`${API_URL}/organizations/by-domain/${domain}`);
            if (response.ok) {
              const result = await response.json();
              if (result.organization) orgData = result.organization;
            }
          }

          if (orgData) {
            const org = {
              id: orgData._id,
              ...orgData,
              createdAt: orgData.created_at,
            };
            set({ organization: org, loading: false });
            return org;
          }
          set({ loading: false });
          return null;
        } catch (error: any) {
          set({ error: error.message, loading: false });
          return null;
        }
      },
    })
  );
