"use client";

import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { journalApi, type MoodInsights, type Recap } from "@/lib/journalApi";
import { useLoader } from "./shared";

const MOODS = [
  { value: 1, emoji: "😞", label: "Very low" },
  { value: 2, emoji: "🙁", label: "Low" },
  { value: 3, emoji: "😐", label: "Okay" },
  { value: 4, emoji: "🙂", label: "Good" },
  { value: 5, emoji: "😄", label: "Great" },
] as const;

const todayKey = () => new Date().toDateString();

function readDismissed(key: string) {
  try {
    return localStorage.getItem(key) === todayKey();
  } catch {
    return false;
  }
}

function writeDismissed(key: string) {
  try {
    localStorage.setItem(key, todayKey());
  } catch {
    /* optional */
  }
}

const CHECKIN_KEY = "yesboss-journal-checkin-dismissed";
const NOTED_MS = 1000; // how long "Noted" stays after a tap, before the card goes for the rest of the day

/** One-tap mood check-in, shown once a day at the top of the chat. After a tap it says "Noted" for a second and is gone
 *  until tomorrow. A tap that could not be saved keeps the card, with a message, so the mood is never lost silently. */
export function DailyCheckin({ orgId, className = "mb-4" }: { orgId: string; className?: string }) {
  const { data, loading } = useLoader<MoodInsights>(() => journalApi("/mood-insights", orgId, { query: { days: 7 } }), `nudge-mood-${orgId}`);
  const [dismissed, setDismissed] = useState(() => readDismissed(CHECKIN_KEY));
  const [saved, setSaved] = useState<(typeof MOODS)[number] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    if (!saved) return;
    const timer = setTimeout(() => setDismissed(true), NOTED_MS);
    return () => clearTimeout(timer);
  }, [saved]);

  if (dismissed) return null;
  if (!saved && (loading || data?.today_checkin)) return null;

  const pick = async (mood: (typeof MOODS)[number]) => {
    setError(false);
    try {
      await journalApi("/checkins", orgId, { method: "POST", body: { mood: mood.value } });
      writeDismissed(CHECKIN_KEY); // remembered at once, so a refresh during the second does not bring the card back
      setSaved(mood);
    } catch {
      setError(true);
    }
  };

  const dismiss = () => {
    writeDismissed(CHECKIN_KEY);
    setDismissed(true);
  };

  return (
    <div
      className={`${className} flex flex-wrap items-center justify-between gap-3 rounded-3xl border-2 border-outline bg-surface px-5 py-2.5 shadow-[3px_3px_0_var(--shadow-hard)]`}
      role="group"
      aria-label="Daily mood check-in"
    >
      {saved ? (
        <p className="text-sm font-bold text-foreground" role="status">
          {saved.emoji} Noted, thank you.
        </p>
      ) : (
        <>
          <p className="text-sm font-bold text-foreground">How are you feeling today?</p>
          <div className="flex items-center gap-1">
            {MOODS.map((mood) => (
              <button
                key={mood.value}
                onClick={() => void pick(mood)}
                title={mood.label}
                aria-label={mood.label}
                className="h-10 w-10 cursor-pointer rounded-full border-2 border-transparent text-2xl transition-all hover:scale-110 hover:border-outline hover:bg-highlight"
              >
                {mood.emoji}
              </button>
            ))}
            <button onClick={dismiss} aria-label="Not now" title="Not now" className="ml-2 cursor-pointer text-text-muted hover:text-foreground">
              <X className="h-4 w-4" />
            </button>
          </div>
          {error && <p className="w-full text-xs text-rose-400">Couldn&apos;t save that. Please try again.</p>}
        </>
      )}
    </div>
  );
}

/** Shows the latest daily recap (made in the evening) as a card in the chat. */
export function RecapNudge({ orgId, onOpen }: { orgId: string; onOpen: () => void }) {
  const { data } = useLoader<{ recaps: Recap[] }>(() => journalApi("/recaps", orgId, { query: { period: "daily", limit: 1 } }), `nudge-recap-${orgId}`);
  const [dismissed, setDismissed] = useState(() => readDismissed("yesboss-journal-recap-dismissed"));
  const [loadedAt] = useState(() => Date.now());
  const recap = data?.recaps[0];
  if (!recap || dismissed) return null;
  const ageHours = (loadedAt - new Date(recap.created_at).getTime()) / 3_600_000;
  if (ageHours > 20) return null;

  const preferred = ["on_your_mind", "unresolved", "tomorrow"];
  const points = preferred
    .flatMap((key) => (recap.sections[key] ?? []).slice(0, 1).map((item) => item.text))
    .slice(0, 3);
  if (points.length === 0) return null;

  return (
    <div className="mb-4 rounded-2xl border border-primary/20 bg-primary/5 px-4 py-3">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm font-medium text-foreground">Your recap for today</p>
        <button
          onClick={() => {
            writeDismissed("yesboss-journal-recap-dismissed");
            setDismissed(true);
          }}
          aria-label="Dismiss recap"
          className="cursor-pointer text-text-muted hover:text-foreground"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
      <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-sm text-foreground">
        {points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
      <button onClick={onOpen} className="mt-2 cursor-pointer text-xs text-primary hover:underline">
        Open the full recap
      </button>
    </div>
  );
}
