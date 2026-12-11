import type { ActiveGameInfo, PluginSettingsData, RecordingMode, TipData, VoiceState } from "../types";

export interface QamStoreState {
  recordingMode: RecordingMode;
  voiceState: VoiceState;
  cachedSettings: PluginSettingsData | null;
  responseTip: TipData | null;
  responseError: string | null;
  canRetryLastVoice: boolean;
  pendingRetryTranscript: string;
  lastVoiceSeq: number;
  lastFocusedId: string | null;
  lastScrollTop: number;
  settingsDirty: boolean;
  activeGame: ActiveGameInfo;
}

const DEFAULT_ACTIVE_GAME: ActiveGameInfo = {
  title: "SteamOS Home",
  appid: 0,
  is_game: false,
};

/**
 * Shared singleton store preserving live QAM state across SteamOS side-menu unmount/remount cycles.
 */
export const qamStore: QamStoreState = {
  recordingMode: "none",
  voiceState: "idle",
  cachedSettings: null,
  responseTip: null,
  responseError: null,
  canRetryLastVoice: false,
  pendingRetryTranscript: "",
  lastVoiceSeq: 0,
  lastFocusedId: null,
  lastScrollTop: 0,
  settingsDirty: false,
  activeGame: DEFAULT_ACTIVE_GAME,
};

export function resetQamStore(): void {
  qamStore.recordingMode = "none";
  qamStore.voiceState = "idle";
  qamStore.cachedSettings = null;
  qamStore.responseTip = null;
  qamStore.responseError = null;
  qamStore.canRetryLastVoice = false;
  qamStore.pendingRetryTranscript = "";
  qamStore.lastVoiceSeq = 0;
  qamStore.lastFocusedId = null;
  qamStore.lastScrollTop = 0;
  qamStore.settingsDirty = false;
  qamStore.activeGame = DEFAULT_ACTIVE_GAME;
}
