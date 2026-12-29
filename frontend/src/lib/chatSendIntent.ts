/** A message that orders a chat message to be sent ("Send a Cliq message to Vinay: …"). Such a message must reach the
 *  assistant as it is: not read as a journal note or meeting notes, and not split into tasks. The server decides
 *  whether anything is sent. */
const START = /^\s*(?:(?:hey|hi|ok|okay)[,\s]+)?(?:(?:please|pls|kindly)\s+)?(?:(?:can|could|will)\s+you\s+(?:please\s+)?)?/i;
const ORDER = [
  /^send\b[^:\n]{0,100}\b(?:message|msg|ping|cliq)\b/i,
  /^send\b[\s\S]+\b(?:on|in|via|through)\s+(?:zoho\s+)?cliq\s*[.!]?\s*$/i,
  /^(?:zoho\s+)?cliq\b/i,
  /^(?:message|msg|ping|dm|tell)\b[^:\n]{0,100}\b(?:on|in|via|through)\s+(?:zoho\s+)?cliq\b/i,
  /^[^:\n]{1,80}\bko\s+(?:(?:zoho\s+)?cliq\s+(?:pe\s+|par\s+)?)?(?:message|msg)\b/i,
  /^(?:message|msg|ping|dm)\s+(?!(?:me|us|from)\b)\S/i,
  /^send\b[^:\n]+\b(?:on|in|via|through)\s+(?:zoho\s+)?cliq\s+to\b/i,
  /^send\s+(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening|night)|thanks|thank\s+you)\s+to\b/i,
  /^[^:\n]{1,80}\bko\s+(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening|night)|thanks|thank\s+you)\s+bhej/i,
];

export function looksLikeChatSend(text: string): boolean {
  const words = text.replace(START, "");
  return ORDER.some((p) => p.test(words));
}
