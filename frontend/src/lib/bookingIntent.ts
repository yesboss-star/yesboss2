/**
 * Does a message in the chat box read as a request to book a meeting?
 * "set up a meeting with Prince for mobile discussion 2:30 pm today", "schedule a call with Krisha tomorrow",
 * "Meeting with Rahul tomorrow at 3pm about the launch". When it does, the box switches the "Book meeting" chip on
 * by itself, so the request is handled exactly as if the chip had been chosen first.
 *
 * It must stay cautious: a question about meetings ("how do I book a meeting?"), a pasted page of notes, or a
 * sentence that only mentions a meeting ("the meeting notes are attached") must not switch anything on.
 * The message has to START with the request, so pasted minutes (which only mention a meeting later) never match.
 *
 * Longer messages count too: people add the agenda, the time slots and a few lines of detail ("... two times a day:
 * 4 to 5 pm, 5:30 to 6:30 pm"), sometimes on separate lines.
 */
const MEETING_WORD = "(?:meeting|call|sync|catch[- ]?up|discussion|review|stand[- ]?up|session|demo|1[- ]?on[- ]?1|one[- ]?to[- ]?one)";
const ASK_VERB = "(?:book|schedule|set\\s*up|arrange|organi[sz]e|fix|plan|put\\s+up|call\\s+for)";

const VERB_FIRST = new RegExp(
  `^(?:please\\s+|pls\\s+|can\\s+you\\s+|could\\s+you\\s+|would\\s+you\\s+|i\\s+(?:want|need|would\\s+like)\\s+to\\s+)?${ASK_VERB}\\b[^.\\n]*\\b${MEETING_WORD}\\b`,
  "i",
);
const NOUN_FIRST = new RegExp(`^(?:a\\s+|an\\s+)?${MEETING_WORD}\\s+(?:with|for|between)\\b`, "i");
const QUESTION_WORDS = /^(?:how|what|why|when|where|which|who|is|are|do|does|did|was|were|will)\b/i;
/** The same message also hands out work ("... and assign Prince to ..."): leave it to the several-requests check. */
const ALSO_ASSIGNS = /\b(?:and|also|then|plus)\s+(?:please\s+)?(?:assign|ask|tell|remind|create|get|have)\b/i;

const MAX_CHARS = 900;
const MAX_LINES = 12;

export function looksLikeBookingRequest(text: string): boolean {
  const words = (text || "").trim();
  if (words.length < 8 || words.length > MAX_CHARS) return false;
  if (words.split("\n").filter((line) => line.trim()).length > MAX_LINES) return false;
  if (QUESTION_WORDS.test(words)) return false;
  if (ALSO_ASSIGNS.test(words)) return false;
  return VERB_FIRST.test(words) || NOUN_FIRST.test(words);
}
