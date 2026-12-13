export type AssistantStyle =
  | "concise"
  | "tactical"
  | "step_by_step"
  | "theorycraft"
  | "beginner"
  | "deck_tuner"
  | "lore";
export type SpoilerPolicy = "strict" | "balanced" | "full";
export type VoiceState = "idle" | "recording" | "thinking";
export type RecordingMode = "none" | "native" | "web";

export const STYLE_OPTION_INFO = [
  {
    value: "concise",
    label: "Concise HUD",
    shortDesc: "Brief 1–2 sentence HUD callouts & next action",
    detail: "Brief 1–2 sentence callouts focused on the fastest next action while playing.",
  },
  {
    value: "tactical",
    label: "Tactical",
    shortDesc: "Combat timings, counters, builds & stamina tips",
    detail: "Focuses on parry/dodge timings, stamina management, optimal counters, and combat execution.",
  },
  {
    value: "step_by_step",
    label: "Step-by-Step",
    shortDesc: "Ordered 1 → 2 → 3 walkthrough for quests, puzzles & menus",
    detail: "Breaks multi-stage quests, crafting chains, puzzles, or SteamOS settings into short numbered steps.",
  },
  {
    value: "theorycraft",
    label: "Build & Numbers",
    shortDesc: "Stat breakpoints, scaling, synergies & DPS trade-offs",
    detail: "Prioritizes scaling math, stat breakpoints, item/talent synergies, and loadout trade-offs.",
  },
  {
    value: "beginner",
    label: "Beginner Coach",
    shortDesc: "Plain-language tips without jargon, safest route first",
    detail: "Explains mechanics clearly without genre shorthand and favors forgiving, low-risk strategies.",
  },
  {
    value: "deck_tuner",
    label: "Deck & Controls",
    shortDesc: "Steam Deck button/gyro binds & FPS/TDP/Proton tuning",
    detail: "Keeps controls mapped strictly to Steam Deck buttons/gyro and surfaces relevant FPS, TDP, or Proton tips.",
  },
  {
    value: "lore",
    label: "Lore & Secrets",
    shortDesc: "Gameplay advice blended with world lore & secrets",
    detail: "Blends practical guidance with world history, character lore, and hidden clues.",
  },
] as const;

export const SPOILER_OPTION_INFO = [
  {
    value: "strict",
    label: "Strict (No Spoilers)",
    shortDesc: "Subtle hints only; hides bosses, names & plot twists",
    detail: "Gives gentle hints only. Never reveals boss names, late-game items, endings, or plot twists.",
  },
  {
    value: "balanced",
    label: "Balanced",
    shortDesc: "Clear gameplay help while hiding major story spoilers",
    detail: "Answers combat and puzzle questions directly while keeping major story reveals hidden.",
  },
  {
    value: "full",
    label: "Full Walkthrough",
    shortDesc: "Unredacted walkthroughs, names & exact routes",
    detail: "Provides complete, unredacted answers including exact names, locations, secrets, and story details.",
  },
] as const;

export interface AccountProfile {
  gamer_tag: string;
  spoiler_policy: SpoilerPolicy;
  assistant_style: AssistantStyle;
  custom_context: string;
}

export interface PluginSettingsData {
  mic_sensitivity: number;
  voice_activation_mode: "push_to_talk" | "continuous";
  screen_vision_enabled: boolean;
  search_grounding_enabled: boolean;
  last_focused_id?: string;
  has_api_key?: boolean;
  key_masked?: string;
  gate_threshold?: number;
  voice_state?: VoiceState;
  account_profile: AccountProfile;
}

export interface PluginSettingsPatch {
  mic_sensitivity?: number;
  voice_activation_mode?: "push_to_talk" | "continuous";
  screen_vision_enabled?: boolean;
  search_grounding_enabled?: boolean;
  last_focused_id?: string;
  account_profile?: Partial<AccountProfile>;
}

export interface TipData {
  title: string;
  tip: string;
  actionCue: string;
  category: string;
  contextScope?: string;
  usedVision?: boolean;
  usedSearch?: boolean;
  searchSources?: string[];
  searchNote?: string;
  gameTitle?: string;
  transcript?: string;
}

export interface ActiveGameInfo {
  title: string;
  appid: number;
  is_game: boolean;
  source?: string;
  playtimeHours?: number;
  recentPlaytimeHours?: number;
  achievementsUnlocked?: number;
  achievementsTotal?: number;
  recentAchievements?: string[];
  installedDlcs?: string[];
  richPresence?: string;
  deckVerified?: string;
  protonVersion?: string;
  controllerLayout?: string;
  cloudStatus?: string;
  performance?: {
    fpsLimit?: number;
    refreshHz?: number;
    tdpWatts?: number;
    scalingFilter?: string;
    batteryPct?: number;
    powerDrawWatts?: number;
    apuTempC?: number;
    fanRpm?: number;
    freeStorageGb?: number;
    hardwareModel?: string;
  };
}

export interface WifiInfo {
  active: boolean;
  url: string;
  pin: string;
  qr_rows: string[];
}

export interface VoiceStatePayload {
  state: VoiceState;
  seq?: number;
  backend: string;
  live_transcript?: string;
  thinking_status?: string;
  mic_level?: number;
  gate_threshold?: number;
  speech_detected?: boolean;
  transcript: string;
  tipData: TipData | null;
  error: string;
  can_retry_last?: boolean;
}
