"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { useOrganizationStore } from "@/stores/organizationStore";
import { clearDraft, draftKey, loadDraft, saveDraft } from "@/lib/draft";

/**
 * Keeps what a person typed in a "New ..." window, so a click on the background, a refresh or a closed tab does not lose it
 * (see lib/draft.ts: kept 5 minutes, gone once the item is created).
 *
 * - While the window is open, every change is saved straight away (no waiting, so even a refresh a moment later keeps it).
 * - When it opens, a draft that is still fresh is put back with `onRestore`; with none, `onBlank` clears any old text.
 * - `skipRestore`: the window was opened with its own starting text (for example an idea), which must not be overwritten.
 * - `worthKeeping`: false for a form nobody has really filled in, so an empty form does not leave a draft behind.
 */
export function useFormDraft<T>({
  kind,
  isOpen,
  value,
  onRestore,
  onBlank,
  worthKeeping,
  skipRestore = false,
}: {
  kind: "goal" | "task";
  isOpen: boolean;
  value: T;
  onRestore: (saved: T) => void;
  onBlank: () => void;
  worthKeeping: (value: T) => boolean;
  skipRestore?: boolean;
}) {
  const { user } = useAuth();
  const { organization } = useOrganizationStore();
  const key = draftKey(kind, user?.uid, organization?.id);
  const [ready, setReady] = useState(false);
  const [restored, setRestored] = useState(false);

  useEffect(() => {
    if (!isOpen) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the draft is read from the browser when the window opens
      setReady(false);
      setRestored(false);
      return;
    }
    if (!key) return; // not known yet who is signed in
    const saved = skipRestore ? null : loadDraft<T>(key);
    if (saved) {
      onRestore(saved);
      setRestored(true);
    } else if (!skipRestore) {
      onBlank();
    }
    setReady(true);
    // only when the window opens (or the person / company changes): the callbacks are rebuilt on every render
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isOpen, key]);

  // Compared by content: a re-render that changes nothing must not count as "touched", or the 5 minutes would never run out.
  const content = JSON.stringify(value);
  useEffect(() => {
    if (!isOpen || !ready || !key) return;
    if (worthKeeping(value)) saveDraft(key, value);
    else clearDraft(key);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [content, isOpen, ready, key]);

  return {
    /** true when the window opened with text brought back from an earlier visit */
    restored,
    /** the item was created: forget the draft */
    discard: () => clearDraft(key),
    /** the person chose to start again */
    startFresh: () => {
      clearDraft(key);
      setRestored(false);
      onBlank();
    },
  };
}
