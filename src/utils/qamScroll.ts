const BOTTOM_NAV_SAFE_PX = 58;
const TOP_SAFE_PX = 10;

export function getScrollParent(el: HTMLElement | null): HTMLElement | null {
  let cur = el?.parentElement || null;
  let fallbackScrollable: HTMLElement | null = null;
  while (cur && cur !== document.body && cur !== document.documentElement) {
    try {
      const style = window.getComputedStyle(cur);
      const oy = style.overflowY;
      if (oy === "auto" || oy === "scroll" || oy === "overlay") {
        if (cur.scrollHeight > cur.clientHeight + 2) {
          return cur;
        }
        if (!fallbackScrollable) {
          fallbackScrollable = cur;
        }
      }
    } catch {
      // Detached or restricted nodes may throw in getComputedStyle.
    }
    cur = cur.parentElement;
  }
  return fallbackScrollable;
}

export function smartScrollQamTarget(
  root: HTMLElement | null,
  focusId: string | null,
  companion: HTMLElement | null = null,
  instant: boolean = false,
  prevFocusId: string | null = null
): void {
  if (!root || !focusId) return;
  const scroller = getScrollParent(root);
  if (!scroller) return;
  const focusHost = root.querySelector<HTMLElement>(`[data-assist-focus="${focusId}"]`);
  if (!focusHost) return;

  const scrollerRect = scroller.getBoundingClientRect();
  const usableHeight = Math.max(140, scroller.clientHeight - TOP_SAFE_PX - BOTTOM_NAV_SAFE_PX);
  const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
  const applyScroll = (top: number) => {
    const clamped = Math.max(0, Math.min(maxScroll, top));
    try {
      scroller.scrollTo({ top: clamped, behavior: instant ? "auto" : "smooth" });
    } catch {
      scroller.scrollTop = clamped;
    }
  };

  if (focusId === "voice-btn" && scroller.scrollTop < 140) {
    applyScroll(0);
    return;
  }

  if (focusId === "response-card") {
    const elRect = focusHost.getBoundingClientRect();
    const topSafeEdge = scrollerRect.top + TOP_SAFE_PX + 4;
    const bottomSafeEdge = scrollerRect.top + scroller.clientHeight - BOTTOM_NAV_SAFE_PX - 10;

    if (elRect.top >= topSafeEdge - 2 && elRect.bottom <= bottomSafeEdge + 2) {
      return;
    }

    const cameFromBelow =
      prevFocusId !== null &&
      prevFocusId !== "voice-btn" &&
      prevFocusId !== "voice-reset" &&
      prevFocusId !== "voice-retry-last" &&
      prevFocusId !== "response-card";

    if (elRect.height > usableHeight * 0.62) {
      if (cameFromBelow) {
        applyScroll(scroller.scrollTop + (elRect.bottom - bottomSafeEdge));
      } else {
        applyScroll(scroller.scrollTop + (elRect.top - topSafeEdge));
      }
      return;
    }

    const idealTop =
      scroller.scrollTop +
      (elRect.top - scrollerRect.top) -
      (TOP_SAFE_PX + Math.max(4, (usableHeight - elRect.height) / 2));
    const minRevealBottom = scroller.scrollTop + (elRect.bottom - bottomSafeEdge);
    const maxRevealTop = scroller.scrollTop + (elRect.top - topSafeEdge);
    applyScroll(Math.min(maxRevealTop, Math.max(idealTop, minRevealBottom)));
    return;
  }

  if (focusId === "steam-context") {
    const elRect = focusHost.getBoundingClientRect();
    const bottomSafeEdge = scrollerRect.top + scroller.clientHeight - BOTTOM_NAV_SAFE_PX;
    const idealCenter =
      scroller.scrollTop +
      (elRect.top - scrollerRect.top) -
      (TOP_SAFE_PX + Math.max(0, (usableHeight - elRect.height) / 2));
    const minReveal = scroller.scrollTop + (elRect.bottom - bottomSafeEdge) + 12;
    applyScroll(Math.max(idealCenter, minReveal));
    return;
  }

  const primaryRect = focusHost.getBoundingClientRect();
  let groupTop = primaryRect.top;
  let groupBottom = primaryRect.bottom;
  if (companion) {
    const compRect = companion.getBoundingClientRect();
    const minTop = Math.min(groupTop, compRect.top);
    const maxBot = Math.max(groupBottom, compRect.bottom);
    if (maxBot - minTop <= usableHeight * 0.90) {
      groupTop = minTop;
      groupBottom = maxBot;
    }
  }

  const groupHeight = Math.max(24, groupBottom - groupTop);
  const desiredTopInViewport =
    groupHeight >= usableHeight
      ? TOP_SAFE_PX
      : TOP_SAFE_PX + (usableHeight - groupHeight) / 2;
  const nextTop =
    scroller.scrollTop + (groupTop - scrollerRect.top - desiredTopInViewport);
  applyScroll(nextTop);
}

export function stepResponseReadingScroll(
  root: HTMLElement | null,
  card: HTMLElement | null,
  dir: -1 | 1
): boolean {
  const scroller = getScrollParent(root);
  if (!root || !card || !scroller) return false;

  const scrollerRect = scroller.getBoundingClientRect();
  const cardRect = card.getBoundingClientRect();
  const topSafeEdge = scrollerRect.top + TOP_SAFE_PX + 4;
  const bottomSafeEdge = scrollerRect.top + scroller.clientHeight - BOTTOM_NAV_SAFE_PX - 10;
  const usableHeight = Math.max(140, scroller.clientHeight - TOP_SAFE_PX - BOTTOM_NAV_SAFE_PX);
  const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
  const stepBase = Math.max(88, Math.round(usableHeight * 0.52));

  if (dir > 0) {
    const hiddenBelow = cardRect.bottom - bottomSafeEdge;
    if (hiddenBelow <= 12) return false;
    const delta = Math.min(hiddenBelow + 6, stepBase);
    const nextTop = Math.min(maxScroll, scroller.scrollTop + delta);
    if (nextTop <= scroller.scrollTop + 2) return false;
    try {
      scroller.scrollTo({ top: nextTop, behavior: "smooth" });
    } catch {
      scroller.scrollTop = nextTop;
    }
    return true;
  }

  const hiddenAbove = topSafeEdge - cardRect.top;
  if (hiddenAbove <= 12) return false;
  const delta = Math.min(hiddenAbove + 4, stepBase);
  const nextTop = Math.max(0, scroller.scrollTop - delta);
  if (nextTop >= scroller.scrollTop - 2) return false;
  try {
    scroller.scrollTo({ top: nextTop, behavior: "smooth" });
  } catch {
    scroller.scrollTop = nextTop;
  }
  return true;
}

export function focusElementInside(root: HTMLElement | null, focusId: string | null): boolean {
  if (!root || !focusId) return false;
  const host = root.querySelector<HTMLElement>(`[data-assist-focus="${focusId}"]`);
  if (!host) return false;
  const target =
    host.querySelector<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"]), .Focusable'
    ) || host;
  try {
    target.focus({ preventScroll: true });
    return true;
  } catch {
    return false;
  }
}
