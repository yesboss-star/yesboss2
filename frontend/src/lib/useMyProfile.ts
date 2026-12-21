"use client";

import { useEffect, useState } from "react";
import { getAuthHeaders } from "@/lib/utils";
import { nameFromEmail, useSavedName } from "@/lib/displayName";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

export interface MyProfile {
  /** Best name we have: saved name, else an AI/tidy guess from the email. */
  name: string;
  /** Job title (for example "Senior Sales Executive"). Empty when none is saved. */
  title: string;
}

type Person = { full_name?: string; title?: string };
type LookupReply = { employee?: Person | null; profile?: Person | null };

// One lookup per signed-in email, shared by every screen that shows the person's name and title.
const cache = new Map<string, MyProfile>();
const inflight = new Map<string, Promise<MyProfile>>();

function load(email: string): Promise<MyProfile> {
  const key = email.toLowerCase();
  const hit = cache.get(key);
  if (hit) return Promise.resolve(hit);
  let p = inflight.get(key);
  if (!p) {
    p = fetch(`${API_URL}/employees/by-email/${encodeURIComponent(key)}`, { headers: getAuthHeaders() })
      .then((r): Promise<LookupReply> => (r.ok ? r.json() : Promise.resolve({})))
      .then((d) => {
        const src = d?.employee || d?.profile || {};
        const result: MyProfile = {
          name: String(src.full_name || "").trim(),
          title: String(src.title || "").trim(),
        };
        if (result.name || result.title) cache.set(key, result);
        return result;
      })
      .catch(() => ({ name: "", title: "" }))
      .finally(() => inflight.delete(key));
    inflight.set(key, p);
  }
  return p;
}

/** Forget the saved lookup (after the person edits their profile). */
export function resetMyProfile() {
  cache.clear();
}

/** The signed-in person's name and job title. Shows a tidy name straight away and swaps in the saved one when it arrives. */
export function useMyProfile(email?: string | null, displayName?: string | null): MyProfile {
  const [loaded, setLoaded] = useState<MyProfile | null>(null);
  const stored = useSavedName();

  useEffect(() => {
    if (!email) return;
    let live = true;
    load(email).then((p) => live && setLoaded(p));
    return () => { live = false; };
  }, [email]);

  const name = loaded?.name || (displayName || "").trim() || stored || nameFromEmail(email);
  return { name, title: loaded?.title || "" };
}
