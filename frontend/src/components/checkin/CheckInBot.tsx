"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Bot } from "lucide-react";
import { cn } from "@/lib/utils";
import { useIsPhone } from "@/hooks/useIsPhone";
import { useBodyScrollLock } from "@/hooks/useBodyScrollLock";
import { checkinApi, type CheckInState, type Script } from "@/lib/checkin";
import CheckInChat from "./CheckInChat";

/**
 * The owner's daily check-in bot, shown on the Dashboard only.
 * Computer: a button in the bottom-right corner that opens a chat card.
 * Phone: a bubble you can drag anywhere; it snaps to the left or right edge with half of it tucked off the screen,
 * and opens a bottom sheet. Where the bubble sits is saved, so it is in the same place next time.
 */

const BUBBLE = 56;
const HIDDEN = BUBBLE / 2;           // the part tucked off the screen when docked
const TOP_LIMIT = 72;                // below the top bar
const BOTTOM_LIMIT = 100;            // above the bottom bar
const MOVE_THRESHOLD = 12;           // a finger or mouse that moves less than this many pixels is a tap, not a drag (a tap always wiggles a little)

const botIcon = <Bot className="h-[60%] w-[60%]" strokeWidth={2} aria-hidden />;

function Badge({ className }: { className?: string }) {
  return (
    <span className={cn("absolute -top-1.5 grid h-[22px] w-[22px] place-items-center rounded-full border-[2.5px] border-[#111] bg-[#FF3B5C] text-[11px] font-extrabold text-white motion-safe:animate-pulse", className)}>1</span>
  );
}

