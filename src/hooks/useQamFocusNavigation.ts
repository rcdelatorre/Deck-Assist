import type { MutableRefObject } from "react";
import { useCallback, useEffect, useRef } from "react";
import { qamStore } from "../state/qamStore";
import type { PluginSettingsData } from "../types";
import { focusElementInside, getScrollParent, smartScrollQamTarget } from "../utils/qamScroll";

interface UseQamFocusNavigationOptions {
  mountedRef: MutableRefObject<boolean>;
  settingsRef: MutableRefObject<PluginSettingsData | null>;
  isQuickAccessVisible: boolean;
  hasSettings: boolean;
  rootRef: MutableRefObject<HTMLDivElement | null>;
  responseBoxRef: MutableRefObject<HTMLDivElement | null>;
  wifiCardRef: MutableRefObject<HTMLDivElement | null>;
  steamContextRef: MutableRefObject<HTMLDivElement | null>;
}

export function useQamFocusNavigation({
  mountedRef,
  settingsRef,
  isQuickAccessVisible,
  hasSettings,
  rootRef,
  responseBoxRef,
  wifiCardRef,
  steamContextRef,
}: UseQamFocusNavigationOptions) {
  const scrollTimerRef = useRef<number | null>(null);
  const focusTimersRef = useRef<number[]>([]);
  const smartScrollTimersRef = useRef<number[]>([]);
  const restoringFocusRef = useRef<boolean>(false);
  const lastAutoScrolledIdRef = useRef<string | null>(null);
  const lastFocusIdRef = useRef<string | null>(qamStore.lastFocusedId);

  const scrollResponseIntoView = useCallback(() => {
    if (scrollTimerRef.current !== null) {
      window.clearTimeout(scrollTimerRef.current);
    }
    scrollTimerRef.current = window.setTimeout(() => {
      scrollTimerRef.current = null;
      const box = responseBoxRef.current;
      const scroller = getScrollParent(rootRef.current);
      if (box && scroller) {
        const usable = Math.max(140, scroller.clientHeight - 68);
        if (box.getBoundingClientRect().height > usable * 0.62) {
          smartScrollQamTarget(rootRef.current, "response-card", null, false, "voice-btn");
          return;
        }
      }
      smartScrollQamTarget(rootRef.current, "voice-btn", responseBoxRef.current, false, null);
    }, 60);
  }, [rootRef, responseBoxRef]);

  const getCompanionForFocus = useCallback(
    (focusId: string | null): HTMLElement | null => {
      if (focusId === "voice-btn" || focusId === "voice-reset" || focusId === "voice-retry-last") {
        return responseBoxRef.current;
      }
      if (focusId === "key-wifi") return wifiCardRef.current;
      if (focusId === "screen-vision" || focusId === "web-search") return steamContextRef.current;
      return null;
    },
    [responseBoxRef, wifiCardRef, steamContextRef]
  );

  const triggerSmartScroll = useCallback(
    (focusId: string | null, force: boolean = false, prevFocusId: string | null = null) => {
      if (!focusId || restoringFocusRef.current) return;
      if (!force && lastAutoScrolledIdRef.current === focusId) return;
      lastAutoScrolledIdRef.current = focusId;
      for (const tid of smartScrollTimersRef.current) {
        window.clearTimeout(tid);
      }
      smartScrollTimersRef.current = [];
      const companion = getCompanionForFocus(focusId);
      window.requestAnimationFrame(() => {
        if (!mountedRef.current || restoringFocusRef.current) return;
        smartScrollQamTarget(rootRef.current, focusId, companion, false, prevFocusId);
      });
      smartScrollTimersRef.current.push(
        window.setTimeout(() => {
          if (!mountedRef.current || restoringFocusRef.current) return;
          smartScrollQamTarget(rootRef.current, focusId, getCompanionForFocus(focusId), false, prevFocusId);
        }, 55)
      );
    },
    [mountedRef, rootRef, getCompanionForFocus]
  );

  const scheduleFocusRestore = useCallback(
    (overrideFocusId?: string) => {
      const focusId = overrideFocusId || qamStore.lastFocusedId || settingsRef.current?.last_focused_id || null;
      const savedScroll = qamStore.lastScrollTop;
      for (const tid of focusTimersRef.current) {
        window.clearTimeout(tid);
      }
      focusTimersRef.current = [];
      if (!settingsRef.current) {
        restoringFocusRef.current = false;
        return;
      }
      restoringFocusRef.current = true;
      const runRestore = () => {
        if (!mountedRef.current) return;
        const root = rootRef.current;
        if (!root) return;
        const scroller = getScrollParent(root);
        if (scroller && !overrideFocusId && savedScroll > 0) {
          scroller.scrollTop = savedScroll;
        }
        if (focusId) {
          lastAutoScrolledIdRef.current = focusId;
          lastFocusIdRef.current = focusId;
          focusElementInside(root, focusId);
        }
      };
      window.requestAnimationFrame(runRestore);
      focusTimersRef.current.push(
        window.setTimeout(runRestore, 60),
        window.setTimeout(() => {
          runRestore();
          restoringFocusRef.current = false;
        }, 155)
      );
    },
    [mountedRef, settingsRef, rootRef]
  );

  const recordFocusTarget = useCallback(
    (focusId: string | null) => {
      if (!focusId) return;
      lastFocusIdRef.current = focusId;
      qamStore.lastFocusedId = focusId;
      const scroller = getScrollParent(rootRef.current);
      if (scroller && scroller.scrollTop > 0) {
        qamStore.lastScrollTop = scroller.scrollTop;
      }
      if (settingsRef.current && settingsRef.current.last_focused_id !== focusId) {
        const next: PluginSettingsData = { ...settingsRef.current, last_focused_id: focusId };
        settingsRef.current = next;
        qamStore.cachedSettings = next;
      }
    },
    [rootRef, settingsRef]
  );

  const cleanupFocusTimers = useCallback(() => {
    restoringFocusRef.current = false;
    if (scrollTimerRef.current !== null) {
      window.clearTimeout(scrollTimerRef.current);
      scrollTimerRef.current = null;
    }
    for (const tid of focusTimersRef.current) window.clearTimeout(tid);
    focusTimersRef.current = [];
    for (const tid of smartScrollTimersRef.current) window.clearTimeout(tid);
    smartScrollTimersRef.current = [];
  }, []);

  useEffect(() => {
    if (!isQuickAccessVisible) return;
    const scroller = getScrollParent(rootRef.current);
    if (!scroller) return;
    const onScroll = () => {
      if (isQuickAccessVisible) {
        qamStore.lastScrollTop = scroller.scrollTop;
      }
    };
    scroller.addEventListener("scroll", onScroll, { passive: true });
    return () => scroller.removeEventListener("scroll", onScroll);
  }, [isQuickAccessVisible, hasSettings, rootRef]);

  useEffect(() => {
    if (!isQuickAccessVisible || !hasSettings) return;
    const root = rootRef.current;
    if (!root || typeof MutationObserver === "undefined") return;
    const onGpClassChange = () => {
      if (restoringFocusRef.current) return;
      const gpEl =
        root.querySelector<HTMLElement>("[data-assist-focus].gpfocus, [data-assist-focus] .gpfocus") ||
        root.querySelector<HTMLElement>("[data-assist-focus].gpfocuswithin, [data-assist-focus] .gpfocuswithin");
      const focusEl = gpEl?.closest?.("[data-assist-focus]") as HTMLElement | null;
      const focusId = focusEl?.getAttribute("data-assist-focus") || null;
      if (focusId && focusId !== lastAutoScrolledIdRef.current) {
        recordFocusTarget(focusId);
        triggerSmartScroll(focusId);
      }
    };
    const obs = new MutationObserver(onGpClassChange);
    obs.observe(root, { attributes: true, attributeFilter: ["class"], subtree: true });
    return () => obs.disconnect();
  }, [isQuickAccessVisible, hasSettings, rootRef, recordFocusTarget, triggerSmartScroll]);

  return {
    lastFocusIdRef,
    scrollResponseIntoView,
    triggerSmartScroll,
    scheduleFocusRestore,
    recordFocusTarget,
    cleanupFocusTimers,
  };
}
