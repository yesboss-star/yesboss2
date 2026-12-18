"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Bot, Sparkles, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { checkinApi, type CheckIn, type CheckInState, type Engage, type Mood, type ProposedAction, type Script, type SnoozeMode, type LinkSuggestion, type SugSource, type TeamPerson, type TeamState } from "@/lib/checkin";

/** The owner's daily 5-minute check-in: a short chat. Every answer is saved to the database as soon as it is given. */

type Step =
  | "" | "greet" | "engage" | "days" | "mood" | "moodText" | "followup" | "carry" | "prios" | "goal"
  | "sugAsk" | "sugWrite" | "sugPick" | "open" | "done" | "later"
  | "goalCheck" | "goalCheckText"
  | "linkAsk" | "linkRename" | "linkConfirm" | "focus" | "proposal"
  | "team" | "teamList" | "teamPerson" | "teamSend" | "teamNoMgr" | "teamConfirm" | "teamPickMgr";
type Phase = "engage" | "mood" | "followup" | "prios" | "goal" | "goalcheck" | "links" | "team" | "sug" | "open" | "focus";
interface Msg { id: number; from: "bot" | "me"; text: string }

const DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const DAY_LETTERS = ["M", "T", "W", "T", "F", "S", "S"];
const MOODS: { key: Mood; emoji: string; label: string; bg: string; line: string }[] = [
  { key: "great", emoji: "😄", label: "Great", bg: "#B6F36B", line: "Love that! 🔥 Ride that wave." },
  { key: "good", emoji: "🙂", label: "Good", bg: "#7CC8FF", line: "Nice, a steady day is a good day 👌" },
  { key: "meh", emoji: "😐", label: "Meh", bg: "#FFD93D", line: "Fair enough 🫠 some days are just days." },
  { key: "rough", emoji: "😩", label: "Rough", bg: "#FF9FD2", line: "Ah, a rough one 😮‍💨 thanks for being honest. I'll keep things light." },
];
const LETTER_BG: Record<string, string> = { A: "#FFD93D", B: "#B6F36B", C: "#7CC8FF", D: "#C9A7FF" };
const OPEN_Q = "If I could take one thing off your plate this week, what would it be? 🧹";

const chip =
  "inline-flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-full border-[2.5px] border-outline bg-surface px-4 py-2 text-sm font-bold text-foreground shadow-[2px_2px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px hover:shadow-[3px_3px_0_var(--shadow-hard)] active:translate-x-px active:translate-y-px active:shadow-none disabled:cursor-not-allowed disabled:opacity-45 disabled:shadow-none disabled:hover:translate-x-0 disabled:hover:translate-y-0";
const smallChip = "!min-h-9 !px-3 !py-1 !text-xs";
const field =
  "w-full resize-none rounded-2xl border-[2.5px] border-outline bg-surface px-3 py-2.5 text-base font-semibold text-foreground outline-none placeholder:text-text-muted focus:shadow-[3px_3px_0_var(--shadow-hard)] disabled:opacity-50";
// pastel fills stay light in both themes, so their text stays dark
const pastel = "text-[#111]";

// the conversation is kept in this browser for the day, so a refresh shows it again (the answers themselves live in the database)
const chatKey = (org: string, date: string) => `yb_roger_chat_${org}_${date}`;
function loadChat(org: string, date: string): Msg[] {
  try {
    const raw = typeof window === "undefined" ? null : window.localStorage.getItem(chatKey(org, date));
    const list: Msg[] = (raw ? JSON.parse(raw) : []).filter((m: Msg) => m && typeof m.id === "number" && typeof m.text === "string" && (m.from === "bot" || m.from === "me"));
    while (list.length && list[list.length - 1].from === "bot") list.pop();   // the question that was waiting is asked again, not shown twice
    return list;
  } catch { return []; }
}
function saveChat(org: string, date: string, msgs: Msg[]) {
  try {
    window.localStorage.setItem(chatKey(org, date), JSON.stringify(msgs.slice(-80)));
    Object.keys(window.localStorage).filter((k) => k.startsWith("yb_roger_chat_") && k !== chatKey(org, date)).forEach((k) => window.localStorage.removeItem(k));   // older days
  } catch { /* storage full or blocked: the bot still works */ }
}
function clearChat(org: string, date: string) { try { window.localStorage.removeItem(chatKey(org, date)); } catch { /* ignore */ } }

function tidy(s: string) { return s.replace(/\s+/g, " ").trim(); }
/** A random line from a list of ways to say the same thing (undefined if the list is empty or missing). */
function pick(lines?: string[]): string | undefined { return lines && lines.length ? lines[Math.floor(Math.random() * lines.length)] : undefined; }
const wait = <T,>(ms: number, value: T) => new Promise<T>((res) => setTimeout(() => res(value), ms));

interface Props {
  orgId: string;
  state: CheckInState;
  /** `reset` is true when the chat was only waiting for a later time, so the next open should start fresh. */
  onClose: (reset?: boolean) => void;
  /** Tell the page the check-in finished (so the badge goes away) or was snoozed. */
  onChanged: () => void;
  /** Today's personal script from the backend (built from the owner's history). Resolves to null if it could not be fetched. */
  getScript: () => Promise<Script | null>;
}

