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
export type AnswerProviderId = "gemini" | "openrouter";

export interface ProviderSpec {
  id: AnswerProviderId;
  label: string;
  shortLabel: string;
  model: string;
  modelDisplay: string;
  placeholder: string;
  keyPrefix: string;
  docsUrl: string;
  docsLabel: string;
  altDocsUrl?: string;
  altDocsLabel?: string;
  freeTierNote: string;
  setupInstructions: string;
}

export const ANSWER_PROVIDER_ORDER: readonly AnswerProviderId[] = [
  "gemini",
  "openrouter",
];

export const PROVIDER_SPECS: Record<AnswerProviderId, ProviderSpec> = {
  gemini: {
    id: "gemini",
    label: "Google Gemini",
    shortLabel: "Gemini",
    model: "gemini-4-hydrogen",
    modelDisplay: "Gemini Flash",
    placeholder: "AIza...",
    keyPrefix: "AIza",
    docsUrl: "https://aistudio.google.com/app/apikey",
    docsLabel: "aistudio.google.com/app/apikey",
    altDocsUrl: "https://console.cloud.google.com/projectselector2/apis/credentials",
    altDocsLabel: "Cloud Console Project Credentials",
    freeTierNote: "Free tier · Voice STT + Screen Vision",
    setupInstructions:
      "Create your Gemini API key on a Phone, PC, or Desktop browser at AI Studio or Cloud Console (Gaming Mode blocks Google AI Studio).",
  },
  openrouter: {
    id: "openrouter",
    label: "OpenRouter",
    shortLabel: "OpenRouter",
    model: "openrouter/free",
    modelDisplay: "OpenRouter Free Vision",
    placeholder: "sk-or-...",
    keyPrefix: "sk-or-",
    docsUrl: "https://openrouter.ai/settings/keys",
    docsLabel: "openrouter.ai/settings/keys",
    freeTierNote: "Free tier ($0 router) · Screen Vision Included",
    setupInstructions:
      "Create a free OpenRouter key on a Phone or PC at openrouter.ai/settings/keys ($0 free router works without a card), then scan QR or paste sk-or-... below.",
  },
};

export interface ProviderStatusEntry {
  has_key: boolean;
  key_masked: string;
  label: string;
  model_display: string;
}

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
  active_answer_provider?: AnswerProviderId;
  provider_status?: Partial<Record<AnswerProviderId, ProviderStatusEntry>>;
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
  active_answer_provider?: AnswerProviderId;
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
  providerId?: AnswerProviderId;
  providerLabel?: string;
  fallbackNote?: string;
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
  provider?: AnswerProviderId;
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
