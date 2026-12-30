import type { MutableRefObject } from "react";
import { useCallback, useRef } from "react";
import { Navigation, QuickAccessTab } from "@decky/ui";
import { captureCleanScreenSnapshot } from "../api";
import type { PluginSettingsData } from "../types";

interface SideMenuControllerLike {
  CloseSideMenus?: () => void;
  OpenQuickAccessMenu?: (tab: number) => void;
  IsAnySideMenuVisible?: () => boolean;
}

interface UseScreenPeekOptions {
  mountedRef: MutableRefObject<boolean>;
  isQuickAccessVisible: boolean;
  settingsRef: MutableRefObject<PluginSettingsData | null>;
  scheduleFocusRestore: (overrideFocusId?: string) => void;
}

/**
 * Cold-path helper hook that briefly tucks the Steam Deck QAM away to capture
 * an unobstructed screenshot when a voice query requires visual context.
 */
export function useScreenPeek({
  mountedRef,
  isQuickAccessVisible,
  settingsRef,
  scheduleFocusRestore,
}: UseScreenPeekOptions) {
  const visionPeekRef = useRef<boolean>(false);

  return useCallback(async () => {
    if (!Boolean(settingsRef.current?.screen_vision_enabled ?? true)) return;
    if (visionPeekRef.current) return;

    const nav = Navigation as unknown as SideMenuControllerLike;
    const win = window as unknown as {
      SteamUIStore?: { GetFocusedWindowInstance?: () => { MenuStore?: SideMenuControllerLike } };
      MenuStore?: SideMenuControllerLike;
    };
    const menuStore = win.SteamUIStore?.GetFocusedWindowInstance?.()?.MenuStore || win.MenuStore || null;
    const closeMenus = () => {
      if (typeof nav?.CloseSideMenus === "function") {
        nav.CloseSideMenus();
        return true;
      }
      if (typeof menuStore?.CloseSideMenus === "function") {
        menuStore.CloseSideMenus();
        return true;
      }
      return false;
    };
    const reopenDeckyQam = () => {
      const tab = (QuickAccessTab as unknown as { Decky?: number })?.Decky ?? 999;
      if (typeof nav?.OpenQuickAccessMenu === "function") {
        nav.OpenQuickAccessMenu(tab);
        return true;
      }
      if (typeof menuStore?.OpenQuickAccessMenu === "function") {
        menuStore.OpenQuickAccessMenu(tab);
        return true;
      }
      return false;
    };

    const canPeek =
      isQuickAccessVisible &&
      (typeof nav?.CloseSideMenus === "function" || typeof menuStore?.CloseSideMenus === "function") &&
      (typeof nav?.OpenQuickAccessMenu === "function" || typeof menuStore?.OpenQuickAccessMenu === "function");

    if (!canPeek) {
      await Promise.race([
        captureCleanScreenSnapshot().catch(() => ({})),
        new Promise<void>((r) => window.setTimeout(r, 1500)),
      ]);
      return;
    }

    visionPeekRef.current = true;
    const closed = closeMenus();
    try {
      if (closed) {
        const deadline = Date.now() + 260;
        while (Date.now() < deadline && mountedRef.current) {
          if (typeof menuStore?.IsAnySideMenuVisible === "function" && !menuStore.IsAnySideMenuVisible()) {
            break;
          }
          await new Promise<void>((r) => window.setTimeout(r, 40));
        }
        await new Promise<void>((r) => window.setTimeout(r, 180));
      }
      await Promise.race([
        captureCleanScreenSnapshot().catch(() => ({})),
        new Promise<void>((r) => window.setTimeout(r, 1550)),
      ]);
    } finally {
      reopenDeckyQam();
      window.setTimeout(() => {
        if (!mountedRef.current) return;
        try {
          if (typeof menuStore?.IsAnySideMenuVisible === "function" && !menuStore.IsAnySideMenuVisible()) {
            reopenDeckyQam();
          }
        } catch {
          // Optional SteamUI menu store may throw during transition.
        }
        visionPeekRef.current = false;
        scheduleFocusRestore("voice-btn");
      }, 95);
    }
  }, [isQuickAccessVisible, mountedRef, scheduleFocusRestore, settingsRef]);
}