export default function CheckInChat({ orgId, state, onClose, onChanged, getScript }: Props) {
  const done0 = state.completed;
  const [initial] = useState<Msg[]>(() => (done0 ? [] : loadChat(orgId, state.date)));
  const [msgs, setMsgs] = useState<Msg[]>(() => (done0 ? [
    { id: 1, from: "bot", text: "You are all done for today ✅" },
    { id: 2, from: "bot", text: "Nice work. See you tomorrow!" },
  ] : initial));
  const [typing, setTyping] = useState(false);
  const [step, setStep] = useState<Step>(done0 ? "done" : "");
  const [draft, setDraft] = useState("");
  const [menu, setMenu] = useState(false);
  const [days, setDays] = useState<boolean[]>([true, true, true, true, true, false, false]);
  const [prios, setPrios] = useState<string[]>(() => state.checkin?.priorities || []);
  const [moodWord, setMoodWord] = useState("good");
  const [sugLoading, setSugLoading] = useState(false);
  const [sugOptions, setSugOptions] = useState<string[]>([]);
  const [otherOpen, setOtherOpen] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [script, setScript] = useState<Script | null>(null);
  const scriptRef = useRef<Script | null>(null);
  const [carrySel, setCarrySel] = useState<string[]>([]);
  const [streak, setStreak] = useState(state.streak);
  const [tasksState, setTasksState] = useState<"idle" | "busy" | "done" | "error">(state.checkin?.tasks_added ? "done" : "idle");
  const [goalState, setGoalState] = useState<"idle" | "busy" | "done" | "error">(state.checkin?.goal_saved ? "done" : "idle");
  // the team view (who is falling behind)
  const [team, setTeam] = useState<TeamState | null>(null);
  const [who, setWho] = useState("");
  const [sendTo, setSendTo] = useState<"manager" | "employee">("manager");
  const [sentTo, setSentTo] = useState<Record<string, string>>({});
  const [teamBusy, setTeamBusy] = useState(false);
  const teamDone = useRef(false);
  const pendingAction = useRef<ProposedAction | null>(null);           // a change the bot understood from the last answer; asked about, never silently done
  const [proposal, setProposal] = useState<{ action: ProposedAction; after: Phase } | null>(null);
  // Roger's goal suggestions: related tasks -> one goal, or one task -> an existing goal
  const [links, setLinks] = useState<LinkSuggestion[]>([]);
  const [linkIdx, setLinkIdx] = useState(0);
  const [linkTitle, setLinkTitle] = useState("");
  const [linkBusy, setLinkBusy] = useState(false);
  const linksDone = useRef(false);
  const linksFn = useRef<(prefix: string[]) => void>(() => undefined);   // goNext and linksStart call each other; this breaks the loop

  // everything answered today; the ref is always current inside timers
  const ans = useRef<CheckIn>({ ...(state.checkin || {}) });
  const [answers, setAnswers] = useState<CheckIn>({ ...(state.checkin || {}) });
  const pending = useRef<Record<string, unknown>>({});
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const threadRef = useRef<HTMLDivElement>(null);
  const nextId = useRef(done0 ? 3 : initial.length ? Math.max(...initial.map((m) => m.id)) + 1 : 1);

  const later = (fn: () => void, ms: number) => { timers.current.push(setTimeout(fn, ms)); };
  useEffect(() => () => { timers.current.forEach(clearTimeout); }, []);
  useEffect(() => { if (!done0) saveChat(orgId, state.date, msgs); }, [msgs, done0, orgId, state.date]);
  useEffect(() => { const el = threadRef.current; if (el) el.scrollTop = el.scrollHeight; }, [msgs, typing, step]);

  const push = (from: "bot" | "me", text: string) => setMsgs((m) => [...m, { id: nextId.current++, from, text }]);
  const me = (text: string) => { push("me", text); setDraft(""); };

  /** The bot types for a moment, says each line, then shows the next controls. */
  const say = useCallback((lines: string[], next: Step) => {
    setTyping(true);
    setStep("");
    let t = 0;
    lines.forEach((text, i) => {
      t += 450 + Math.min(text.length * 12, 800);
      later(() => { push("bot", text); setTyping(i < lines.length - 1); }, t);
    });
    later(() => { setTyping(false); setStep(next); setDraft(""); }, t + 150);
  }, []);

  /** Save to the database. If the network drops, keep the answers and offer a retry instead of losing them. */
  const persist = async (fields: Record<string, unknown>) => {
    pending.current = { ...pending.current, ...fields };
    const toSend = pending.current;
    try {
      await checkinApi.save(orgId, toSend);
      pending.current = {};
      setSaveFailed(false);
    } catch {
      setSaveFailed(true);
    }
  };
  const retrySave = async () => { await persist({}); };
  /** The owner was asked this and passed on it (skip, or nothing to answer): it is not asked again today, even after a refresh. */
  const markSeen = (phase: "prios" | "goal" | "sug" | "open" | "team" | "links" | "focus") => {
    const seen = Array.from(new Set([...(ans.current.seen || []), phase]));
    remember({ seen });
    void persist({ seen });
  };
  const close = (reset?: boolean) => { if (reset) clearChat(orgId, state.date); onClose(reset); };
  const remember = (fields: Partial<CheckIn>) => { ans.current = { ...ans.current, ...fields }; setAnswers(ans.current); };

  // ------------------------------------------------------------------ the order of questions
  const asked = (p: Phase): boolean => {
    const a = ans.current;
    if (p === "engage") return state.prefs.engage_set;
    const sc = scriptRef.current;
    if (a.seen?.includes(p)) return true;
    if (p === "mood") return !!a.mood;
    if (p === "focus") return !sc?.focus || !!a.focus_answer;
    if (p === "followup") return !!a.yesterday_result || !sc?.followup;
    // a question the owner keeps skipping is left out on most days (the backend decides which)
    if (sc?.skip_phases.includes(p)) return true;
    if (p === "prios") return !!a.priorities?.length;
    if (p === "goal") return !!a.weekly_goal;
    if (p === "goalcheck") return !sc?.goal_check || !!a.goal_check;
    if (p === "links") return !sc?.links?.possible || linksDone.current;
    if (p === "team") return !sc?.team?.count || teamDone.current;
    if (p === "sug") return !!a.suggestion;
    return !!a.open_answer;
  };
  // today's plan decides which topics are covered and in what order (the AI plans it from real data; the backend checks it)
  const orderNow = (): Phase[] => ["engage", ...((scriptRef.current?.order || ["mood", "followup", "prios", "goal", "goalcheck", "links", "team", "sug", "open"]) as Phase[])];
  /** The question for a phase: today's personal wording if the backend sent it, else the built-in line. */
  const copy = (p: Phase): { lines: string[]; step: Step } => {
    const sc = scriptRef.current;
    switch (p) {
      case "engage": return { lines: ["How do you want to engage with me?"], step: "engage" };
      case "mood": return { lines: [sc?.q.mood || "So, how was your day?"], step: "mood" };
      case "followup": return { lines: sc?.followup ? [sc.followup.intro, sc.followup.ask] : [], step: "followup" };
      case "prios": return { lines: [sc?.q.prios || "Now the big one: what are your top 5 to 10 priorities right now? 🎯"], step: "prios" };
      case "goal": return { lines: [sc?.q.goal || "Now your weekly goal. Just a line, or even half a line, is fine ✍️"], step: "goal" };
      case "goalcheck": return { lines: sc?.goal_check ? [sc.goal_check.intro, sc.goal_check.ask] : [], step: "goalCheck" };
      case "links": return { lines: [], step: "linkAsk" };   // never shown as is: goNext fetches Roger's suggestions first
      case "team": {
        const n = sc?.team?.count || 0;
        return { lines: [`${n === 1 ? "One person looks" : `${n} people look`} like they are falling behind 👀 Want a quick look, with likely reasons and a plan?`], step: "team" };
      }
      case "focus": return { lines: sc?.focus ? [`📌 ${sc.focus.fact}`, sc.focus.question] : [], step: "focus" };
      case "sug": return { lines: [sc?.q.sug || "Any suggestions for me? Things I should do more of, or differently?"], step: "sugAsk" };
      default: return { lines: ["One last one before you go…", sc?.q.open || OPEN_Q], step: "open" };
    }
  };
  const line = (key: string, fallback: string) => pick(scriptRef.current?.react[key]) || fallback;

  /** Ask the AI for a reply to what the owner just wrote (a few seconds at most); if it cannot, use one of today's prepared lines. */
  const reactLine = async (step: "mood_note" | "priorities" | "goal" | "suggestion" | "open_answer" | "focus_answer", text: string, key: string, fallback: string) => {
    setTyping(true);
    setStep("");
    let ai: string | null = null;
    pendingAction.current = null;
    try {
      ai = await Promise.race([checkinApi.react(orgId, step, text).then((r) => { pendingAction.current = r.action; return r.line; }), wait(6500, null)]);
    } catch { /* use a prepared line */ }
    return ai || line(key, fallback);
  };

  /** Continue after a reply. If the bot understood a change the owner wants, it asks first and does nothing until they say yes. */
  const proceed = (after: Phase, reply: string) => {
    const act = pendingAction.current;
    pendingAction.current = null;
    if (!act) { goNext(after, [reply]); return; }
    setProposal({ action: act, after });
    const what = act.kind === "add_priority" ? `Add "${act.text}" to today's priorities`
      : act.kind === "create_task" ? `Create a task for you: "${act.title}"`
      : `Move "${act.task_title}" to ${new Date(`${act.date}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" })}`;
    say([reply, `💡 ${what}?`, "I will only do it if you say yes."], "proposal");
  };
  const proposalYes = async () => {
    if (!proposal) return;
    const { action, after } = proposal;
    setProposal(null);
    me("Yes, do it ✅");
    let msg = "I couldn't do that just now 🙏 Nothing was changed.";
    try {
      const r = await checkinApi.applyAction(orgId, action);
      msg = r.message;
      if (r.priorities) {
        setPrios(r.priorities);
        if (ans.current.priorities?.length) remember({ priorities: r.priorities });
      }
      if (r.done) onChanged();
    } catch { /* told above */ }
    goNext(after, [msg]);
  };
  const proposalNo = () => {
    const after = proposal?.after;
    setProposal(null);
    me("No thanks");
    if (after) goNext(after, ["No problem, nothing changed 👍"]);
  };
  const sendFocus = async (text: string) => {
    const t = tidy(text);
    if (!t) return;
    me(t);
    remember({ focus_answer: t });
    void persist({ focus_answer: t });
    proceed("focus", await reactLine("focus_answer", t, "open_answer", "Thanks, noted 📝"));
  };
  const skipFocus = () => { me("Skip"); markSeen("focus"); goNext("focus", [line("skip", "No worries 🙌")]); };

  /** Move on to the next question that has no answer yet (so a reload in the middle carries on where it stopped). */
  const goNext = (after: Phase | "start", prefix: string[] = []) => {
    const ORDER = orderNow();
    const from = after === "start" ? -1 : ORDER.indexOf(after);
    const nxt = ORDER.slice(from + 1).find((p) => !asked(p));
    if (!nxt) { finish(prefix); return; }
    if (nxt === "links") { linksFn.current(prefix); return; }
    const c = copy(nxt);
    say([...prefix, ...c.lines], c.step);
  };

  const finish = (prefix: string[]) => {
    say([...prefix, "That's it! ✅ Thanks for the 5 minutes."], "done");
    later(async () => {
      try {
        const r = await checkinApi.complete(orgId);
        setStreak(r.streak);
        onChanged();
      } catch { setSaveFailed(true); }
    }, 300);
  };

  // ------------------------------------------------------------------ start
  useEffect(() => {
    if (state.completed) return;
    // start on a timer, not inside the effect itself
    later(async () => {
      // today's personal script (the page asks for it early, so it is normally ready); never wait long for it
      const sc = await Promise.race([getScript().catch(() => null), wait(4000, null)]);
      scriptRef.current = sc;
      setScript(sc);
      if (sc?.followup?.items) setCarrySel(sc.followup.items);
      if (sc?.yesterday_auto && !ans.current.yesterday_result) {
        remember({ yesterday_result: sc.yesterday_auto });
        void persist({ yesterday_result: sc.yesterday_auto });
      }
      const a = ans.current;
      const resumed = !!(a.mood || a.priorities?.length || a.weekly_goal || a.suggestion || a.open_answer || a.seen?.length);
      if (resumed) goNext("start", ["Welcome back 👋 Let's pick up where we left off."]);
      else if (initial.length) goNext("start");   // a refresh before the first answer: the greeting is already on screen
      else say(sc?.hello?.length ? sc.hello : state.prefs.engage_set ? ["Hey boss! 👋", "Your 5-minute check-in is here. Ready?"] : ["Hey boss! 👋", "Got 5 minutes? I'd love to know you a little better so I can actually be useful to you."], "greet");
    }, 0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ------------------------------------------------------------------ answers
  const greetYes = () => { me("Sure, let's go 🙌"); goNext("start", [state.prefs.engage_set ? "Let's go! 🎉" : "Yay! 🎉 Quick one first."]); };
  const greetLater = async () => {
    me("Not now ⏰");
    say(["No problem 😊 I'll ping you later today.", "Tap me whenever you are ready."], "later");
    try { await checkinApi.snooze(orgId, "hour"); onChanged(); } catch { /* the bot still works without it */ }
  };
  const pickEvery = () => {
    me("Every day ☀️");
    void persist({ engage: "every_day" as Engage });
    goNext("engage", ["Every day it is ☀️ (5 mins, promise)"]);
  };
  const pickCustom = () => { me("Custom 🗓️"); say(["Cool, pick the days that suit you 👇"], "days"); };
  const daysDone = () => {
    const picked = DAY_KEYS.filter((_, i) => days[i]);
    me(picked.map((k) => k[0].toUpperCase() + k.slice(1)).join(", "));
    void persist({ engage: "custom" as Engage, days: picked });
    goNext("engage", ["Locked in 🔒 I'll show up on those days."]);
  };
  const pickMood = (m: (typeof MOODS)[number]) => {
    me(`${m.emoji} ${m.label}`);
    setMoodWord(m.label.toLowerCase());
    remember({ mood: m.key });
    void persist({ mood: m.key });
    say([pick(scriptRef.current?.mood_react[m.key]) || m.line, "Want to tell me a bit more? Totally optional 🙂"], "moodText");
  };
  const sendMoodText = async () => {
    const t = tidy(draft);
    me(t);
    remember({ mood_note: t });
    void persist({ mood_note: t });
    proceed("mood", await reactLine("mood_note", t, "mood_note", "Got it, thanks for sharing 🙏"));
  };
  const skipMoodText = () => { me("Skip"); goNext("mood", [line("skip", "Got it, thanks 🙏")]); };

  // yesterday's priorities: how did it go, and carry the open ones over to today
  const followupPick = (r: "all" | "some" | "none", label: string) => {
    me(label);
    remember({ yesterday_result: r });
    void persist({ yesterday_result: r });
    const reply = line(`yesterday_${r}`, "Thanks for telling me 🙏");
    const items = scriptRef.current?.followup?.items || [];
    if (r !== "all" && items.length) { setCarrySel(items); say([reply, "Want to carry any of these over to today? 👇"], "carry"); }
    else goNext("followup", [reply]);
  };
  const carryGo = () => {
    me(`Carry over: ${carrySel.length}`);
    setPrios((p) => [...carrySel, ...p.filter((x) => !carrySel.includes(x))].slice(0, 10));
    remember({ carried_over: carrySel });
    void persist({ carried_over: carrySel });
    goNext("followup", ["Carried over ✅ They're on your list."]);
  };
  const carryNone = () => { me("Start fresh"); void persist({ carried_over: [] }); goNext("followup", ["Fresh start 🌅"]); };

  const addPrio = (text?: string) => {
    const t = tidy(text ?? draft);
    if (!t || prios.length >= 10 || prios.includes(t)) { if (!text) setDraft(""); return; }
    setPrios((p) => [...p, t]);
    setDraft("");
  };
  const removePrio = (i: number) => setPrios((p) => p.filter((_, j) => j !== i));
  const prioContinue = async () => {
    me(`My top ${prios.length}: ${prios.slice(0, 2).join(", ")}${prios.length > 2 ? ` + ${prios.length - 2} more` : ""}`);
    remember({ priorities: prios });
    void persist({ priorities: prios });
    goNext("prios", [await reactLine("priorities", prios.join("; "), "priorities", "Nice list! 🔥 That gives me a clear picture.")]);
  };
  const prioSkip = () => { setPrios([]); me("Skip for now"); markSeen("prios"); goNext("prios", ["No stress, we'll do it next time 🙂"]); };

  const sendGoal = async () => {
    const t = tidy(draft);
    if (!t) return;
    me(t);
    remember({ weekly_goal: t });
    void persist({ weekly_goal: t });
    proceed("goal", await reactLine("goal", t, "goal", "Love it 💪"));
  };
  const skipGoal = () => { me("Skip"); markSeen("goal"); goNext("goal", [line("skip", "All good 👍")]); };

  // has the owner's goal changed? (asked when new tasks belong to no goal)
  const goalCheckPick = (v: "changed" | "other" | "same", label: string) => {
    me(label);
    remember({ goal_check: v });
    void persist({ goal_check: v });
    if (v === "same") goNext("goalcheck", ["Good, thanks for confirming 👍"]);
    else say(["Thanks for telling me 🙏 Want to add a line about it? (optional)"], "goalCheckText");
  };
  const goalCheckSend = () => {
    const t = tidy(draft);
    if (!t) return;
    me(t);
    remember({ goal_check_note: t });
    void persist({ goal_check_note: t });
    goNext("goalcheck", ["Noted 📝 I'll keep that in mind."]);
  };
  const goalCheckSkip = () => { me("Skip"); goNext("goalcheck", ["All good 👍"]); };

  // Roger's suggestions: tasks that belong together. Nothing changes until the owner says yes and confirms.
  const linkLines = (s: LinkSuggestion) => s.kind === "group"
    ? [`These ${s.tasks.length} tasks look related 🔗\n${s.tasks.map((t) => `• ${t.title} (${t.who})`).join("\n")}${s.reason ? `\n\nWhy: ${s.reason}` : ""}`,
       `Make them one goal called “${s.title}”?`]
    : [`“${s.tasks[0].title}” (${s.tasks[0].who}) looks related to your goal “${s.title}” 🎯${s.reason ? `\n\nWhy: ${s.reason}` : ""}`, "Merge them?"];
  const showLink = (list: LinkSuggestion[], i: number, prefix: string[] = []) => {
    setLinks(list);
    setLinkIdx(i);
    setLinkTitle(list[i].title);
    say([...prefix, ...(i === 0 ? [`Roger here 🔗 I found ${list.length === 1 ? "something that belongs together" : `${list.length} things that belong together`}.`] : []), ...linkLines(list[i])], "linkAsk");
  };
  async function linksStart(prefix: string[]) {
    linksDone.current = true;
    setTyping(true);
    setStep("");
    let list: LinkSuggestion[] = [];
    try { list = (await Promise.race([checkinApi.goalLinks(orgId).then((r) => r.suggestions), wait(20000, [] as LinkSuggestion[])])) || []; } catch { /* skip quietly */ }
    if (!list.length) { markSeen("links"); goNext("links", prefix); return; }
    showLink(list, 0, prefix);
  }
  useEffect(() => { linksFn.current = (p) => { void linksStart(p); }; });
  const nextLink = (reply: string) => {
    if (linkIdx + 1 < links.length) showLink(links, linkIdx + 1, [reply]);
    else { markSeen("links"); goNext("links", [reply]); }
  };
  const cur = links[linkIdx];
  const linkYes = () => {
    if (!cur) return;
    me(cur.kind === "group" ? "Yes, create the goal" : "Yes, merge");
    say([cur.kind === "group"
      ? `Are you sure? I'll create the goal “${linkTitle}” (owned by you) and link these ${cur.tasks.length} tasks to it. The tasks keep their people, and nobody is notified.`
      : `Are you sure? I'll link “${cur.tasks[0].title}” to the goal “${cur.title}”. Nothing else changes, and nobody is notified.`], "linkConfirm");
  };
  const linkNo = () => {
    if (!cur) return;
    me(cur.kind === "group" ? "Not these" : "No");
    void checkinApi.goalLinkDismiss(orgId, cur.id).catch(() => undefined);
    nextLink("Okay, I won't suggest that again 👍");
  };
  const linkSkipAll = () => { me("Skip the rest"); markSeen("links"); goNext("links", ["Okay, maybe later 👍"]); };
  const linkRenameGo = () => {
    const t = tidy(linkTitle);
    if (!t) return;
    me(t);
    setLinkTitle(t);
    say([`Okay, “${t}”. Create it with these ${cur?.tasks.length} tasks?`], "linkAsk");
  };
  const linkDo = async () => {
    if (!cur) return;
    me("Yes, do it");
    setLinkBusy(true);
    setStep("");
    try {
      const r = await checkinApi.goalLinkApply(orgId, cur.id, cur.kind === "group" ? tidy(linkTitle) : undefined);
      const reply = r.gone || !r.applied
        ? "Those tasks changed in the meantime, so I did nothing 👍"
        : cur.kind === "group" ? `Done ✅ “${r.goal_title}” is now a goal with ${r.applied} tasks.` : `Done ✅ Linked to “${cur.title}”.`;
      setLinkBusy(false);
      nextLink(reply);
    } catch {
      setLinkBusy(false);
      say(["I couldn't do that just now 🙏 Try again?"], "linkConfirm");
    }
  };

  // the team: who is falling behind, why, and what to do (suggestions only; nothing is created or changed)
  const bullets = (xs: string[]) => xs.map((x) => `• ${x}`).join("\n");
  const teamSkip = () => { me("Skip"); teamDone.current = true; markSeen("team"); goNext("team", ["Okay, maybe later 👍"]); };
  const teamShow = async () => {
    me("Show me 👀");
    setTyping(true);
    setStep("");
    let t: TeamState | null = null;
    try { t = await checkinApi.team(orgId); } catch { /* said below */ }
    setTeam(t);
    if (!t) { teamDone.current = true; markSeen("team"); goNext("team", ["I couldn't load the team just now 🙏 We'll try again tomorrow."]); return; }
    if (!t.people.length) { teamDone.current = true; markSeen("team"); goNext("team", ["Good news: nobody is falling behind right now 🎉"]); return; }
    say(["Here are the people who need a look, the most behind first 👇", "Tap one to see why."], "teamList");
  };
  const teamFinish = () => { me("Done with the team"); teamDone.current = true; markSeen("team"); goNext("team", ["Okay 👍 I haven't changed anything."]); };
  const teamOpen = (p: TeamPerson) => {
    me(p.name);
    setWho(p.email);
    say([`${p.name}${p.department ? ` (${p.department})` : ""}: ${p.done} of ${p.assigned} tasks done, ${p.overdue} overdue${p.blocked ? `, ${p.blocked} blocked` : ""} in the last 30 days.`], "teamPerson");
  };
  const askManager = (p: TeamPerson, lines: string[]) => {
    if (p.manager_name) say([...lines, `Should I send this to ${p.manager_name}, ${p.name}'s reporting manager? 👤`], "teamSend");
    else say([...lines, `${p.name} has no reporting manager set yet. What do you want to do?`], "teamNoMgr");
  };
  const teamRca = (p: TeamPerson) => {
    me("🔍 Why? (RCA)");
    askManager(p, [`Likely causes:\n${bullets(p.rca)}`, `Other ideas, besides a plan:\n${bullets(p.ideas)}`]);
  };
  const teamPip = (p: TeamPerson, back: Step) => {
    me("📋 PIP plan");
    say([`Suggested plan (PIP)\nGoal: ${p.pip.goal}\n${p.pip.steps.map((x, i) => `${i + 1}. ${x}`).join("\n")}`], back);
  };
  const teamAsk = (p: TeamPerson, to: "manager" | "employee") => {
    me(to === "manager" ? `Yes, send to ${p.manager_name}` : `Message ${p.name} directly`);
    setSendTo(to);
    say([to === "manager"
      ? `Are you sure? I'll send ${p.manager_name} ${p.name}'s numbers, the likely causes and the suggested plan. No task is created or changed.`
      : `Are you sure? I'll send ${p.name} a friendly heads-up with the numbers and next steps. No task is created or changed.`], "teamConfirm");
  };
  const teamBack = (text: string, reply: string) => { me(text); say([reply], "teamList"); };
  const teamSendNow = async (p: TeamPerson) => {
    me("Yes, send it");
    setTeamBusy(true);
    setStep("");
    const target = sendTo === "manager" ? p.manager_name || "the manager" : p.name;
    try {
      const r = await checkinApi.teamNotify(orgId, p.email, sendTo);
      setSentTo((s) => ({ ...s, [p.email]: target }));
      say([r.already ? `You already sent this one this week 👍` : `Sent ✅ ${target} has it. No task was created.`, "Anyone else you want to look at?"], "teamList");
    } catch (e) {
      if (e instanceof Error && e.message.includes("(409)")) {
        setTeam((t) => t && { ...t, people: t.people.map((x) => (x.email === p.email ? { ...x, manager_email: null, manager_name: null } : x)) });
        say([`${p.name} has no reporting manager, so I couldn't send it.`], "teamNoMgr");
      } else say(["I couldn't send that just now 🙏 Try again?"], "teamConfirm");
    }
    setTeamBusy(false);
  };
  const teamAssign = async (p: TeamPerson, m: { email: string; name: string }) => {
    me(m.name);
    setTeamBusy(true);
    setStep("");
    try {
      await checkinApi.teamAssignManager(orgId, p.email, m.email);
      setTeam((t) => t && { ...t, people: t.people.map((x) => (x.email === p.email ? { ...x, manager_email: m.email, manager_name: m.name } : x)) });
      say([`Done ✅ ${m.name} is now ${p.name}'s reporting manager.`, `Send this to ${m.name} now?`], "teamSend");
    } catch {
      say(["I couldn't set that manager 🙏 Pick again?"], "teamPickMgr");
    }
    setTeamBusy(false);
  };

  const sugYes = () => { me("Yes, I have some 💡"); say(["Ooh, go on 👂", "Type your idea, or hit Generate and I will suggest a few ✨"], "sugWrite"); };
  const sugNo = () => { me("Nope, all good 👍"); markSeen("sug"); goNext("sug", ["All good! We'll discuss it next time 🙂"]); };
  const saveSuggestion = async (text: string, source: SugSource, shown: string, ai: boolean) => {
    me(shown);
    remember({ suggestion: text, suggestion_source: source });
    void persist({ suggestion: text, suggestion_source: source });
    setOtherOpen(false);
    // an idea the owner wrote gets a reply to its content; a pick from the list just gets a prepared line
    const reply = ai ? await reactLine("suggestion", text, "suggestion", "Noted 📝 thank you!") : line("suggestion", "Noted 📝 thank you!");
    proceed("sug", reply);
  };
  const addSug = () => { const t = tidy(draft); if (t) void saveSuggestion(t, "own", t, true); };
  const genSug = async () => {
    setSugLoading(true);
    let options: string[] = [];
    try {
      const r = await checkinApi.suggestions(orgId, {
        mood: ans.current.mood, priorities: ans.current.priorities || prios, weekly_goal: ans.current.weekly_goal, idea: tidy(draft) || undefined,
      });
      options = r.options;
    } catch { /* told below: no made-up ideas */ }
    setSugLoading(false);
    if (options.length < 3) { say(["I couldn't think of good ideas just now 🙏 You can type your own instead."], "sugWrite"); return; }
    setSugOptions(options);
    say(["Here are 3 ideas based on what you told me 👇", "Pick one, or choose Other and write your own."], "sugPick");
  };
  const pickSug = (i: number) => {
    const letter = ["A", "B", "C"][i] as "A" | "B" | "C";
    void saveSuggestion(sugOptions[i], letter, `${letter}: ${sugOptions[i]}`, false);
  };
  const sendOther = () => { const t = tidy(draft); if (t) void saveSuggestion(t, "other", `D: ${t}`, true); };

  const sendOpen = async () => {
    const t = tidy(draft);
    if (!t) return;
    me(t);
    remember({ open_answer: t });
    void persist({ open_answer: t });
    proceed("open", await reactLine("open_answer", t, "open_answer", "Ha, noted 😄 I will see what I can do."));
  };
  const skipOpen = () => { me("Skip"); markSeen("open"); goNext("open", [line("skip", "No worries 🙌")]); };

  const doSnooze = async (mode: SnoozeMode, text: string, reply: string) => {
    setMenu(false);
    me(text);
    say([reply], "later");
    try { await checkinApi.snooze(orgId, mode); onChanged(); } catch { setSaveFailed(true); }
  };

  const addTasks = async () => {
    setTasksState("busy");
    try { await checkinApi.addTasks(orgId); setTasksState("done"); } catch { setTasksState("error"); }
  };
  const saveGoalNow = async () => {
    setGoalState("busy");
    try { await checkinApi.saveGoal(orgId); setGoalState("done"); } catch { setGoalState("error"); }
  };

  // ------------------------------------------------------------------ view
  const person = team?.people.find((x) => x.email === who) ?? null;
  const a = answers;
  const draftEmpty = tidy(draft) === "";
  const prioMin = script?.prio_min ?? 5;
  const sampleList = (script?.sample_priorities || []).filter((x, i, all) => all.indexOf(x) === i && !prios.includes(x)).slice(0, 6);   // only from the owner's real work
  const summary = [
    { k: "Check-in", v: state.prefs.engage === "custom" ? `${state.prefs.days.join(", ") || "Custom days"}` : "Every day" },
    ...(a.yesterday_result ? [{ k: "Yesterday", v: { all: "All done 🎉", some: "Some of it", none: "Not really" }[a.yesterday_result] }] : []),
    { k: "Your day", v: a.mood ? MOODS.find((m) => m.key === a.mood)?.emoji + " " + a.mood : "Skipped" },
    { k: "Priorities", v: a.priorities?.length ? `${a.priorities.length} listed` : "Skipped" },
    { k: "Weekly goal", v: a.weekly_goal || "Skipped" },
    { k: "Suggestion", v: a.suggestion || "None, next time" },
  ];
  const enterKey = (e: React.KeyboardEvent, fn: () => void) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); fn(); } };
  const ctaLabel = (state: "idle" | "busy" | "done" | "error", idle: string, done: string) =>
    state === "busy" ? "Saving…" : state === "done" ? done : state === "error" ? "Couldn't save, try again" : idle;

  return (
    <div className="relative flex h-full min-h-0 w-full flex-col bg-background text-foreground">
      <div className="flex items-center gap-2.5 border-b-[2.5px] border-outline bg-[#FFD93D] px-3 py-2.5 text-[#111]">
        <div className="grid h-10 w-10 flex-none place-items-center rounded-2xl border-[2.5px] border-[#111] bg-white"><Bot className="h-6 w-6" /></div>
        <div className="min-w-0 flex-1">
          <div className="text-[15px] font-extrabold leading-tight">Roger</div>
          <div className="text-xs font-semibold leading-tight opacity-75">5-min daily check-in{streak > 0 ? ` · Day ${streak} 🔥` : ""}</div>
        </div>
        <button type="button" onClick={() => setMenu((v) => !v)} aria-haspopup="true" aria-expanded={menu} className={cn(chip, smallChip, pastel, "!bg-white")}>Later</button>
        <button type="button" onClick={() => close(step === "later")} aria-label="Close check-in" className={cn(chip, "!h-9 !min-h-9 !w-9 !px-0", pastel, "!bg-white")}><X className="h-4 w-4" strokeWidth={3} /></button>
      </div>

      {menu && (
        <div className="absolute right-3 top-[62px] z-10 w-56 rounded-2xl border-[2.5px] border-outline bg-surface p-1.5 shadow-[4px_4px_0_var(--shadow-hard)]" role="menu">
          {([
            ["hour", "Remind me in 1 hour", "Sure thing ⏰ I will nudge you in an hour."],
            ["tomorrow", "Remind me tomorrow", "Done 🌅 see you tomorrow!"],
            ["skip", "Skip today", "No worries, skipped for today 🙌 I won't nag."],
          ] as [SnoozeMode, string, string][]).map(([mode, label, reply]) => (
            <button key={mode} type="button" role="menuitem" onClick={() => doSnooze(mode, label, reply)}
              className="block min-h-11 w-full cursor-pointer rounded-xl px-3 py-2 text-left text-sm font-bold hover:bg-surface-light">{label}</button>
          ))}
        </div>
      )}

      {saveFailed && (
        <div className="flex items-center justify-between gap-2 border-b-2 border-outline bg-[#FF9FD2] px-3 py-1.5 text-xs font-bold text-[#111]" role="alert">
          <span>Couldn&apos;t save your answers yet.</span>
          <button type="button" onClick={retrySave} className="cursor-pointer rounded-full border-2 border-[#111] bg-white px-3 py-1">Try again</button>
        </div>
      )}

      <div ref={threadRef} aria-live="polite" className="no-scrollbar flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto overscroll-contain p-3">
        {msgs.map((m) => (
          <div key={m.id}
            className={cn("max-w-[86%] whitespace-pre-line rounded-2xl border-2 border-outline px-3.5 py-2 text-sm font-semibold leading-snug shadow-[2px_2px_0_var(--shadow-hard)]",
              m.from === "bot" ? "self-start rounded-bl-sm bg-surface text-foreground" : "self-end rounded-br-sm bg-[#FF9FD2] text-[#111]")}>
            {m.text}
          </div>
        ))}
        {typing && (
          <div className="flex w-fit gap-1.5 self-start rounded-2xl rounded-bl-sm border-2 border-outline bg-surface px-3.5 py-3 shadow-[2px_2px_0_var(--shadow-hard)]" aria-label="Typing">
            {[0, 1, 2].map((i) => <span key={i} className="h-[7px] w-[7px] animate-bounce rounded-full bg-foreground" style={{ animationDelay: `${i * 0.15}s` }} />)}
          </div>
        )}
      </div>

      {step && (
        <div className="no-scrollbar flex max-h-[58%] flex-none flex-col gap-2.5 overflow-y-auto overscroll-contain border-t-[2.5px] border-outline bg-surface-light p-3">
          {step === "greet" && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={greetYes}>Sure, let&apos;s go 🙌</button>
              <button type="button" className={chip} onClick={greetLater}>Not now ⏰</button>
            </div>
          )}

          {step === "engage" && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={pickEvery}>Every day ☀️</button>
              <button type="button" className={cn(chip, pastel, "!bg-[#C9A7FF]")} onClick={pickCustom}>Custom 🗓️</button>
            </div>
          )}

          {step === "days" && (
            <>
              <div className="flex justify-between gap-1.5">
                {DAY_LETTERS.map((l, i) => (
                  <button key={i} type="button" aria-pressed={days[i]} aria-label={DAY_NAMES[i]}
                    onClick={() => setDays((d) => d.map((v, j) => (j === i ? !v : v)))}
                    className={cn(chip, "!w-11 !px-0", days[i] ? cn(pastel, "!bg-[#FFD93D]") : "")}>{l}</button>
                ))}
              </div>
              <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} disabled={!days.some(Boolean)} onClick={daysDone}>Done</button>
            </>
          )}

          {step === "mood" && (
            <div className="grid grid-cols-4 gap-2">
              {MOODS.map((m) => (
                <button key={m.key} type="button" onClick={() => pickMood(m)} className={cn(chip, pastel, "!min-h-[62px] flex-col !gap-0.5 !px-1 !py-2")} style={{ background: m.bg }}>
                  <span className="text-2xl leading-none">{m.emoji}</span>
                  <span className="text-xs">{m.label}</span>
                </button>
              ))}
            </div>
          )}

          {step === "moodText" && (
            <>
              <textarea className={field} rows={2} maxLength={1000} placeholder={`What made it ${moodWord}? (optional)`} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Tell me more about your day" />
              <div className="flex justify-end gap-2">
                <button type="button" className={chip} onClick={skipMoodText}>Skip</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty} onClick={sendMoodText}>Send</button>
              </div>
            </>
          )}

          {step === "followup" && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} onClick={() => followupPick("all", "All done 🎉")}>All done 🎉</button>
              <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={() => followupPick("some", "Some of it 👍")}>Some of it 👍</button>
              <button type="button" className={cn(chip, pastel, "!bg-[#FF9FD2]")} onClick={() => followupPick("none", "Not really 😅")}>Not really 😅</button>
            </div>
          )}

          {step === "carry" && (
            <>
              <div className="flex flex-col gap-1.5">
                {(script?.followup?.items || []).map((it) => {
                  const on = carrySel.includes(it);
                  return (
                    <button key={it} type="button" aria-pressed={on} onClick={() => setCarrySel((c) => (on ? c.filter((x) => x !== it) : [...c, it]))}
                      className={cn(chip, "!justify-start !gap-2.5 !rounded-2xl !px-3 text-left", on && cn(pastel, "!bg-[#FFD93D]"))}>
                      <span className={cn("grid h-5 w-5 flex-none place-items-center rounded-md border-2 border-outline text-xs font-extrabold", on ? "bg-white text-[#111]" : "bg-surface")}>{on ? "✓" : ""}</span>
                      <span className="min-w-0 flex-1 break-words">{it}</span>
                    </button>
                  );
                })}
              </div>
              <div className="flex justify-end gap-2">
                <button type="button" className={chip} onClick={carryNone}>Start fresh</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} disabled={!carrySel.length} onClick={carryGo}>Carry over</button>
              </div>
            </>
          )}

          {step === "prios" && (
            <>
              <div className="flex items-baseline justify-between text-xs font-extrabold">
                <span>Your priorities</span>
                <span>{prios.length} of 10 · {prios.length >= prioMin ? "looking good" : `add ${prioMin - prios.length} more`}</span>
              </div>
              <div className="flex flex-col gap-1.5">
                {prios.map((p, i) => (
                  <div key={p} className="flex items-center gap-2 rounded-xl border-2 border-outline bg-surface py-1.5 pl-2.5 pr-1.5 text-[13px] font-bold">
                    <span className="grid h-[22px] w-[22px] flex-none place-items-center rounded-full border-2 border-outline bg-[#FFD93D] text-[11px] font-extrabold text-[#111]">{i + 1}</span>
                    <span className="min-w-0 flex-1 break-words">{p}</span>
                    <button type="button" onClick={() => removePrio(i)} aria-label={`Remove priority ${i + 1}`} className="grid h-8 w-8 cursor-pointer place-items-center"><X className="h-3.5 w-3.5" strokeWidth={3} /></button>
                  </div>
                ))}
              </div>
              <div className="flex gap-2">
                <input className={field} type="text" maxLength={200} placeholder="Add a priority…" value={draft} disabled={prios.length >= 10}
                  onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => enterKey(e, () => addPrio())} aria-label="New priority" />
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty || prios.length >= 10} onClick={() => addPrio()}>Add</button>
              </div>
              {prios.length < 10 && sampleList.length > 0 && (
                <>
                  <div className="text-xs font-bold text-text-muted">From your open work and recent days, tap to add:</div>
                  <div className="flex flex-wrap gap-1.5">
                    {sampleList.map((s) => (
                      <button key={s} type="button" className={cn(chip, smallChip)} onClick={() => addPrio(s)}>{s}</button>
                    ))}
                  </div>
                </>
              )}
              <div className="sticky -bottom-3 -mx-3 -mb-3 flex justify-end gap-2 border-t-2 border-outline bg-surface-light px-3 py-2.5">
                <button type="button" className={chip} onClick={prioSkip}>Skip for now</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} disabled={prios.length < prioMin} onClick={prioContinue}>Continue</button>
              </div>
            </>
          )}

          {step === "goal" && (
            <>
              <input className={field} type="text" maxLength={300} placeholder="e.g. Land 3 new clients this week" value={draft}
                onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => enterKey(e, sendGoal)} aria-label="Weekly goal" />
              <div className="flex justify-end gap-2">
                <button type="button" className={chip} onClick={skipGoal}>Skip</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty} onClick={sendGoal}>Send</button>
              </div>
            </>
          )}

          {step === "goalCheck" && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={() => goalCheckPick("changed", "My goal changed 🔄")}>My goal changed 🔄</button>
              <button type="button" className={cn(chip, pastel, "!bg-[#C9A7FF]")} onClick={() => goalCheckPick("other", "Working on something else 🧩")}>Something else 🧩</button>
              <button type="button" className={chip} onClick={() => goalCheckPick("same", "No, same as before 👍")}>No, same as before 👍</button>
            </div>
          )}

          {step === "goalCheckText" && (
            <>
              <textarea className={field} rows={2} maxLength={500} placeholder="What changed, or what are you on? (optional)" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="What changed" />
              <div className="flex justify-end gap-2">
                <button type="button" className={chip} onClick={goalCheckSkip}>Skip</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty} onClick={goalCheckSend}>Send</button>
              </div>
            </>
          )}

          {step === "linkAsk" && cur && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} onClick={linkYes}>{cur.kind === "group" ? "Yes, create goal" : "Yes, merge"}</button>
              {cur.kind === "group" && <button type="button" className={cn(chip, pastel, "!bg-[#C9A7FF]")} onClick={() => { me("Change the name"); say(["What should the goal be called?"], "linkRename"); }}>✏️ Change name</button>}
              <button type="button" className={chip} onClick={linkNo}>{cur.kind === "group" ? "Not these" : "No"}</button>
              {links.length > linkIdx + 1 && <button type="button" className={chip} onClick={linkSkipAll}>Skip the rest</button>}
            </div>
          )}

          {step === "linkRename" && cur && (
            <>
              <input className={field} type="text" maxLength={120} value={linkTitle} autoFocus onChange={(e) => setLinkTitle(e.target.value)}
                onKeyDown={(e) => enterKey(e, linkRenameGo)} aria-label="Goal name" />
              <div className="flex justify-end gap-2">
                <button type="button" className={chip} onClick={() => { me("Cancel"); setLinkTitle(cur.title); say(["No problem 👍"], "linkAsk"); }}>Cancel</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={!tidy(linkTitle)} onClick={linkRenameGo}>Use this name</button>
              </div>
            </>
          )}

          {step === "linkConfirm" && cur && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} disabled={linkBusy} onClick={linkDo}>Yes, do it</button>
              <button type="button" className={chip} onClick={() => { me("Cancel"); say(["Okay, nothing changed 👍"], "linkAsk"); }}>Cancel</button>
            </div>
          )}

          {step === "team" && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={teamShow}>Show me 👀</button>
              <button type="button" className={chip} onClick={teamSkip}>Skip</button>
            </div>
          )}

          {step === "teamList" && team && (
            <>
              <div className="flex flex-col gap-1.5">
                {team.people.map((p) => (
                  <button key={p.email} type="button" onClick={() => teamOpen(p)} className={cn(chip, "!justify-start !gap-2.5 !rounded-2xl !px-3 text-left")}>
                    <span className="grid h-7 w-7 flex-none place-items-center rounded-full border-2 border-outline bg-[#FF9FD2] text-[13px] font-extrabold text-[#111]">{p.name.slice(0, 1).toUpperCase()}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">{p.name}{sentTo[p.email] ? " ✓" : ""}</span>
                      <span className="block text-xs font-semibold text-text-muted">{p.done}/{p.assigned} done · {p.overdue} overdue{sentTo[p.email] ? ` · sent to ${sentTo[p.email]}` : ""}</span>
                    </span>
                  </button>
                ))}
              </div>
              <div className="flex justify-end"><button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} onClick={teamFinish}>Done with the team</button></div>
            </>
          )}

          {step === "teamPerson" && team && person && (
              <div className="flex flex-wrap gap-2">
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={() => teamRca(person)}>🔍 Why? (RCA)</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#C9A7FF]")} onClick={() => teamPip(person, "teamPerson")}>📋 PIP plan</button>
                <button type="button" className={chip} onClick={() => teamBack("Back to the list", "Sure 👇")}>Back</button>
              </div>
          )}

          {step === "teamSend" && team && person?.manager_name && (
              <div className="flex flex-wrap gap-2">
                <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} onClick={() => teamAsk(person, "manager")}>Yes, send to {person.manager_name}</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#C9A7FF]")} onClick={() => teamPip(person, "teamSend")}>📋 PIP plan</button>
                <button type="button" className={chip} onClick={() => teamBack("Not now", "Okay, I won't send anything 👍")}>Not now</button>
              </div>
          )}

          {step === "teamNoMgr" && team && person && (
              <div className="flex flex-wrap gap-2">
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={() => teamAsk(person, "employee")}>Message {person.name.split(" ")[0]} directly</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#7CC8FF]")} onClick={() => { me("Assign a manager"); say([`Who should ${person.name} report to?`], "teamPickMgr"); }}>Assign a manager</button>
                <button type="button" className={chip} onClick={() => teamBack("Skip", "Okay, nothing sent 👍")}>Skip</button>
              </div>
          )}

          {step === "teamPickMgr" && team && person && (
              <>
                <div className="flex flex-wrap gap-1.5">
                  {team.members.filter((m) => m.email !== person.email).map((m) => (
                    <button key={m.email} type="button" disabled={teamBusy} className={cn(chip, smallChip)} onClick={() => teamAssign(person, m)}>{m.name}</button>
                  ))}
                </div>
                <div className="flex justify-end"><button type="button" className={chip} onClick={() => teamBack("Cancel", "No problem 👍")}>Cancel</button></div>
              </>
          )}

          {step === "teamConfirm" && team && person && (
              <div className="flex flex-wrap gap-2">
                <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} disabled={teamBusy} onClick={() => teamSendNow(person)}>Yes, send it</button>
                <button type="button" className={chip} onClick={() => teamBack("Cancel", "Cancelled, nothing was sent 👍")}>Cancel</button>
              </div>
          )}

          {step === "sugAsk" && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={sugYes}>Yes, I have some 💡</button>
              <button type="button" className={chip} onClick={sugNo}>Nope, all good 👍</button>
            </div>
          )}

          {step === "sugWrite" && (
            <>
              <textarea className={field} rows={3} maxLength={1000} placeholder="Add your suggestion…" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Your suggestion" />
              <div className="flex flex-wrap justify-end gap-2">
                <button type="button" className={cn(chip, pastel, "!bg-[#C9A7FF]")} disabled={sugLoading} onClick={genSug}>
                  <Sparkles className="h-4 w-4" />{sugLoading ? "Thinking…" : "Generate suggestions"}
                </button>
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty} onClick={addSug}>Add suggestion</button>
              </div>
            </>
          )}

          {step === "sugPick" && (
            <>
              {sugOptions.map((o, i) => (
                <button key={o} type="button" onClick={() => pickSug(i)} className={cn(chip, "!justify-start !gap-2.5 !rounded-2xl !px-3 text-left")}>
                  <span className="grid h-[26px] w-[26px] flex-none place-items-center rounded-full border-2 border-outline text-[13px] font-extrabold text-[#111]" style={{ background: LETTER_BG["ABC"[i]] }}>{"ABC"[i]}</span>
                  <span className="min-w-0 flex-1">{o}</span>
                </button>
              ))}
              <button type="button" onClick={() => setOtherOpen(true)} className={cn(chip, "!justify-start !gap-2.5 !rounded-2xl !px-3")}>
                <span className="grid h-[26px] w-[26px] flex-none place-items-center rounded-full border-2 border-outline text-[13px] font-extrabold text-[#111]" style={{ background: LETTER_BG.D }}>D</span>
                <span>Other…</span>
              </button>
              {otherOpen && (
                <>
                  <input className={field} type="text" maxLength={1000} placeholder="Type your own idea…" value={draft} autoFocus
                    onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => enterKey(e, sendOther)} aria-label="Your own idea" />
                  <div className="flex justify-end">
                    <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty} onClick={sendOther}>Send</button>
                  </div>
                </>
              )}
            </>
          )}

          {step === "focus" && (
            <>
              <div className="flex flex-wrap gap-2">
                {(script?.focus?.options || []).map((o) => (
                  <button key={o} type="button" className={cn(chip, pastel, "!bg-[#7CC8FF]")} onClick={() => void sendFocus(o)}>{o}</button>
                ))}
              </div>
              <textarea className={field} rows={2} maxLength={500} placeholder="Or write your own…" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Your answer" />
              <div className="flex justify-end gap-2">
                <button type="button" className={chip} onClick={skipFocus}>Skip</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty} onClick={() => void sendFocus(draft)}>Send</button>
              </div>
            </>
          )}

          {step === "proposal" && (
            <div className="flex flex-wrap justify-end gap-2">
              <button type="button" className={chip} onClick={proposalNo}>No thanks</button>
              <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} onClick={() => void proposalYes()}>Yes, do it ✅</button>
            </div>
          )}

          {step === "open" && (
            <>
              <textarea className={field} rows={2} maxLength={1000} placeholder="Anything goes…" value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Your answer" />
              <div className="flex justify-end gap-2">
                <button type="button" className={chip} onClick={skipOpen}>Skip</button>
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} disabled={draftEmpty} onClick={sendOpen}>Send</button>
              </div>
            </>
          )}

          {step === "done" && (
            <>
              <div className="flex flex-col gap-1.5 rounded-2xl border-[2.5px] border-outline bg-surface px-3 py-2.5 shadow-[2px_2px_0_var(--shadow-hard)]">
                <div className="text-xs font-extrabold uppercase tracking-wide text-text-muted">Saved for today</div>
                {summary.map((r) => (
                  <div key={r.k} className="flex gap-2.5 text-[13px] leading-snug">
                    <span className="w-[84px] flex-none font-extrabold">{r.k}</span>
                    <span className="min-w-0 flex-1 break-words font-semibold">{r.v}</span>
                  </div>
                ))}
              </div>
              <div className="flex flex-wrap gap-2">
                {!!a.priorities?.length && (
                  <button type="button" className={cn(chip, pastel, "!bg-[#B6F36B]")} disabled={tasksState === "busy" || tasksState === "done"} onClick={addTasks}>
                    {ctaLabel(tasksState, `Add ${a.priorities.length} priorities as tasks`, "Added to tasks ✓")}
                  </button>
                )}
                {!!a.weekly_goal && (
                  <button type="button" className={cn(chip, pastel, "!bg-[#7CC8FF]")} disabled={goalState === "busy" || goalState === "done"} onClick={saveGoalNow}>
                    {ctaLabel(goalState, "Save as weekly goal", "Saved as weekly goal ✓")}
                  </button>
                )}
                <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={() => onClose()}>See you tomorrow 🔥</button>
              </div>
            </>
          )}

          {step === "later" && <button type="button" className={cn(chip, pastel, "!bg-[#FFD93D]")} onClick={() => close(true)}>Okay 👍</button>}
        </div>
      )}
    </div>
  );
}
