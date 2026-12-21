/** Hands a question from the owner Dashboard over to Let's Talk, with the numbers that go with it.
 *  Let's Talk opens with the "Dashboard" tag on, and the box already holds the question and the numbers,
 *  so the owner can read and change them before sending. Nothing is sent from here. */

const KEY = "yb_dashboard_talk";

export interface DashboardTalk {
  /** short name of where it came from, e.g. "Cash runway" */
  title: string;
  /** the numbers or facts behind it, one short line each */
  facts: string[];
  /** the question to start with */
  ask: string;
}

/** The text that goes into the Let's Talk box. */
export function talkText(t: DashboardTalk): string {
  const facts = t.facts.filter(Boolean).map((f) => `• ${f}`).join("\n");
  return facts ? `${t.ask}\n\nFrom my dashboard (${t.title}):\n${facts}` : t.ask;
}

export function openInLetsTalk(router: { push: (href: string) => void }, talk: DashboardTalk) {
  try {
    sessionStorage.setItem(KEY, JSON.stringify(talk));
  } catch {
    /* private window: Let's Talk then just opens with the Dashboard tag and an empty box */
  }
  router.push("/dashboard/home?mode=dashboard");
}

/** Read the waiting hand-over once, and forget it. */
export function takeDashboardTalk(): DashboardTalk | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    if (!raw) return null;
    sessionStorage.removeItem(KEY);
    const v = JSON.parse(raw);
    if (v && typeof v.ask === "string" && Array.isArray(v.facts)) {
      return { title: String(v.title || "Dashboard"), facts: v.facts.map(String).slice(0, 12), ask: v.ask };
    }
  } catch {
    /* ignore */
  }
  return null;
}

// ---- a free slot on the Today's Calendar: Let's Talk opens on "Book meeting" with the time already in the box ----
const BOOK_KEY = "yb_book_prefill";

/** Opens Let's Talk on "Book meeting" with `text` waiting in the message box (not sent). */
export function openBookInLetsTalk(router: { push: (href: string) => void }, text: string) {
  try {
    sessionStorage.setItem(BOOK_KEY, text);
  } catch {
    /* private window: it just opens on Book meeting with an empty box */
  }
  router.push("/dashboard/home?mode=book");
}

/** Read the waiting booking text once, and forget it. */
export function takeBookPrefill(): string {
  try {
    const v = sessionStorage.getItem(BOOK_KEY) || "";
    sessionStorage.removeItem(BOOK_KEY);
    return v;
  } catch {
    return "";
  }
}
