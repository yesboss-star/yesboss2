"use client";

import { useSyncExternalStore } from "react";

/** How a person's name is shown on screen.
 *  Order: the name on the sign-in account, then the name saved with the profile (what they typed at sign-up),
 *  and only if neither exists, a tidy guess from the email ("emp.asha@x.com" shows as "Emp Asha"). */

/** The name saved with the signed-in profile (the backend sends it back with the session). Empty when there is none. */
export function savedName(): string {
  try {
    const u = JSON.parse(localStorage.getItem("yesboss_user") || "{}");
    return String(u?.full_name || "").trim();
  } catch {
    return "";
  }
}

/** A readable guess from an email address: the part before the @, split at . _ - and capitalised. */
export function nameFromEmail(email?: string | null): string {
  const local = String(email || "").split("@")[0];
  return local
    .split(/[._-]+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}

/** The saved name, read in a way that draws the same on the server and in the browser's first paint. */
export function useSavedName(): string {
  return useSyncExternalStore(() => () => {}, savedName, () => "");
}

/** Pass `stored` from useSavedName() when calling this while a component draws. */
export function displayNameOf(user: { displayName?: string | null; email?: string | null } | null | undefined, stored = ""): string {
  return (user?.displayName || "").trim() || stored || nameFromEmail(user?.email);
}
