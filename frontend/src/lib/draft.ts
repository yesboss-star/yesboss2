/**
 * Drafts for the New goal / New task windows. What a person has typed is kept in their own browser, so closing the window
 * by accident (a click on the background), refreshing, or closing the tab does not lose it. A draft is thrown away
 * DRAFT_MINUTES after the last change, and as soon as the goal or task is created.
 */

export const DRAFT_MINUTES = 5;

/** One draft per kind of form, person and company. Null while we do not know who is signed in (then nothing is saved). */
export function draftKey(kind: "goal" | "task", uid?: string | null, orgId?: string | null): string | null {
  return uid && orgId ? `yesboss-draft-${kind}-${uid}-${orgId}` : null;
}

export function loadDraft<T>(key: string | null): T | null {
  if (!key) return null;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const saved = JSON.parse(raw) as { at?: number; data?: T };
    if (!saved || typeof saved.at !== "number" || saved.data == null || Date.now() - saved.at > DRAFT_MINUTES * 60_000) {
      localStorage.removeItem(key);
      return null;
    }
    return saved.data;
  } catch {
    return null;
  }
}

export function saveDraft(key: string | null, data: unknown) {
  if (!key) return;
  try {
    localStorage.setItem(key, JSON.stringify({ at: Date.now(), data }));
  } catch {
    /* storage full or blocked: the draft is simply not kept */
  }
}

export function clearDraft(key: string | null) {
  if (!key) return;
  try {
    localStorage.removeItem(key);
  } catch {
    /* ignore */
  }
}