export default function CheckInBot({ orgId }: { orgId: string }) {
  const phone = useIsPhone();
  const [state, setState] = useState<CheckInState | null>(null);
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);   // the chat is built on first open, then kept (so a half-done chat is not lost)
  const [chatKey, setChatKey] = useState(0);

  // today's personal script is asked for once, as early as possible, so it is ready when the chat opens
  const scriptRef = useRef<Promise<Script | null> | null>(null);
  const getScript = useCallback(() => {
    if (!scriptRef.current) scriptRef.current = checkinApi.script(orgId).catch(() => null);
    return scriptRef.current;
  }, [orgId]);
  const phoneRef = useRef(phone);
  useEffect(() => { phoneRef.current = phone; }, [phone]);

  const openBot = useCallback(() => { setMounted(true); setOpen(true); }, []);

  // Load today's state. On a computer the card then opens by itself the first time it is due each day (once per browser session).
  useEffect(() => {
    let off = false;
    checkinApi.today(orgId).then((s) => {
      if (off) return;
      setState(s);
      if (s.due) void getScript();
      if (phoneRef.current || !s.due) return;
      const key = `yb_checkin_auto_${s.date}`;
      try {
        if (sessionStorage.getItem(key)) return;
        sessionStorage.setItem(key, "1");
      } catch { /* private window: just open it */ }
      openBot();
    }).catch(() => { /* not the owner, or offline: stay hidden */ });
    return () => { off = true; };
  }, [orgId, openBot, getScript]);

  /** Fetch today's state again (after the chat finished or was snoozed). */
  const reload = useCallback(() => {
    checkinApi.today(orgId).then(setState).catch(() => {});
  }, [orgId]);

  const closeBot = useCallback((reset?: boolean) => {
    setOpen(false);
    if (reset) {
      setChatKey((k) => k + 1);
      reload();
    }
  }, [reload]);

  // Escape closes it
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") closeBot(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, closeBot]);

  if (!state) return null;
  const chat = mounted && <CheckInChat key={chatKey} orgId={orgId} state={state} onClose={closeBot} onChanged={reload} getScript={getScript} />;

  return phone ? (
    <PhoneBot state={state} orgId={orgId} open={open} onOpen={openBot} onClose={() => closeBot()}>{chat}</PhoneBot>
  ) : (
    <>
      {!open && (
        <button type="button" onClick={openBot} aria-label="Open the 5-minute check-in"
          className="fixed bottom-6 right-6 z-40 flex cursor-pointer items-center gap-2.5 text-foreground">
          <span className="rounded-full border-[2.5px] border-outline bg-surface px-4 py-2 text-sm font-extrabold shadow-[3px_3px_0_var(--shadow-hard)]">5-min check-in</span>
          <span className="relative grid h-16 w-16 place-items-center rounded-full border-[2.5px] border-[#111] bg-[#FFD93D] text-[#111] shadow-[4px_4px_0_#111] transition-all hover:-translate-x-px hover:-translate-y-px hover:shadow-[5px_5px_0_#111]">
            {botIcon}
            {state.due && <Badge className="-right-1.5" />}
          </span>
        </button>
      )}
      <div role="dialog" aria-label="Daily check-in" aria-hidden={!open}
        className={cn("fixed bottom-6 right-6 z-50 h-[min(620px,calc(100dvh-6rem))] w-[min(400px,calc(100vw-2rem))] overflow-hidden rounded-3xl border-[2.5px] border-outline bg-background shadow-[6px_6px_0_var(--shadow-hard)]", !open && "hidden")}>
        {chat}
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------------------------------- phone
function PhoneBot({ state, orgId, open, onOpen, onClose, children }: {
  state: CheckInState; orgId: string; open: boolean; onOpen: () => void; onClose: () => void; children: React.ReactNode;
}) {
  const [size, setSize] = useState({ w: 390, h: 800 });
  const [side, setSide] = useState<"left" | "right">(state.prefs.bubble_side);
  const [yFrac, setYFrac] = useState(state.prefs.bubble_y);
  const [drag, setDrag] = useState<{ x: number; y: number } | null>(null);
  const gesture = useRef<{ sx: number; sy: number; ox: number; oy: number; moved: boolean } | null>(null);
  // while the chat sheet is open the page behind it stays still
  useBodyScrollLock(open);

  useEffect(() => {
    const read = () => setSize({ w: window.innerWidth, h: window.innerHeight });
    read();
    window.addEventListener("resize", read);
    return () => window.removeEventListener("resize", read);
  }, []);

  const minY = TOP_LIMIT;
  const maxY = Math.max(minY, size.h - BUBBLE - BOTTOM_LIMIT);
  const clampY = (y: number) => Math.min(maxY, Math.max(minY, y));
  const dockX = side === "left" ? -HIDDEN : size.w - HIDDEN;
  const restY = clampY(minY + yFrac * (maxY - minY));
  const x = drag ? drag.x : dockX;
  const y = drag ? drag.y : restY;

  const dragged = useRef(false);   // the last press moved the bubble (so the click that follows must not open the chat)
  const onDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    dragged.current = false;
    gesture.current = { sx: e.clientX, sy: e.clientY, ox: dockX, oy: restY, moved: false };
    try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* not needed */ }
  };
  const onMove = (e: React.PointerEvent<HTMLButtonElement>) => {
    const g = gesture.current;
    if (!g) return;
    const dx = e.clientX - g.sx;
    const dy = e.clientY - g.sy;
    if (!g.moved && Math.hypot(dx, dy) <= MOVE_THRESHOLD) return;
    g.moved = true;
    dragged.current = true;
    setDrag({ x: Math.min(size.w - HIDDEN, Math.max(-HIDDEN, g.ox + dx)), y: clampY(g.oy + dy) });
  };
  const onUp = () => {
    const g = gesture.current;
    gesture.current = null;
    if (!g) return;
    if (!g.moved) { onOpen(); return; }
    // let go: snap to the nearest side and remember where
    const d = drag;
    setDrag(null);
    if (!d) return;
    const nextSide = d.x + BUBBLE / 2 < size.w / 2 ? "left" : "right";
    const nextY = maxY > minY ? (d.y - minY) / (maxY - minY) : 0;
    setSide(nextSide);
    setYFrac(nextY);
    void checkinApi.savePrefs(orgId, { bubble_side: nextSide, bubble_y: Math.min(1, Math.max(0, nextY)) }).catch(() => {});
  };

  // the badge stays on the half that is on screen
  const badgeSide = !drag && side === "left" ? "-right-1.5" : "-left-1.5";

  return (
    <>
      {!open && (
        <button type="button" aria-label="Open the 5-minute check-in. Drag to move."
          onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}
          onClick={() => { if (!dragged.current) onOpen(); }}   // a keyboard press, or a tap the pointer events missed; a drag never opens it
          className={cn("fixed left-0 top-0 z-50 grid cursor-grab select-none place-items-center rounded-full border-[2.5px] border-[#111] bg-[#FFD93D] text-[#111] shadow-[3px_3px_0_#111] active:cursor-grabbing",
            drag ? "" : "transition-[transform] duration-300 ease-[cubic-bezier(.2,1.2,.4,1)]")}
          style={{ width: BUBBLE, height: BUBBLE, transform: `translate(${x}px, ${y}px)`, touchAction: "none" }}>
          {botIcon}
          {state.due && <Badge className={badgeSide} />}
        </button>
      )}

      <div className={cn("fixed inset-0 z-[65] bg-black/45 transition-opacity duration-200", open ? "opacity-100" : "pointer-events-none opacity-0")} onClick={onClose} aria-hidden />
      <div role="dialog" aria-modal={open} aria-label="Daily check-in" aria-hidden={!open}
        className={cn("fixed inset-x-0 bottom-0 z-[70] flex h-[min(700px,88dvh)] flex-col overflow-hidden rounded-t-[28px] border-x-[2.5px] border-t-[2.5px] border-outline bg-background transition-transform duration-300 ease-[cubic-bezier(.2,.9,.3,1)]", open ? "translate-y-0" : "translate-y-[105%]")}
        style={{ paddingBottom: "env(safe-area-inset-bottom, 0px)" }}>
        <div className="flex h-[22px] flex-none items-center justify-center bg-[#FFD93D]"><div className="h-[5px] w-11 rounded-full bg-[#111]" /></div>
        <div className="min-h-0 flex-1">{children}</div>
      </div>
    </>
  );
}
