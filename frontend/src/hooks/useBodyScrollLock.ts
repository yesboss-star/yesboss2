"use client";

import { useEffect } from "react";

let locks = 0;
let saved = { html: "", body: "", pad: "", overscroll: "" };

/** While `active`, the page behind a window or sheet cannot scroll (so scrolling inside it never moves the page).
 *  Several can be active at once; the page is released when the last one closes. */
export function useBodyScrollLock(active: boolean) {
  useEffect(() => {
    if (!active) return;
    const html = document.documentElement;
    const body = document.body;
    if (locks === 0) {
      saved = { html: html.style.overflow, body: body.style.overflow, pad: body.style.paddingRight, overscroll: html.style.overscrollBehavior };
      const bar = window.innerWidth - html.clientWidth; // keep the page from jumping sideways when the scroll bar disappears
      html.style.overflow = "hidden";
      body.style.overflow = "hidden";
      html.style.overscrollBehavior = "none";
      if (bar > 0) body.style.paddingRight = `${bar}px`;
    }
    locks += 1;
    return () => {
      locks -= 1;
      if (locks === 0) {
        html.style.overflow = saved.html;
        body.style.overflow = saved.body;
        body.style.paddingRight = saved.pad;
        html.style.overscrollBehavior = saved.overscroll;
      }
    };
  }, [active]);
}
