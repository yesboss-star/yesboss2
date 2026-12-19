/**
 * Attach the Firebase ID token to every request that goes to our own API.
 *
 * The backend now rejects unauthenticated calls to tenant data routes, but ~40 call sites
 * across stores and components built their headers by hand and several sent none at all.
 * Wrapping fetch once means no call site can forget the header again. The token is only ever
 * sent to our API origin, never to third-party URLs, and an explicit Authorization header
 * set by the caller is left untouched.
 *
 * A token lives about an hour and the copy kept in localStorage can go stale (a tab left in the
 * background, a laptop asleep). When the API answers 401 for a request that carried that copy, the
 * token is refreshed once and the request is sent again, so the person never sees a failed call
 * just because the page was idle.
 */
import { refreshAuthToken } from "./utils";

const TOKEN_KEY = "yesboss_id_token";

function apiBase(): string {
  return (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");
}

function isOwnApi(url: string): boolean {
  try {
    const resolved = new URL(url, window.location.origin);
    const base = apiBase();
    if (base && resolved.href.startsWith(base + "/")) return true;
    return resolved.origin === window.location.origin && resolved.pathname.startsWith("/api/v1/");
  } catch {
    return false;
  }
}

let refreshing: Promise<string | null> | null = null;
/** One refresh at a time: a page that fires ten calls together asks Firebase once. */
function refreshOnce(): Promise<string | null> {
  if (!refreshing) refreshing = refreshAuthToken().finally(() => { refreshing = null; });
  return refreshing;
}

export function installAuthFetch(): void {
  if (typeof window === "undefined") return;
  const w = window as typeof window & { __yesbossAuthFetch?: boolean };
  if (w.__yesbossAuthFetch) return;
  w.__yesbossAuthFetch = true;

  const originalFetch = window.fetch.bind(window);

  /** The same request with `token` as its bearer token (replacing the one it carried, if any). */
  const withToken = (input: RequestInfo | URL, init: RequestInit | undefined, token: string): Promise<Response> => {
    const headers = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined));
    headers.set("Authorization", `Bearer ${token}`);
    if (input instanceof Request && !init?.headers) {
      return originalFetch(new Request(input, { headers }));
    }
    return originalFetch(input, { ...init, headers });
  };

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    // Decide whether this is a call we sign. Only this part may fail quietly: a request that went out and failed
    // (offline, aborted) must never be sent a second time.
    let stored: string | null = null;
    let spare: Request | null = null;
    try {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (isOwnApi(url)) {
        const token = localStorage.getItem(TOKEN_KEY);
        if (token) {
          const carried = new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined)).get("Authorization");
          // our token goes on, or the caller sent that very token themselves; any other Authorization is left alone
          if (!carried || carried === `Bearer ${token}`) {
            stored = token;
            if (input instanceof Request) spare = input.clone();
          }
        }
      }
    } catch {
      stored = null;
    }
    if (!stored) return originalFetch(input, init);

    const res = await withToken(input, init, stored);
    if (res.status !== 401) return res;
    const fresh = await refreshOnce();
    if (!fresh || fresh === stored) return res;
    return withToken(spare ?? input, init, fresh);
  };
}
