import { Router } from "@decky/ui";
import type { ActiveGameInfo } from "../types";

interface SteamAppCandidate {
  appid?: number;
  unAppID?: number;
  m_unAppID?: number;
  display_name?: string;
  strDisplayName?: string;
  name?: string;
}

interface SteamAppOverview {
  display_name?: string;
  strDisplayName?: string;
  steam_deck_compat_category?: number;
  minutes_playtime_forever?: number;
  minutes_playtime_last_two_weeks?: number;
}

interface SteamAchievementItem {
  bAchieved?: boolean;
  strName?: string;
  strID?: string;
}

interface SteamAppDetails {
  achievements?: {
    nAchieved?: number;
    nTotal?: number;
    vecHighlight?: SteamAchievementItem[];
    vecAchieved?: SteamAchievementItem[];
  };
  vecDLC?: Array<{ bInstalled?: boolean; strName?: unknown }>;
  strControllerConfigName?: string;
  strCloudStatus?: string;
  eCloudSync?: number;
}

interface SteamPerfState {
  fps_limit?: number;
  display_refresh_rate?: number;
  refresh_rate?: number;
  is_tdp_limit_enabled?: boolean;
  tdp_limit?: number;
  scaling_filter?: number;
}

interface DeckyRouterGlobals {
  MainRunningApp?: SteamAppCandidate;
  RunningApps?: SteamAppCandidate[];
}

interface SteamWindowGlobals {
  Router?: DeckyRouterGlobals;
  SteamUIStore?: DeckyRouterGlobals;
  appStore?: { GetAppOverviewByAppID?: (appid: number) => SteamAppOverview | undefined };
  appDetailsStore?: { GetAppDetails?: (appid: number) => SteamAppDetails | undefined };
  friendStore?: {
    self?: {
      persona?: { m_strRichPresence?: string };
      current_game_rich_presence?: string;
      rich_presence_string?: string;
    };
  };
  SystemPerfStore?: { msgState?: SteamPerfState } & SteamPerfState;
}

export function collectSteamClientContext(): Partial<ActiveGameInfo> {
  const w = window as unknown as SteamWindowGlobals;
  const router = Router as unknown as DeckyRouterGlobals | undefined;
  let title = "";
  let appid = 0;

  try {
    const candidates: Array<SteamAppCandidate | undefined> = [
      router?.MainRunningApp,
      router?.RunningApps?.[0],
      w.Router?.MainRunningApp,
      w.SteamUIStore?.MainRunningApp,
      w.SteamUIStore?.RunningApps?.[0],
    ];
    for (const app of candidates) {
      if (!app) continue;
      const candAid = Number(app.appid || app.unAppID || app.m_unAppID || 0) || 0;
      const candTitle = String(app.display_name || app.strDisplayName || app.name || "").trim();
      if (candTitle || candAid > 0) {
        title = candTitle;
        appid = candAid;
        break;
      }
    }
  } catch {
    // SteamUI internal globals vary across SteamOS client builds.
  }

  const meta: Partial<ActiveGameInfo> = { title, appid };

  if (appid > 0) {
    try {
      const ov = w.appStore?.GetAppOverviewByAppID?.(appid);
      if (ov) {
        if (!meta.title) {
          meta.title = String(ov.display_name || ov.strDisplayName || "").trim();
        }
        const compat = Number(ov.steam_deck_compat_category || 0);
        if (compat === 3) meta.deckVerified = "Verified";
        else if (compat === 2) meta.deckVerified = "Playable";
        else if (compat === 1) meta.deckVerified = "Unsupported";

        if (typeof ov.minutes_playtime_forever === "number" && ov.minutes_playtime_forever >= 0) {
          meta.playtimeHours = Math.round((ov.minutes_playtime_forever / 60) * 10) / 10;
        }
        if (typeof ov.minutes_playtime_last_two_weeks === "number" && ov.minutes_playtime_last_two_weeks >= 0) {
          meta.recentPlaytimeHours = Math.round((ov.minutes_playtime_last_two_weeks / 60) * 10) / 10;
        }
      }
    } catch {
      // Optional appStore overview lookup may throw if store is uninitialized.
    }

    try {
      const details = w.appDetailsStore?.GetAppDetails?.(appid);
      if (details) {
        const ach = details.achievements;
        if (ach) {
          if (typeof ach.nAchieved === "number") meta.achievementsUnlocked = ach.nAchieved;
          if (typeof ach.nTotal === "number") meta.achievementsTotal = ach.nTotal;
          const vec = Array.isArray(ach.vecHighlight)
            ? ach.vecHighlight
            : Array.isArray(ach.vecAchieved)
            ? ach.vecAchieved
            : [];
          const names: string[] = [];
          for (const item of vec) {
            if (item?.bAchieved === false) continue;
            const n = String(item?.strName || item?.strID || "").trim();
            if (n) names.push(n);
            if (names.length >= 4) break;
          }
          if (names.length > 0) meta.recentAchievements = names;
        }
        if (Array.isArray(details.vecDLC)) {
          const dlcs = details.vecDLC
            .filter((d) => d?.bInstalled !== false && d?.strName)
            .map((d) => String(d.strName).trim())
            .filter(Boolean)
            .slice(0, 6);
          if (dlcs.length > 0) meta.installedDlcs = dlcs;
        }
        const ctrlName = String(details.strControllerConfigName || "").trim();
        if (ctrlName) meta.controllerLayout = ctrlName;
        const cloudTxt = String(details.strCloudStatus || "").trim();
        if (cloudTxt) meta.cloudStatus = cloudTxt;
        else if (typeof details.eCloudSync === "number") {
          meta.cloudStatus = details.eCloudSync === 1 ? "Synced" : "";
        }
      }
    } catch {
      // Optional appDetailsStore lookup may be unavailable during game launch.
    }
  }

  try {
    const selfFriend = w.friendStore?.self;
    const rp = String(
      selfFriend?.persona?.m_strRichPresence ||
        selfFriend?.current_game_rich_presence ||
        selfFriend?.rich_presence_string ||
        ""
    ).trim();
    if (rp) meta.richPresence = rp.slice(0, 140);
  } catch {
    // Rich presence is best-effort telemetry.
  }

  try {
    const perfState = w.SystemPerfStore?.msgState || w.SystemPerfStore || {};
    const perf: NonNullable<ActiveGameInfo["performance"]> = {};
    const fps = Number(perfState.fps_limit || 0);
    if (fps > 0) perf.fpsLimit = fps;
    const hz = Number(perfState.display_refresh_rate || perfState.refresh_rate || 0);
    if (hz > 0) perf.refreshHz = hz;
    if (perfState.is_tdp_limit_enabled && Number(perfState.tdp_limit || 0) > 0) {
      perf.tdpWatts = Number(perfState.tdp_limit);
    }
    const sf = perfState.scaling_filter;
    if (typeof sf === "number") {
      const sfMap: Record<number, string> = { 0: "Auto", 1: "Integer", 2: "FSR", 3: "NIS", 4: "Linear" };
      if (sfMap[sf]) perf.scalingFilter = sfMap[sf];
    }
    if (Object.keys(perf).length > 0) meta.performance = perf;
  } catch {
    // Performance store shape varies across SteamOS channels.
  }

  return meta;
}
